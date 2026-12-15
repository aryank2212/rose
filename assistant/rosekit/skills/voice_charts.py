"""Voice charts: "plot my GPU temperature this week", "graph my spending".

A small recorder samples CPU, RAM, GPU temperature, battery and power draw
every few minutes into a compact CSV in Rose's data folder (older than a
month is dropped). Spending comes from the expense tracker's own file, read
only. The chart is a PNG when matplotlib is installed, otherwise a page with
an SVG chart. Rose says the low, high and average.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from ..core.paths import data_dir
from ..core.skills import Skill
from ..core.tools import tool
from . import _metrics as m
from ._chart_svg import chart_page, render_png, svg_line_chart
from ._sampler import get_sampler

log = logging.getLogger("rose.charts")


def open_target(target: str | Path) -> None:
    """Open a file or link; kept as a module function so tests can replace it."""
    from ..desktop.extras import open_path  # noqa: PLC0415

    open_path(target)


def spending_items(start: datetime, end: datetime, path: Path | None = None) -> list[tuple[float, float]] | None:
    """(time, amount) rows from the expense tracker's database, opened read-only. None if there is none."""
    path = path or data_dir() / "expenses.sqlite3"
    if not path.exists():
        return None
    try:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        return [(float(a), float(b)) for a, b in db.execute(
            "select at, amount from spent where at >= ? and at < ?", (start.timestamp(), end.timestamp()))]
    except sqlite3.Error:
        return None
    finally:
        db.close()


def describe(metric: str, label: str, points: list[tuple[float, float]], currency: str = "") -> str:
    """The spoken min / max / average line (pure)."""
    st = m.stats(points)
    name, unit = m.METRICS[metric][0], m.METRICS[metric][1]
    if st is None:
        if metric == "cpu_temp":
            return f"CPU temperature isn't recorded for {label} yet."
        return f"I don't have any {name} data for {label} yet."
    lo, hi, avg = st
    if metric == "spending":
        total = sum(v for _, v in points)
        cur = m.currency_word(currency) if currency else ""

        def money(v: float) -> str:
            return f"{v:,.0f} {cur}".strip()
        return (f"You spent {money(total)} {label}: about {money(avg)} a day, "
                f"from {money(lo)} on the quietest day to {money(hi)} on the busiest.")

    def fmt(v: float) -> str:
        return f"{v:.1f} watts" if unit == "watts" else f"{v:.0f} {unit}"

    return f"Your {name} {label}: low {fmt(lo)}, high {fmt(hi)}, average {fmt(avg)}."


class VoiceCharts(Skill):
    name = "voice_charts"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.task: asyncio.Task | None = None

    async def start(self) -> None:
        if self.ctx.settings.get("charts", "record"):
            self.task = self.ctx.task(self._record())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            self.task = None

    async def _record(self) -> None:
        sampler = get_sampler(self.ctx)
        await asyncio.sleep(5)
        n = 0
        while True:
            try:
                if n % 288 == 0:
                    await asyncio.to_thread(m.rotate, int(self.ctx.settings.get("charts", "keep_days")))
                sample = await sampler.sample()
                await asyncio.to_thread(m.append_sample, sample)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad sample must not stop the recorder
                log.exception("Metric sample failed")
            n += 1
            await asyncio.sleep(max(1, int(self.ctx.settings.get("charts", "sample_minutes"))) * 60)

    # -- the tool --------------------------------------------------------------------------
    @tool("voice_chart",
          "Draw a chart of the owner's own data and say the low, high and average: GPU or CPU temperature, CPU use, "
          "RAM, battery, laptop or anton power draw, or spending. Period like today, yesterday, this week, last 3 days, "
          "this month.",
          {"what": {"type": "string", "description": "What to plot, e.g. 'GPU temperature' or 'spending'."},
           "period": {"type": "string", "description": "Time window, e.g. 'this week'."}},
          ["what"])
    async def voice_chart(self, what: str, period: str = "") -> str:
        metric = m.pick_metric(what)
        if metric is None:
            return ("I can chart GPU or CPU temperature, CPU, RAM, battery, power draw or spending. "
                    "Which one would you like?")
        now = datetime.now()
        start, end, label = m.parse_period(period, now, default="this month" if metric == "spending" else "today")
        currency = ""
        if metric == "spending":
            items = await asyncio.to_thread(spending_items, start, end)
            if items is None:
                return "I don't have any logged spending yet. Tell me what you spend and I'll chart it."
            points = m.daily_totals(items, start, end)
            currency = str(self.ctx.settings.get("expenses", "currency") or "")
            if not items:
                points = []
        else:
            rows = await asyncio.to_thread(m.load_rows, start.timestamp(), end.timestamp())
            points = m.series(rows, metric)
            if metric == "gpu_temp" and not points and not m.names_gpu(what):
                # Plain "temperature": the GPU when there's GPU data, otherwise the CPU.
                metric = "cpu_temp"
                points = m.series(rows, metric)
        spoken = describe(metric, label, points, currency)
        if not points:
            return spoken
        title = f"{m.METRICS[metric][0].capitalize()}, {label}"
        unit = m.METRICS[metric][1] or currency
        opened = await self.draw(f"chart-{metric}", points, title, unit, spoken)
        return spoken if opened else spoken + " I couldn't open the chart window, though."

    async def draw(self, name: str, points: list[tuple[float, float]], title: str, unit: str, summary: str) -> bool:
        """Render a PNG (matplotlib) or an SVG page, open it, and say whether it opened."""
        folder = data_dir() / "charts"
        png = folder / f"{name}.png"
        try:
            made = await asyncio.to_thread(render_png, points, title, unit, png)
        except Exception:  # noqa: BLE001
            made = False
        if made:
            target: str | Path = png
        else:
            html = chart_page(svg_line_chart(points, title, unit), title, summary)
            target = await asyncio.to_thread(self._html_target, name, html, title)
        self.ctx.show("chart", summary)
        try:
            open_target(target)
            return True
        except Exception:  # noqa: BLE001
            log.exception("Could not open chart")
            return False

    def _html_target(self, name: str, html: str, title: str) -> str | Path:
        """Serve the page through Rose's pages when they run, and keep a file copy either way."""
        folder = data_dir() / "charts"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.html"
        path.write_text(html, encoding="utf-8")
        try:
            from ..core.pages import get_pages  # noqa: PLC0415

            pages = get_pages(self.ctx)
            pages.add(name, html, title)
            if pages.runners:
                return pages.url(name)
        except Exception:  # noqa: BLE001
            pass
        return path

