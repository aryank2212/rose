"""Power bill: this month's electricity for the laptop and anton.

The voice charts recorder notes the laptop's draw (measured from the battery
while it discharges, otherwise estimated from CPU load) and anton's (from
RAPL over ssh, otherwise estimated from load). This adds it up for the month
so far and projects the whole month at your price per kWh.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from ..core.skills import Skill
from ..core.tools import tool
from . import _metrics as m


def bill_summary(rows: list[dict], now: datetime, rate: float, currency: str,
                 sample_minutes: int = 5) -> tuple[str, dict]:
    """Spoken summary and the numbers behind it (pure)."""
    start, end = m.month_bounds(now)
    elapsed = (now - start).total_seconds()
    month_len = (end - start).total_seconds()
    max_gap = max(1800.0, sample_minutes * 60 * 3)
    rows = [r for r in rows if start.timestamp() <= r["ts"] <= now.timestamp()]
    out: dict = {}
    for key, always_on in (("laptop_w", False), ("anton_w", True)):
        kwh, covered = m.integrate_kwh(m.series(rows, key), max_gap)
        if covered <= 0:
            continue
        so_far, month = m.project_month(kwh, covered, elapsed, month_len, always_on)
        out[key] = {"so_far": so_far, "month": month}
    if not out:
        return ("I don't have enough power readings for this month yet. "
                "Give me an hour or so of samples and ask again."), out
    so_far = sum(v["so_far"] for v in out.values())
    month = sum(v["month"] for v in out.values())
    cost = month * rate
    parts = []
    names = {"laptop_w": "the laptop", "anton_w": "anton"}
    for key, v in out.items():
        parts.append(f"{names[key]} about {v['month']:.0f}")
    split = " and ".join(parts)
    text = (f"So far this month about {so_far:.1f} kilowatt hours. At this pace the month comes to about "
            f"{month:.0f} kilowatt hours ({split}), roughly {m.money_words(cost, currency)}.")
    out["total"] = {"so_far": so_far, "month": month, "cost": cost}
    return text, out


class PowerBill(Skill):
    name = "power_bill"

    @tool("power_bill",
          "Estimate this month's electricity use and bill for the laptop and the homelab server anton: kWh so "
          "far and the projected month at the owner's price per kWh.")
    async def power_bill(self) -> str:
        now = datetime.now()
        start, _ = m.month_bounds(now)
        rows = await asyncio.to_thread(m.load_rows, start.timestamp(), now.timestamp())
        s = self.ctx.settings
        text, nums = bill_summary(rows, now, float(s.get("power", "rate_per_kwh")), str(s.get("power", "currency")),
                                  int(s.get("charts", "sample_minutes")))
        if nums.get("total"):
            cur = str(s.get("power", "currency"))
            lines = [f"{k.replace('_w', '')}: {v['so_far']:.2f} kWh so far, {v['month']:.1f} kWh projected"
                     for k, v in nums.items() if k != "total"]
            lines.append(f"Projected bill: {cur}{nums['total']['cost']:,.0f}")
            self.ctx.show("power", "\n".join(lines))
        if not s.get("charts", "record"):
            text += " Recording is off in the charts settings, so these numbers won't grow."
        return text
