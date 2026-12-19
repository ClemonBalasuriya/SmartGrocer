"""
Small server-side SVG charts for the dashboard - no JavaScript library and
no internet needed, so the dashboard works on the shop's own Wi-Fi even
when the internet is down. Each function returns an <svg> string that
scales to the width of the phone or laptop screen.
"""

from __future__ import annotations

from html import escape

PALETTE = ["#0f766e", "#b45309", "#1d4ed8", "#7c3aed", "#be123c", "#15803d"]


def _fmt(v: float) -> str:
    a = abs(v)
    if a >= 1_000_000:
        return f"{v / 1_000_000:.1f}M"
    if a >= 1_000:
        return f"{v / 1_000:.0f}k"
    return f"{v:.0f}" if a >= 10 or v == 0 else f"{v:.1f}"


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1.0
    import math
    exp = 10 ** math.floor(math.log10(v))
    for step in (1, 2, 2.5, 5, 10):
        if step * exp >= v:
            return step * exp
    return 10 * exp


def line_chart(labels: list[str], series: dict[str, list[float]], *, title: str = "", height: int = 220,
               band: tuple[list[float], list[float]] | None = None, band_from: int = 0,
               money: bool = True) -> str:
    """One or more lines over the same x labels. `band` = (lower, upper) drawn
    as a shaded range starting at index band_from (a forecast interval)."""
    legend = len(series) > 1
    w, left, right, bottom = 420, 40, 8, 22
    top = (22 if title else 6) + (18 if legend else 0) + 6
    h = height
    n = len(labels)
    if n == 0:
        return '<p class="muted">No data for this period.</p>'
    values = [v for vals in series.values() for v in vals if v is not None]
    if band:
        values += [v for v in band[1] if v is not None]
    ymax = _nice_max(max(values) if values else 1)
    pw, ph = w - left - right, h - top - bottom

    def x(i):
        return left + (pw * i / (n - 1) if n > 1 else pw / 2)

    def y(v):
        return top + ph - ph * (v / ymax)

    parts = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="{escape(title or "chart")}">']
    if title:
        parts.append(f'<text x="0" y="15" class="ct">{escape(title)}</text>')
    for k in range(5):
        v = ymax * k / 4
        parts.append(f'<line x1="{left}" x2="{w - right}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>')
        parts.append(f'<text x="{left - 6}" y="{y(v) + 4:.1f}" class="ax" text-anchor="end">{_fmt(v)}</text>')
    step = max(1, n // 5)
    for i in range(0, n, step):
        if n - 1 - i < step / 2 and i != n - 1:
            continue  # too close to the last label, which is always shown
        anchor = "start" if i == 0 else ("end" if i == n - 1 else "middle")
        parts.append(f'<text x="{x(i):.1f}" y="{h - 8}" class="ax" text-anchor="{anchor}">{escape(labels[i])}</text>')
    if (n - 1) % step:
        parts.append(f'<text x="{x(n - 1):.1f}" y="{h - 8}" class="ax" text-anchor="end">{escape(labels[n - 1])}</text>')
    if band:
        lo, hi = band
        pts_hi = [(x(band_from + i), y(v)) for i, v in enumerate(hi) if v is not None]
        pts_lo = [(x(band_from + i), y(v)) for i, v in enumerate(lo) if v is not None]
        if pts_hi and pts_lo:
            poly = " ".join(f"{a:.1f},{b:.1f}" for a, b in pts_hi + pts_lo[::-1])
            parts.append(f'<polygon points="{poly}" class="band"/>')
    for idx, (name, vals) in enumerate(series.items()):
        pts = [f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals) if v is not None]
        if len(pts) > 1:
            dash = ' stroke-dasharray="5 4"' if "forecast" in name.lower() else ""
            parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{PALETTE[idx % len(PALETTE)]}" '
                         f'stroke-width="2"{dash}/>')
        # Hover a point to see its value (3.0) - plain SVG titles, no script needed.
        for i, v in enumerate(vals):
            if v is not None and len(vals) <= 400:
                lab = labels[i] if i < len(labels) else ""
                parts.append(f'<circle cx="{x(i):.1f}" cy="{y(v):.1f}" r="3.5" class="pt" '
                             f'fill="{PALETTE[idx % len(PALETTE)]}"><title>{escape(str(lab))} · {escape(name)}: '
                             f'{v:,.2f}</title></circle>')
    if legend:  # its own row under the title, never on top of it
        lx, ly = left, (22 if title else 6)
        for idx, name in enumerate(series):
            parts.append(f'<rect x="{lx}" y="{ly}" width="10" height="10" rx="2" fill="{PALETTE[idx % len(PALETTE)]}"/>')
            parts.append(f'<text x="{lx + 14}" y="{ly + 9}" class="ax">{escape(name)}</text>')
            lx += 26 + 7 * len(name)
    parts.append("</svg>")
    return "".join(parts)


def bar_chart(items: list[tuple[str, float]], *, title: str = "", max_items: int = 10) -> str:
    """Horizontal bars, largest first - for comparing items (categories, products, methods)."""
    items = [(k, v) for k, v in items if v is not None][:max_items]
    if not items:
        return '<p class="muted">No data for this period.</p>'
    row_h, label_w, w = 24, 140, 420
    top = 26 if title else 6
    h = top + row_h * len(items) + 6
    vmax = max(abs(v) for _, v in items) or 1
    parts = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="{escape(title or "bar chart")}">']
    if title:
        parts.append(f'<text x="0" y="16" class="ct">{escape(title)}</text>')
    for i, (label, v) in enumerate(items):
        yy = top + i * row_h
        bw = (w - label_w - 46) * abs(v) / vmax
        color = PALETTE[0] if v >= 0 else PALETTE[4]
        short = label if len(label) <= 20 else label[:19] + "…"
        parts.append(f'<text x="{label_w - 8}" y="{yy + 16}" class="ax" text-anchor="end">{escape(short)}</text>')
        parts.append(f'<rect x="{label_w}" y="{yy + 4}" width="{bw:.1f}" height="{row_h - 10}" rx="3" fill="{color}">'
                     f'<title>{escape(label)}: {v:,.2f}</title></rect>')
        parts.append(f'<text x="{label_w + bw + 6:.1f}" y="{yy + 16}" class="ax">{_fmt(v)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def column_chart(labels: list[str], values: list[float], *, title: str = "", height: int = 200) -> str:
    """Vertical bars in order (hours of the day, months)."""
    if not values or not any(values):
        return '<p class="muted">No sales yet for this period.</p>'
    w, h, left, top, bottom = 420, height, 36, 26 if title else 8, 22
    n = len(values)
    ymax = _nice_max(max(values))
    pw, ph = w - left - 8, h - top - bottom
    bw = pw / n * 0.7
    parts = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="{escape(title or "column chart")}">']
    if title:
        parts.append(f'<text x="0" y="15" class="ct">{escape(title)}</text>')
    for k in range(3):
        v = ymax * k / 2
        yy = top + ph - ph * v / ymax
        parts.append(f'<line x1="{left}" x2="{w - 8}" y1="{yy:.1f}" y2="{yy:.1f}" class="grid"/>')
        parts.append(f'<text x="{left - 6}" y="{yy + 4:.1f}" class="ax" text-anchor="end">{_fmt(v)}</text>')
    for i, (label, v) in enumerate(zip(labels, values)):
        x0 = left + pw * i / n + (pw / n - bw) / 2
        bh = ph * v / ymax
        parts.append(f'<rect x="{x0:.1f}" y="{top + ph - bh:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2" '
                     f'fill="{PALETTE[0]}"><title>{escape(str(label))}: {v:,.2f}</title></rect>')
        if n <= 12 or i % 2 == 0:
            parts.append(f'<text x="{x0 + bw / 2:.1f}" y="{h - 7}" class="ax" text-anchor="middle">{escape(label)}</text>')
    parts.append("</svg>")
    return "".join(parts)
