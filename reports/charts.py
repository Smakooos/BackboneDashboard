"""Vector charts for the PDF report, drawn with reportlab.graphics (no extra dependency).

Conventions shared with the web UI: inbound = Djezzy red, outbound = blue,
``None`` values are drawn as gaps (no data ≠ zero traffic), thin 1.6 pt lines,
recessive grid, unit-aware axis labels.
"""

from __future__ import annotations

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
from reportlab.lib import colors

RED = colors.HexColor("#E30613")
BLUE = colors.HexColor("#2F6FD6")
INK = colors.HexColor("#171717")
MUTED = colors.HexColor("#777777")
GRID = colors.HexColor("#EBEBEB")
LINE = colors.HexColor("#D9D9D9")
OK = colors.HexColor("#18864B")
CRIT = colors.HexColor("#D0021B")
UNKNOWN = colors.HexColor("#BDBDBD")


def fmt_rate(mbps, digits=None) -> str:
    if mbps is None:
        return "n/a"
    bps = mbps * 1e6
    if bps == 0:
        return "0 bps"
    if bps < 1e3:
        return f"{bps:.0f} bps"
    if bps < 1e6:
        return f"{bps / 1e3:.{digits if digits is not None else (2 if bps < 1e4 else 1)}f} kbps"
    if bps < 1e9:
        return f"{bps / 1e6:.{digits if digits is not None else 2}f} Mbps"
    return f"{bps / 1e9:.{digits if digits is not None else 2}f} Gbps"


def _nice_max(value: float) -> float:
    if not value or value <= 0:
        return 0.00001  # 10 bps: keeps an all-zero chart readable
    import math
    exponent = math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        candidate = step * 10 ** exponent
        if candidate >= value:
            return candidate
    return 10 ** (exponent + 1)


def line_chart(labels, series, width, height, y_max=None, title=None, font="Helvetica"):
    """``series`` = [(values, color, name)]; values may contain None (gap)."""
    d = Drawing(width, height)
    left, right, bottom, top = 46, 10, 18, 22 if title else 6
    pw, ph = width - left - right, height - bottom - top
    values = [v for vals, _, _ in series for v in vals if v is not None]
    y_max = _nice_max(y_max if y_max is not None else (max(values) if values else 0))
    if title:
        d.add(String(0, height - 10, title, fontName=f"{font}-Bold" if font != "Helvetica" else "Helvetica-Bold",
                     fontSize=8.5, fillColor=INK))
    for i in range(5):
        y = bottom + ph * i / 4
        d.add(Line(left, y, left + pw, y, strokeColor=GRID if i else LINE, strokeWidth=0.5))
        d.add(String(left - 4, y - 2.5, fmt_rate(y_max * i / 4, 1), fontName=font, fontSize=6,
                     fillColor=MUTED, textAnchor="end"))
    n = len(labels)
    if n:
        parts = 2 if pw < 320 else 4  # fewer labels on small multiples: no collisions
        ticks = sorted({0, n - 1, *[round(k * (n - 1) / parts) for k in range(1, parts)]})
        for t in ticks:
            x = left + (pw * t / max(1, n - 1))
            d.add(String(x, 5, labels[t], fontName=font, fontSize=6, fillColor=MUTED,
                         textAnchor="start" if t == 0 else ("end" if t == n - 1 else "middle")))

    def xy(i, v):
        return left + pw * i / max(1, n - 1), bottom + ph * min(v, y_max) / y_max

    for vals, color, _ in series:
        run = []
        for i, v in enumerate(list(vals) + [None]):
            if v is None:
                if len(run) == 1:
                    d.add(Circle(*run[0], 1.2, fillColor=color, strokeColor=None))
                elif run:
                    d.add(PolyLine([c for p in run for c in p], strokeColor=color, strokeWidth=1.4))
                run = []
            else:
                run.append(xy(i, v))
    if not values:
        d.add(String(left + pw / 2, bottom + ph / 2, "No data in period", fontName=font, fontSize=8,
                     fillColor=MUTED, textAnchor="middle"))
    return d


def bar_chart(categories, inbound, outbound, width, height, font="Helvetica", in_label="Inbound",
              out_label="Outbound"):
    d = Drawing(width, height)
    left, right, bottom, top = 50, 8, 18, 18
    pw, ph = width - left - right, height - bottom - top
    values = [v for v in (*inbound, *outbound) if v is not None]
    y_max = _nice_max(max(values) if values else 0)
    for i in range(5):
        y = bottom + ph * i / 4
        d.add(Line(left, y, left + pw, y, strokeColor=GRID if i else LINE, strokeWidth=0.5))
        d.add(String(left - 4, y - 2.5, fmt_rate(y_max * i / 4, 1), fontName=font, fontSize=6,
                     fillColor=MUTED, textAnchor="end"))
    n = max(1, len(categories))
    group = pw / n
    bar = min(18, group * 0.32)
    for i, name in enumerate(categories):
        cx = left + group * (i + 0.5)
        for offset, value, color in ((-bar - 1, inbound[i], RED), (1, outbound[i], BLUE)):
            if value is not None and value > 0:
                h = ph * value / y_max
                d.add(Rect(cx + offset, bottom, bar, h, fillColor=color, strokeColor=None))
        d.add(String(cx, 5, name, fontName=font, fontSize=7, fillColor=INK, textAnchor="middle"))
    # legend
    lx = left + pw - 120
    for k, (label, color) in enumerate(((in_label, RED), (out_label, BLUE))):
        x = lx + k * 62
        d.add(Rect(x, height - 9, 8, 3, fillColor=color, strokeColor=None))
        d.add(String(x + 11, height - 10, label, fontName=font, fontSize=6.5, fillColor=INK))
    return d


def legend(width, font="Helvetica"):
    d = Drawing(width, 10)
    for k, (label, color) in enumerate((("Inbound", RED), ("Outbound", BLUE))):
        x = k * 64
        d.add(Rect(x, 3, 10, 2.5, fillColor=color, strokeColor=None))
        d.add(String(x + 14, 1.5, label, fontName=font, fontSize=7, fillColor=INK))
    d.add(String(140, 1.5, "Lines: bucket averages; gaps = no data collected", fontName=font, fontSize=6.5,
                 fillColor=MUTED))
    return d


def topology(view, devices, width, height, font="Helvetica"):
    """Topology diagram from the configured GNS3 layout with SNMP status overlay."""
    d = Drawing(width, height)
    nodes = view.get("nodes", [])
    if not nodes:
        return d
    pad = 34
    xs, ys = [n["x"] for n in nodes], [n["y"] for n in nodes]
    sx = (width - 2 * pad) / max(1, max(xs) - min(xs))
    sy = (height - 2 * pad) / max(1, max(ys) - min(ys))
    # PDF y axis points up: invert
    pos = {n["id"]: (pad + (n["x"] - min(xs)) * sx, height - pad - (n["y"] - min(ys)) * sy) for n in nodes}
    for link in view.get("links", []):
        (x1, y1), (x2, y2) = pos[link["a"]["node"]], pos[link["b"]["node"]]
        color = {"up": OK, "down": CRIT}.get(link["state"], UNKNOWN)
        dash = None if link["state"] == "up" else ([4, 3] if link["state"] == "down" else [1.5, 2.5])
        d.add(Line(x1, y1, x2, y2, strokeColor=color, strokeWidth=1.4, strokeDashArray=dash))
    ips = {dev["device"]: dev["ip"] for dev in devices}
    status_color = {"REACHABLE": OK, "UNREACHABLE": CRIT, "NO_DATA": UNKNOWN}
    bold = f"{font}-Bold" if font != "Helvetica" else "Helvetica-Bold"
    for n in nodes:
        x, y = pos[n["id"]]
        if n["type"] == "router":
            w, h = 70, 30
            c = status_color.get(n.get("status"), UNKNOWN)
            d.add(Rect(x - w / 2, y - h / 2, w, h, rx=4, ry=4, fillColor=colors.white, strokeColor=c, strokeWidth=1.6))
            d.add(Rect(x - w / 2, y - h / 2, 3.5, h, fillColor=c, strokeColor=None))
            d.add(String(x + 2, y + 1.5, n["id"], fontName=bold, fontSize=8.5, fillColor=INK, textAnchor="middle"))
            d.add(String(x + 2, y - 8, ips.get(n["id"], ""), fontName=font, fontSize=6, fillColor=MUTED, textAnchor="middle"))
        else:
            w, h = 52, 16
            d.add(Rect(x - w / 2, y - h / 2, w, h, rx=3, ry=3, fillColor=colors.HexColor("#FAFAFA"),
                       strokeColor=LINE, strokeWidth=0.8))
            d.add(String(x, y - 2.5, n["id"], fontName=font, fontSize=6.5, fillColor=INK, textAnchor="middle"))
    # legend
    items = (("Both ends up", OK, None), ("An end down", CRIT, [4, 3]), ("Unknown / unreachable", UNKNOWN, [1.5, 2.5]))
    x = 0
    for label, color, dash in items:
        d.add(Line(x, 4, x + 16, 4, strokeColor=color, strokeWidth=1.4, strokeDashArray=dash))
        d.add(String(x + 20, 1.8, label, fontName=font, fontSize=6.5, fillColor=INK))
        x += 26 + len(label) * 3.4
    return d
