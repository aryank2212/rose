"""Draw a simple line chart: as SVG in pure Python, or as a PNG with
matplotlib when it is installed. Shared by voice charts and the power bill.

No Skill subclass lives here, so the skill loader skips this file.
"""

from __future__ import annotations

import html
import math
from datetime import datetime
from pathlib import Path

LINE = "#2a78d6"


def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw))
    step_v = next(mag * k for k in (1, 2, 2.5, 5, 10) if mag * k >= raw)
    first = (lo // step_v) * step_v
    ticks = []
    v = first
    while v <= hi + step_v * 0.001:
        if v >= lo - step_v * 0.001:
            ticks.append(round(v, 6))
        v += step_v
    return ticks or [lo, hi]


def _label_time(ts: float, span: float) -> str:
    d = datetime.fromtimestamp(ts)
    if span <= 36 * 3600:
        return d.strftime("%H:%M")
    return d.strftime("%d %b")


def svg_line_chart(points: list[tuple[float, float]], title: str, unit: str = "",
                   width: int = 820, height: int = 360) -> str:
    """A self-contained SVG line chart of (unix time, value) points."""
    pad_l, pad_r, pad_t, pad_b = 56, 20, 40, 40
    t = html.escape(title)
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
            f'height="{height}" font-family="sans-serif" font-size="12">'
            f'<text x="{pad_l}" y="24" font-size="16" font-weight="600" fill="currentColor">{t}</text>')
    pts = sorted(points)
    if not pts:
        return head + f'<text x="{pad_l}" y="{height // 2}" fill="currentColor">No data yet.</text></svg>'
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1.0)
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        lo, hi = lo - 1, hi + 1
    ticks = _nice_ticks(lo, hi)
    lo, hi = min(lo, ticks[0]), max(hi, ticks[-1])
    pw, ph = width - pad_l - pad_r, height - pad_t - pad_b

    def x(ts: float) -> float:
        return pad_l + (ts - t0) / span * pw

    def y(v: float) -> float:
        return pad_t + (1 - (v - lo) / (hi - lo)) * ph

    parts = [head]
    for tv in ticks:
        yy = y(tv)
        parts.append(f'<line x1="{pad_l}" x2="{width - pad_r}" y1="{yy:.1f}" y2="{yy:.1f}" '
                     f'stroke="currentColor" stroke-opacity="0.12"/>')
        parts.append(f'<text x="{pad_l - 6}" y="{yy + 4:.1f}" text-anchor="end" fill="currentColor" '
                     f'fill-opacity="0.7">{tv:g}</text>')
    for i in range(5):
        ts = t0 + span * i / 4
        parts.append(f'<text x="{x(ts):.1f}" y="{height - 14}" text-anchor="middle" fill="currentColor" '
                     f'fill-opacity="0.7">{_label_time(ts, span)}</text>')
    path = " ".join(f"{'M' if i == 0 else 'L'}{x(ts):.1f},{y(v):.1f}" for i, (ts, v) in enumerate(pts))
    parts.append(f'<path d="{path}" fill="none" stroke="{LINE}" stroke-width="2" stroke-linejoin="round"/>')
    if len(pts) == 1:
        parts.append(f'<circle cx="{x(pts[0][0]):.1f}" cy="{y(pts[0][1]):.1f}" r="3" fill="{LINE}"/>')
    if unit:
        parts.append(f'<text x="{width - pad_r}" y="24" text-anchor="end" fill="currentColor" '
                     f'fill-opacity="0.7">{html.escape(unit)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def chart_page(svg: str, title: str, summary: str) -> str:
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            "<style>body{font-family:sans-serif;margin:2rem;background:#fcfcfb;color:#222}"
            "@media (prefers-color-scheme: dark){body{background:#1a1a1a;color:#e8e8e8}}"
            "p{opacity:.8}</style></head><body>"
            f"{svg}<p>{html.escape(summary)}</p></body></html>")


def render_png(points: list[tuple[float, float]], title: str, unit: str, path: Path) -> bool:
    """Draw with matplotlib if it is installed. Returns False when it isn't."""
    try:
        import matplotlib  # noqa: PLC0415

        matplotlib.use("Agg")
        import matplotlib.dates as mdates  # noqa: PLC0415
        import matplotlib.pyplot as plt  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - missing or broken optional package
        return False
    pts = sorted(points)
    fig, ax = plt.subplots(figsize=(9, 4), dpi=110)
    try:
        ax.plot([datetime.fromtimestamp(t) for t, _ in pts], [v for _, v in pts], color=LINE, linewidth=1.8)
        ax.set_title(title, loc="left")
        if unit:
            ax.set_ylabel(unit)
        ax.grid(True, alpha=0.2)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.xaxis.set_major_formatter(mdates.DateFormatter(
            "%H:%M" if pts and pts[-1][0] - pts[0][0] <= 36 * 3600 else "%d %b"))
        fig.autofmt_xdate()
        path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(path, bbox_inches="tight")
    finally:
        plt.close(fig)
    return True
