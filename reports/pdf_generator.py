"""Network monitoring PDF report (ReportLab) — Djezzy visual identity.

Every figure in the report comes from :class:`utils.analyser.NetworkAnalysis`
and :mod:`utils.alerts`, i.e. exactly the same calculations as the dashboard.

Structure: cover · 1 Executive summary · 2 Network infrastructure ·
3 Network availability · 4 Traffic analysis · 5 Detailed device information ·
6 Alerts and observations · 7 Technical conclusion.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, KeepTogether, NextPageTemplate,
                                PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)

from reports import charts
from reports.charts import fmt_rate
from utils.alerts import active_alerts, alert_counts
from utils.analyser import NetworkAnalysis, format_duration
from utils.periods import Period, resolve_period

log = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[1]
LOGO = BASE_DIR / "static" / "logoDjeezy.png"

RED = colors.HexColor("#E30613")
INK = colors.HexColor("#171717")
INK3 = colors.HexColor("#3A3A3A")
MUTED = colors.HexColor("#777777")
LIGHT = colors.HexColor("#F4F4F4")
ROW_ALT = colors.HexColor("#F8F8F8")
LINE = colors.HexColor("#E4E4E4")
OK = colors.HexColor("#18864B")
WARN = colors.HexColor("#B86E00")
CRIT = colors.HexColor("#D0021B")
STATUS_COLORS = {"ok": OK, "warning": WARN, "critical": CRIT, "unknown": MUTED}

PAGE_W, PAGE_H = A4
MARGIN = 18 * mm
CONTENT_W = PAGE_W - 2 * MARGIN


# ------------------------------------------------------------------- fonts
def _register_fonts() -> tuple[str, bool]:
    """Use an embedded TrueType font when available (full Unicode); else Helvetica."""
    candidates = [
        ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ("/Library/Fonts/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"),
    ]
    for regular, bold in candidates:
        if Path(regular).exists() and Path(bold).exists():
            try:
                if "Body" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("Body", regular))
                    pdfmetrics.registerFont(TTFont("Body-Bold", bold))
                    pdfmetrics.registerFontFamily("Body", normal="Body", bold="Body-Bold",
                                                  italic="Body", boldItalic="Body-Bold")
                return "Body", True
            except Exception:  # corrupted font file etc.
                log.warning("Could not register font %s", regular)
    return "Helvetica", False


FONT, UNICODE = _register_fonts()
BOLD = "Body-Bold" if FONT == "Body" else "Helvetica-Bold"
_ASCII = {"→": "->", "≥": ">=", "≤": "<=", "σ": "sigma", "±": "+/-", "↔": "<->", "—": "-", "–": "-", "…": "..."}


def txt(value) -> str:
    """Escape for Paragraph markup; replace glyphs Helvetica cannot render."""
    text = escape(str(value if value is not None else "—"))
    if not UNICODE:
        for k, v in _ASCII.items():
            text = text.replace(k, v)
    return text


# ------------------------------------------------------------------ styles
def _styles():
    s = {}
    s["body"] = ParagraphStyle("body", fontName=FONT, fontSize=9.2, leading=13.2, textColor=INK3)
    s["small"] = ParagraphStyle("small", parent=s["body"], fontSize=7.6, leading=10, textColor=MUTED)
    s["cell"] = ParagraphStyle("cell", parent=s["body"], fontSize=7.8, leading=9.8, textColor=INK)
    s["cell_b"] = ParagraphStyle("cell_b", parent=s["cell"], fontName=BOLD)
    s["head"] = ParagraphStyle("head", parent=s["cell"], fontName=BOLD, textColor=colors.white, fontSize=7.4)
    s["h1"] = ParagraphStyle("h1", fontName=BOLD, fontSize=16, leading=20, textColor=INK, spaceBefore=2, spaceAfter=8)
    s["h2"] = ParagraphStyle("h2", fontName=BOLD, fontSize=11, leading=14, textColor=INK, spaceBefore=10, spaceAfter=5)
    s["h3"] = ParagraphStyle("h3", fontName=BOLD, fontSize=9.5, leading=12, textColor=INK, spaceBefore=6, spaceAfter=3)
    s["kpi_label"] = ParagraphStyle("kl", fontName=BOLD, fontSize=6.6, leading=8, textColor=MUTED)
    s["kpi_value"] = ParagraphStyle("kv", fontName=BOLD, fontSize=15, leading=18, textColor=INK)
    s["kpi_hint"] = ParagraphStyle("kh", fontName=FONT, fontSize=6.6, leading=8, textColor=MUTED)
    s["bullet"] = ParagraphStyle("bullet", parent=s["body"], leftIndent=10, bulletIndent=0, spaceAfter=2)
    s["caption"] = ParagraphStyle("caption", parent=s["small"], spaceBefore=3, spaceAfter=8, alignment=TA_LEFT)
    return s


ST = _styles()


def P(text, style="body"):
    return Paragraph(text, ST[style])


def section(number: int, title: str, intro: str | None = None) -> list:
    head = Table([[Paragraph(f'<font color="#E30613">{number:02d}</font>', ST["h1"]), Paragraph(txt(title), ST["h1"])]],
                 colWidths=[12 * mm, CONTENT_W - 12 * mm])
    head.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 1.2, RED), ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    items = [head, Spacer(1, 8)]
    if intro:
        items.append(P(intro, "small"))
        items.append(Spacer(1, 6))
    return items


def data_table(header, rows, widths, align_right=(), status_col=None, zebra=True, font_size=None):
    """Professional table: charcoal header, light zebra rows, horizontal rules only."""
    body = [[Paragraph(txt(h), ST["head"]) for h in header]]
    for row in rows:
        cells = []
        for i, value in enumerate(row):
            if isinstance(value, Paragraph):
                cells.append(value)
            else:
                cells.append(Paragraph(txt(value), ST["cell_b"] if i == 0 else ST["cell"]))
        body.append(cells)
    table = Table(body, colWidths=widths, repeatRows=1, hAlign="LEFT")
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), INK),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
    ]
    if zebra:
        for r in range(2, len(body), 2):
            style.append(("BACKGROUND", (0, r), (-1, r), ROW_ALT))
    for col in align_right:
        for r in range(len(body)):
            cell = body[r][col]
            cell.style = ParagraphStyle(f"r{col}", parent=cell.style, alignment=2)
    table.setStyle(TableStyle(style))
    return table


def status_text(label: str, level: str) -> Paragraph:
    color = {"ok": "#18864B", "warn": "#B86E00", "crit": "#D0021B", "neutral": "#6B6B6B"}[level]
    return Paragraph(f'<font color="{color}"><b>{txt(label)}</b></font>', ST["cell"])


DEVICE_STATUS = {"REACHABLE": ("Reachable", "ok"), "UNREACHABLE": ("Unreachable", "crit"), "NO_DATA": ("No data", "neutral")}
IF_LEVEL = {"up": "ok", "down": "crit", "admin_down": "neutral", "other": "warn"}
SEVERITY = {"critical": ("Critical", "crit"), "warning": ("Warning", "warn"), "info": ("Info", "neutral")}


def kpi_grid(items, columns=4):
    """items = [(label, value, hint, accent)] rendered as a grid of KPI cards."""
    cells, row = [], []
    width = CONTENT_W / columns
    for label, value, hint, accent in items:
        content = [Paragraph(txt(label).upper(), ST["kpi_label"]),
                   Paragraph(f'<font color="{accent or "#171717"}">{txt(value)}</font>', ST["kpi_value"]),
                   Paragraph(txt(hint or ""), ST["kpi_hint"])]
        row.append(content)
        if len(row) == columns:
            cells.append(row)
            row = []
    if row:
        cells.append(row + [""] * (columns - len(row)))
    table = Table(cells, colWidths=[width] * columns)
    style = [("BOX", (0, 0), (-1, -1), 0.6, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.6, LINE),
             ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 7),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 7), ("LEFTPADDING", (0, 0), (-1, -1), 8),
             ("BACKGROUND", (0, 0), (-1, -1), colors.white)]
    table.setStyle(TableStyle(style))
    return table


def kv_table(pairs, label_width=42 * mm):
    rows = [[Paragraph(txt(k), ST["small"]), v if isinstance(v, Paragraph) else Paragraph(txt(v), ST["cell"])]
            for k, v in pairs]
    table = Table(rows, colWidths=[label_width, CONTENT_W - label_width], hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                               ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    return table


def end_status(end) -> str:
    if not end.get("status"):
        return "not polled"
    return f"{end['status']} (last known)" if end.get("stale") else end["status"]


def fmt_time(iso, seconds=True):
    if not iso:
        return "—"
    return iso.replace("T", " ") if seconds else iso.replace("T", " ")[:16]


def fmt_pct(value, digits=1):
    return "—" if value is None else f"{value:.{digits}f}%"


# ----------------------------------------------------------- page drawing
class NumberedCanvas(rl_canvas.Canvas):
    """Two-pass canvas so the footer can print 'Page X of Y'."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            if self._pageNumber > 1:
                self.setFont(FONT, 7.5)
                self.setFillColor(MUTED)
                self.drawRightString(PAGE_W - MARGIN, 10 * mm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


class ReportContext:
    def __init__(self, analysis: NetworkAnalysis, period: Period, device: str | None, generated: datetime):
        self.analysis = analysis
        self.period = period
        self.device = device
        self.generated = generated
        scope = device or "NET"
        self.reference = f"BBD-{generated:%Y%m%d-%H%M%S}-{scope}"
        self.scope_label = f"Device {device}" if device else f"Whole network ({len(analysis.settings.devices)} routers)"


def _draw_cover(c: rl_canvas.Canvas, ctx: ReportContext, cover_facts):
    c.saveState()
    # Left red band and top rule
    c.setFillColor(RED)
    c.rect(0, 0, 9 * mm, PAGE_H, stroke=0, fill=1)
    if LOGO.exists():
        c.drawImage(str(LOGO), MARGIN + 4 * mm, PAGE_H - 52 * mm, width=30 * mm, height=28 * mm,
                    preserveAspectRatio=True, mask="auto")
    c.setFillColor(MUTED)
    c.setFont(BOLD, 8)
    c.drawString(MARGIN + 40 * mm, PAGE_H - 33 * mm, "OPTIMUM TELECOM ALGÉRIE · DJEZZY" if UNICODE else "OPTIMUM TELECOM ALGERIE - DJEZZY")
    c.setFont(FONT, 8)
    c.drawString(MARGIN + 40 * mm, PAGE_H - 38 * mm, "Network Architecture Department")

    y = PAGE_H - 105 * mm
    c.setFillColor(RED)
    c.rect(MARGIN + 4 * mm, y + 26 * mm, 18 * mm, 1.6 * mm, stroke=0, fill=1)
    c.setFillColor(INK)
    c.setFont(BOLD, 30)
    c.drawString(MARGIN + 4 * mm, y + 12 * mm, "NETWORK MONITORING")
    c.drawString(MARGIN + 4 * mm, y, "REPORT")
    c.setFont(FONT, 14)
    c.setFillColor(INK3)
    c.drawString(MARGIN + 4 * mm, y - 12 * mm, "BackboneDashboard")
    c.setFont(FONT, 10)
    c.setFillColor(MUTED)
    c.drawString(MARGIN + 4 * mm, y - 19 * mm, ctx.scope_label)

    # Facts block
    top = y - 40 * mm
    c.setStrokeColor(LINE)
    c.setLineWidth(0.6)
    for i, (label, value) in enumerate(cover_facts):
        yy = top - i * 11 * mm
        c.line(MARGIN + 4 * mm, yy - 4 * mm, PAGE_W - MARGIN, yy - 4 * mm)
        c.setFont(BOLD, 7)
        c.setFillColor(MUTED)
        c.drawString(MARGIN + 4 * mm, yy + 1.5 * mm, label.upper())
        c.setFont(FONT, 10)
        c.setFillColor(INK)
        c.drawString(MARGIN + 52 * mm, yy + 1.2 * mm, value)

    c.setFont(FONT, 7)
    c.setFillColor(MUTED)
    c.drawString(MARGIN + 4 * mm, 16 * mm, "Generated automatically from SNMPv2c measurements of the GNS3 backbone lab. "
                 "Internal document.")
    c.drawRightString(PAGE_W - MARGIN, 16 * mm, ctx.reference)
    c.restoreState()


def _draw_page(c: rl_canvas.Canvas, ctx: ReportContext):
    c.saveState()
    if LOGO.exists():
        c.drawImage(str(LOGO), MARGIN, PAGE_H - 14 * mm, width=8 * mm, height=8 * mm,
                    preserveAspectRatio=True, mask="auto")
    c.setFont(BOLD, 8)
    c.setFillColor(INK)
    c.drawString(MARGIN + 10 * mm, PAGE_H - 10.2 * mm, "Network Monitoring Report")
    c.setFont(FONT, 7.5)
    c.setFillColor(MUTED)
    c.drawString(MARGIN + 10 * mm, PAGE_H - 13.6 * mm, f"BackboneDashboard · {ctx.scope_label}" if UNICODE
                 else f"BackboneDashboard - {ctx.scope_label}")
    c.drawRightString(PAGE_W - MARGIN, PAGE_H - 10.2 * mm, ctx.reference)
    c.setStrokeColor(RED)
    c.setLineWidth(1.2)
    c.line(MARGIN, PAGE_H - 16.5 * mm, PAGE_W - MARGIN, PAGE_H - 16.5 * mm)
    # footer
    c.setStrokeColor(LINE)
    c.setLineWidth(0.5)
    c.line(MARGIN, 14 * mm, PAGE_W - MARGIN, 14 * mm)
    c.setFont(FONT, 7)
    c.setFillColor(MUTED)
    period = ctx.period.describe()
    if not UNICODE:
        period = period.replace("→", "->")
    c.drawString(MARGIN, 10 * mm, f"Generated {ctx.generated:%Y-%m-%d %H:%M}  |  Period: {period}")
    c.restoreState()


# ------------------------------------------------------------- narrative
def interpretation(a: NetworkAnalysis, ctx: ReportContext, devices, alerts, period_stats, coverage) -> list[str]:
    k, f = a.kpis, a.freshness
    out = []
    if not f["has_data"]:
        return ["No measurement is available. Start the SNMP collector to produce a meaningful report."]
    scoped = [d for d in devices if not ctx.device or d["device"] == ctx.device]
    reachable = [d["device"] for d in scoped if d["status"] == "REACHABLE"]
    unreachable = [d for d in scoped if d["status"] == "UNREACHABLE"]
    sentence = (f"At the latest collection cycle ({fmt_time(f['last_poll'])}), {len(reachable)} of {len(scoped)} "
                f"monitored router{'s' if len(scoped) > 1 else ''} answered SNMP")
    if unreachable:
        sentence += "; " + ", ".join(f"{d['device']} ({d['ip']}, last successful poll {fmt_time(d['last_seen'])})"
                                     for d in unreachable) + (" did" if len(unreachable) == 1 else " did") + " not respond"
    out.append(sentence + ".")
    if not f["is_fresh"]:
        out.append(f"<b>The collector has not reported for {format_duration(f['age_seconds'])}.</b> "
                   "This report therefore describes the last known state of the network, not its current state.")
    rows = [r for r in a.interface_rows(ctx.device) if not r["stale"]]
    if rows:
        up = sum(r["category"] == "up" for r in rows)
        down = [r for r in rows if r["category"] == "down"]
        cabled_down = [r for r in down if r["cabled"]]
        text = (f"Reachable routers report {len(rows)} interfaces: {up} operationally up and {len(down)} down")
        if down:
            text += (f"; {len(cabled_down)} of the down interfaces {'is' if len(cabled_down) == 1 else 'are'} cabled in the topology"
                     if cabled_down else "; none of the down interfaces is cabled in the GNS3 topology (unused switch ports)")
        out.append(text + ".")
    peaks = [d for d in period_stats if d["in_max"] is not None or d["out_max"] is not None]
    if peaks:
        top = max(peaks, key=lambda d: max(d["in_max"] or 0, d["out_max"] or 0))
        direction = "inbound" if (top["in_max"] or 0) >= (top["out_max"] or 0) else "outbound"
        value = max(top["in_max"] or 0, top["out_max"] or 0)
        when = top["in_peak_at"] if direction == "inbound" else top["out_peak_at"]
        t = a.settings.thresholds
        out.append(f"Over the period, the highest device throughput was {fmt_rate(value)} {direction} on {top['device']} "
                   f"({fmt_time(when)}). " + (
                       f"All measured rates stay below the warning threshold ({t.traffic_warning_mbps:g} Mbps)."
                       if value < t.traffic_warning_mbps else "Configured traffic thresholds were exceeded (see section 6)."))
    avail = [d for d in period_stats if d["availability_pct"] is not None]
    if avail:
        low, high = min(avail, key=lambda d: d["availability_pct"]), max(avail, key=lambda d: d["availability_pct"])
        if len(avail) == 1:
            span = f"was {low['availability_pct']:.2f}% ({low['device']})"
        else:
            span = (f"ranged from {low['availability_pct']:.2f}% ({low['device']}) to "
                    f"{high['availability_pct']:.2f}% ({high['device']})")
        out.append(f"SNMP availability over {coverage['cycles']:,} collection cycles {span}. "
                   f"Data coverage of the period is {fmt_pct(coverage['coverage_pct'])}: time when the collector was "
                   "not running is excluded, not counted as downtime.")
    return out


def conclusion(a, ctx, devices, alerts, coverage) -> list[str]:
    counts = alert_counts(alerts)
    status = a.overall_status(alerts)
    out = [f"Overall network status: <b>{status['label']}</b>{'' if status['is_fresh'] else ' (last known state)'} — "
           f"{counts['critical']} critical, {counts['warning']} warning and {counts['info']} informational observation(s)."]
    recs = []
    scoped = [d for d in devices if not ctx.device or d["device"] == ctx.device]
    unreachable = [d["device"] for d in scoped if d["status"] == "UNREACHABLE"]
    if unreachable:
        recs.append(f"Verify that {', '.join(unreachable)} {'is' if len(unreachable) == 1 else 'are'} running in GNS3 and "
                    "that the management path and SNMP agent answer from the collector host.")
    if any(x["rule"] == "link_down" for x in alerts):
        recs.append("Investigate the cabled links reported down in section 6.")
    if not a.freshness["is_fresh"] and a.freshness["has_data"]:
        recs.append("Restart the collector (python -m collector.snmp_collector) to resume monitoring.")
    if coverage["coverage_pct"] is not None and coverage["coverage_pct"] < 80:
        recs.append(f"Collection coverage is {fmt_pct(coverage['coverage_pct'])}; run the collector continuously for "
                    "statistically reliable availability and traffic trends.")
    if a.reachability_source != "poll log":
        recs.append("Device availability is inferred from the metrics file; the updated collector records explicit "
                    "poll outcomes (data/poll_log.csv) for exact availability.")
    if not recs:
        recs.append("No corrective action is required based on the collected measurements.")
    return out, recs


# ---------------------------------------------------------------- builder
def build_story(ctx: ReportContext) -> list:
    a = ctx.analysis
    period, device = ctx.period, ctx.device
    devices = a.device_summaries()
    scoped_devices = [d for d in devices if not device or d["device"] == device]
    period_stats = [d for d in a.device_period_stats(period) if not device or d["device"] == device]
    coverage = a.coverage(period)
    alerts = active_alerts(a, device)
    counts = alert_counts(alerts)
    k = a.kpis
    status = a.overall_status(alerts)

    story: list = [NextPageTemplate("content"), PageBreak()]

    # 1 ── Executive summary ------------------------------------------------
    story += section(1, "Executive summary", f"Period analysed: {txt(period.describe())}. Scope: {txt(ctx.scope_label)}.")
    color = {"ok": "#18864B", "warning": "#B86E00", "critical": "#D0021B"}.get(status["level"], "#6B6B6B")
    banner = Table([[Paragraph(f'<font color="white"><b>NETWORK STATUS: {txt(status["label"]).upper()}</b>'
                               f'{"" if status["is_fresh"] else " — LAST KNOWN STATE"}</font>', ST["body"]),
                     Paragraph(f'<font color="white">{counts["critical"]} critical · {counts["warning"]} warning · '
                               f'{counts["info"]} info</font>', ST["body"])]],
                   colWidths=[CONTENT_W * 0.62, CONTENT_W * 0.38])
    banner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(color)),
                                ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                                ("LEFTPADDING", (0, 0), (-1, -1), 9), ("ALIGN", (1, 0), (1, 0), "RIGHT")]))
    story += [banner, Spacer(1, 8)]

    if device:
        d = scoped_devices[0]
        ps = period_stats[0] if period_stats else {}
        kpis = [("Device status", DEVICE_STATUS[d["status"]][0], f"at {fmt_time(a.freshness['last_poll'], False)}",
                 "#D0021B" if d["status"] != "REACHABLE" else None),
                ("Interfaces", d["interfaces"], f"{d['interfaces_up']} up · {d['interfaces_down']} down", None),
                ("SNMP availability", fmt_pct(ps.get("availability_pct"), 2), "in period", None),
                ("Cabled ports down", d["cabled_ports_down"], "topology links", "#D0021B" if d["cabled_ports_down"] else None),
                ("Avg inbound", fmt_rate(ps.get("in_avg")), "device throughput", None),
                ("Avg outbound", fmt_rate(ps.get("out_avg")), "device throughput", None),
                ("Peak inbound", fmt_rate(ps.get("in_max")), fmt_time(ps.get("in_peak_at"), False), None),
                ("Peak outbound", fmt_rate(ps.get("out_max")), fmt_time(ps.get("out_peak_at"), False), None)]
    else:
        kpis = [("Monitored devices", k["devices_total"], "routers in inventory", None),
                ("Devices online", k["devices_reachable"], "answered SNMP at last poll", None),
                ("Devices offline", k["devices_unreachable"] + k["devices_no_data"], "no SNMP answer",
                 "#D0021B" if k["devices_unreachable"] + k["devices_no_data"] else None),
                ("Total interfaces", k["interfaces_total"], f"{k['interfaces_stale']} last known", None),
                ("Active interfaces", k["interfaces_up"], "oper. up, reachable devices", None),
                ("Interfaces down", k["interfaces_down"], f"{k['cabled_ports_down']} cabled", "#D0021B" if k["cabled_ports_down"] else None),
                ("Avg inbound", fmt_rate(k["avg_in_mbps"]), f"per active physical port (n={k['avg_sample_size']})", None),
                ("Avg outbound", fmt_rate(k["avg_out_mbps"]), f"per active physical port (n={k['avg_sample_size']})", None)]
    story += [kpi_grid(kpis), Spacer(1, 4),
              P("Status counts and averages describe the latest collection cycle; period figures are labelled as such.", "small"),
              Spacer(1, 6), P("<b>Interpretation</b>", "h3")]
    story += [P(f"• {t}", "bullet") for t in interpretation(a, ctx, devices, alerts, period_stats, coverage)]

    # 2 ── Infrastructure ---------------------------------------------------
    story += [PageBreak()] + section(2, "Network infrastructure overview",
                                     "Device inventory from config/monitoring.json; topology copied from the GNS3 project. "
                                     "Interface counts are those reported by SNMP (ifDescr).")
    story.append(data_table(
        ["Device", "Management IP", "Role", "Platform", "Interfaces", "sysName"],
        [[d["device"], d["ip"], d["role"], d["model"], d["interfaces"], d["sys_name"] or "not collected"] for d in scoped_devices],
        [22 * mm, 30 * mm, 26 * mm, 52 * mm, 18 * mm, CONTENT_W - 148 * mm], align_right=(4,)))
    story.append(Spacer(1, 10))
    topo = a.topology_view()
    story.append(KeepTogether([P("<b>Topology</b>", "h3"),
                               charts.topology(topo, devices, CONTENT_W, 92 * mm, FONT),
                               P(f"Figure 1 — {txt(topo['source'])}. Link colour from the SNMP operational status of the "
                                 "router-side ports at the latest cycle; servers, switch, NAT and cloud are not polled.", "caption")]))
    core_links = [l for l in topo["links"] if l["monitored_ends"] == 2
                  and (not device or device in (l["a"]["node"], l["b"]["node"]))]
    if core_links:
        story.append(KeepTogether([P("<b>Router-to-router links</b>", "h3"), data_table(
            ["End A", "Status A", "End B", "Status B", "Link"],
            [[f"{l['a']['node']} {l['a']['port']}", end_status(l["a"]), f"{l['b']['node']} {l['b']['port']}",
              end_status(l["b"]),
              status_text({"up": "Up", "down": "Down", "unknown": "Unknown"}[l["state"]],
                          {"up": "ok", "down": "crit", "unknown": "neutral"}[l["state"]])] for l in core_links],
            [48 * mm, 24 * mm, 48 * mm, 24 * mm, CONTENT_W - 144 * mm])]))

    # 3 ── Availability -------------------------------------------------------
    story += [PageBreak()] + section(3, "Network availability",
                                     f"Reachability source: {txt(a.reachability_source)}. Availability = cycles in which the "
                                     "device answered SNMP ÷ collection cycles in the period. No uptime is claimed for "
                                     "periods without collection.")
    status_by = {d["device"]: d for d in devices}
    story.append(data_table(
        ["Device", "Status at last cycle", "Last successful poll", "Reachable cycles", "Availability"],
        [[p["device"], status_text(*DEVICE_STATUS[status_by[p["device"]]["status"]]),
          fmt_time(status_by[p["device"]]["last_seen"]), f"{p['reachable_cycles']:,} / {p['cycles']:,}",
          fmt_pct(p["availability_pct"], 2)] for p in period_stats],
        [26 * mm, 36 * mm, 42 * mm, 36 * mm, CONTENT_W - 140 * mm], align_right=(3, 4)))
    story.append(Spacer(1, 10))
    story.append(KeepTogether([P("<b>Interface operational status (latest poll of each device)</b>", "h3"), data_table(
        ["Device", "Interfaces", "Up", "Down", "Admin down", "Other", "Cabled ports down", "Values"],
        [[d["device"], d["interfaces"], d["interfaces_up"], d["interfaces_down"], d["interfaces_admin_down"],
          d["interfaces_other"], d["cabled_ports_down"], "last known" if d["values_are_last_known"] else "current"]
         for d in scoped_devices],
        [24 * mm, 20 * mm, 16 * mm, 16 * mm, 22 * mm, 16 * mm, 30 * mm, CONTENT_W - 144 * mm], align_right=(1, 2, 3, 4, 5, 6))]))
    issues = [d for d in scoped_devices if d["status"] != "REACHABLE"]
    story.append(Spacer(1, 8))
    story.append(P("<b>Devices with connectivity issues</b>", "h3"))
    if issues:
        story += [P(f"• <b>{txt(d['device'])}</b> ({txt(d['ip'])}): {txt(DEVICE_STATUS[d['status']][0].lower())} at the "
                    f"latest cycle; last successful poll {txt(fmt_time(d['last_seen']))}"
                    f"{'; unreachable since ' + txt(fmt_time(d['unreachable_since'])) if d['unreachable_since'] else ''}.",
                    "bullet") for d in issues]
    else:
        story.append(P("All devices in scope answered SNMP at the latest cycle.", "body"))
    down_rows = [r for r in a.interface_rows(device) if r["category"] != "up" and not r["stale"]]
    cabled_down = [r for r in down_rows if r["cabled"]]
    story.append(P("<b>Interfaces currently down</b>", "h3"))
    if down_rows:
        story.append(P(f"{len(down_rows)} interface(s) are not operationally up on reachable devices; "
                       f"{len(cabled_down)} of them are cabled in the topology. Ports not cabled in GNS3 are expected "
                       "to be down and are not treated as faults.", "body"))
        story.append(Spacer(1, 4))

        def short(name):
            return name.replace("FastEthernet", "Fa").replace("GigabitEthernet", "Gi")

        summary_rows = []
        for d in scoped_devices:
            mine = [r for r in down_rows if r["device"] == d["device"]]
            if not mine:
                continue
            cabled = [f"{short(r['interface'])} ({r['status']}, to {r['peer']})" for r in mine if r["cabled"]]
            physical = [short(r["interface"]) for r in mine if not r["cabled"] and not r["virtual"]]
            logical = [short(r["interface"]) for r in mine if r["virtual"]]
            summary_rows.append([
                d["device"],
                Paragraph(f'<font color="#D0021B"><b>{txt(", ".join(cabled))}</b></font>', ST["cell"]) if cabled
                else status_text("None", "ok"),
                ", ".join(physical) or "—", ", ".join(logical) or "—"])
        story.append(data_table(["Device", "Cabled links down (fault)", "Ports not cabled in GNS3 (expected)",
                                 "Logical interfaces down"], summary_rows,
                                [22 * mm, 46 * mm, 72 * mm, CONTENT_W - 140 * mm]))
    elif all(d["status"] != "REACHABLE" for d in scoped_devices):
        story.append(P("No current interface data: the device(s) in scope did not answer the latest poll. "
                       "Last known interface states are listed in section 5.", "body"))
    else:
        story.append(P("No interface is down on the reachable devices.", "body"))

    # 4 ── Traffic analysis -----------------------------------------------------
    story += [PageBreak()] + section(4, "Traffic analysis",
                                     "Device throughput = sum of the rates of its physical interfaces in a cycle (logical "
                                     "Vlan/Loopback interfaces excluded to avoid double counting). Rates are derived from "
                                     "64-bit octet counters; unknown rates are excluded, never counted as zero.")
    series = a.traffic_series(period, device)
    labels = [b[5:16].replace("T", " ") for b in series["buckets"]]
    y_max = max([v for s in series["series"] for key in ("in_avg", "out_avg") for v in s[key] if v is not None] or [0])
    story.append(P(f"<b>Traffic evolution</b> — {txt(period.describe())}; {txt(series.get('bucket') or '')} buckets", "h3"))
    story.append(charts.legend(CONTENT_W, FONT))
    chart_w = CONTENT_W / 2 - 3 * mm if len(series["series"]) > 1 else CONTENT_W
    cells, row = [], []
    for s in series["series"]:
        row.append(charts.line_chart(labels, [(s["in_avg"], charts.RED, "in"), (s["out_avg"], charts.BLUE, "out")],
                                     chart_w, 52 * mm if len(series["series"]) > 1 else 70 * mm,
                                     y_max=y_max, title=s["key"], font=FONT))
        if len(row) == (2 if len(series["series"]) > 1 else 1):
            cells.append(row)
            row = []
    if row:
        cells.append(row + [""])
    if cells:
        grid = Table(cells, colWidths=[chart_w + 3 * mm] * len(cells[0]))
        grid.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 4)]))
        story.append(grid)
    story.append(P("Figure 2 — Average device throughput per bucket on a shared scale. Breaks in a line are periods "
                   "without measurements.", "caption"))

    if not device:
        story.append(KeepTogether([P("<b>Device comparison (period averages)</b>", "h3"),
                                   charts.bar_chart([d["device"] for d in period_stats], [d["in_avg"] for d in period_stats],
                                                    [d["out_avg"] for d in period_stats], CONTENT_W, 55 * mm, FONT),
                                   P("Figure 3 — Average device throughput in the period.", "caption")]))
    story.append(KeepTogether([P("<b>Throughput statistics</b>", "h3"), data_table(
        ["Device", "Avg in", "P95 in", "Peak in", "Peak in at", "Avg out", "P95 out", "Peak out", "Peak out at"],
        [[d["device"], fmt_rate(d["in_avg"]), fmt_rate(d["in_p95"]), fmt_rate(d["in_max"]), fmt_time(d["in_peak_at"], False),
          fmt_rate(d["out_avg"]), fmt_rate(d["out_p95"]), fmt_rate(d["out_max"]), fmt_time(d["out_peak_at"], False)]
         for d in period_stats],
        [17 * mm, 17 * mm, 17 * mm, 18 * mm, 24 * mm, 17 * mm, 17 * mm, 18 * mm, CONTENT_W - 145 * mm],
        align_right=(1, 2, 3, 5, 6, 7))]))
    if_stats = [r for r in a.interface_period_stats(period, device) if not r["virtual"]]
    top = sorted([r for r in if_stats if (r["in_max"] or 0) + (r["out_max"] or 0) > 0],
                 key=lambda r: -max(r["in_max"] or 0, r["out_max"] or 0))[:10]
    if top:
        story.append(Spacer(1, 6))
        story.append(KeepTogether([P("<b>Highest traffic interfaces</b>", "h3"), data_table(
            ["Device", "Interface", "Connected to", "Avg in", "Peak in", "Avg out", "Peak out"],
            [[r["device"], r["interface"], r["peer"] or "—", fmt_rate(r["in_avg"]), fmt_rate(r["in_max"]),
              fmt_rate(r["out_avg"]), fmt_rate(r["out_max"])] for r in top],
            [18 * mm, 32 * mm, 40 * mm, 20 * mm, 20 * mm, 20 * mm, CONTENT_W - 150 * mm], align_right=(3, 4, 5, 6))]))

    # 5 ── Device details --------------------------------------------------------
    story += [PageBreak()] + section(5, "Detailed device information",
                                     "Per-interface state at each device's latest successful poll, with period statistics.")
    stats_by = {(r["device"], r["interface"]): r for r in a.interface_period_stats(period, device)}
    for i, d in enumerate(scoped_devices):
        rows = a.interface_rows(d["device"])
        ps = next((p for p in period_stats if p["device"] == d["device"]), {})
        head = [P(f"{txt(d['device'])} <font size='8' color='#777777'>· {txt(d['ip'])} · {txt(d['role'])}</font>", "h2"),
                kv_table([("SNMP status", status_text(*DEVICE_STATUS[d["status"]])),
                          ("Last successful poll", fmt_time(d["last_seen"])),
                          ("Availability in period", f"{fmt_pct(ps.get('availability_pct'), 2)} "
                                                     f"({ps.get('reachable_cycles', 0):,} / {ps.get('cycles', 0):,} cycles)"),
                          ("Interfaces", f"{d['interfaces']} — {d['interfaces_up']} up, {d['interfaces_down']} down, "
                                         f"{d['interfaces_admin_down']} admin down"),
                          ("Values", "last known (device unreachable)" if d["values_are_last_known"] else "latest cycle")]),
                Spacer(1, 6)]
        table = data_table(
            ["Interface", "Status", "Connected to", "In", "Out", "Up in period", "Peak in", "Peak out"],
            [[r["interface"] + (" (logical)" if r["virtual"] else ""),
              status_text(r["status"], IF_LEVEL.get(r["category"], "neutral")), r["peer"] or "—",
              fmt_rate(r["in_mbps"]), fmt_rate(r["out_mbps"]),
              fmt_pct(stats_by.get((r["device"], r["interface"]), {}).get("uptime_pct")),
              fmt_rate(stats_by.get((r["device"], r["interface"]), {}).get("in_max")),
              fmt_rate(stats_by.get((r["device"], r["interface"]), {}).get("out_max"))] for r in rows],
            [32 * mm, 24 * mm, 34 * mm, 16 * mm, 16 * mm, 18 * mm, 17 * mm, CONTENT_W - 157 * mm],
            align_right=(3, 4, 5, 6, 7))
        story.append(KeepTogether(head + [table]) if len(rows) <= 24 else KeepTogether(head))
        if len(rows) > 24:
            story.append(table)
        if i < len(scoped_devices) - 1:
            story.append(CondPageBreak(120 * mm))
            story.append(Spacer(1, 10))

    # 6 ── Alerts & observations -------------------------------------------------
    story += [PageBreak()] + section(6, "Alerts and observations",
                                     "Generated from explicit rules evaluated on the latest cycle (see the Alerts page of the "
                                     "dashboard for definitions). No anomaly is reported without a defined detection rule.")
    if alerts:
        story.append(data_table(
            ["Severity", "Observation", "Details", "Since"],
            [[status_text(*SEVERITY[x["severity"]]), Paragraph(f"<b>{txt(x['title'])}</b>", ST["cell"]),
              x["message"], fmt_time(x["since"], False) if x["since"] else "—"] for x in alerts],
            [18 * mm, 40 * mm, CONTENT_W - 86 * mm, 28 * mm]))
    else:
        story.append(P("No alert is active for the selected scope.", "body"))
    events = a.events(period, device, limit=10000)
    if events:
        by_type = {}
        for e in events:
            by_type[e["type"]] = by_type.get(e["type"], 0) + 1
        names = {"device_unreachable": "Device stopped answering SNMP", "device_recovered": "Device answering again",
                 "interface_down": "Interface went down", "interface_up": "Interface came up",
                 "collection_gap": "Collection gap"}
        story.append(Spacer(1, 8))
        story.append(KeepTogether([P(f"<b>Events in the period</b> ({len(events)} total)", "h3"), data_table(
            ["Event type", "Count"], [[names.get(t, t), n] for t, n in sorted(by_type.items(), key=lambda x: -x[1])],
            [80 * mm, 25 * mm], align_right=(1,))]))
        recent = events[:15]
        story.append(Spacer(1, 6))
        story.append(KeepTogether([P("<b>Most recent events</b>", "h3"), data_table(
            ["Time", "Severity", "Device", "Event"],
            [[fmt_time(e["time"]), status_text(*SEVERITY[e["severity"]]), e["device"] or "—", e["message"]] for e in recent],
            [32 * mm, 18 * mm, 18 * mm, CONTENT_W - 68 * mm])]))
    q = a.quality
    story.append(Spacer(1, 8))
    story.append(KeepTogether([P("<b>Data quality and completeness</b>", "h3"), kv_table([
        ("Collection cycles in period", f"{coverage['cycles']:,} (coverage {fmt_pct(coverage['coverage_pct'])}, "
                                        f"median interval {coverage['median_interval_s'] or '—'} s)"),
        ("Collection gaps", f"{len(coverage['gaps'])} gap(s), {format_duration(coverage['gap_seconds_total'])} without data"),
        ("Measurements loaded", f"{q.get('usable_rows', 0):,} usable of {q.get('raw_rows', 0):,} rows"),
        ("Duplicates merged", f"{q.get('duplicate_rows', 0):,}"),
        ("Rows excluded", f"{q.get('excluded_rows', 0):,}" + "".join(
            f" — {ex['rows']:,} rows {fmt_time(ex['start'])} to {fmt_time(ex['end'])}: {ex['reason']}"
            for ex in q.get("exclusions", []) if ex.get("rows"))),
        ("Invalid rows rejected", f"{q.get('rejected_rows', 0):,}"),
        ("Interface capacity", "Not reported by the stored data — utilization is not computed; absolute thresholds apply."
         if not any(r["speed_mbps"] for r in a.interface_rows(device)) else "Reported by ifHighSpeed"),
    ], label_width=46 * mm)]))

    # 7 ── Conclusion --------------------------------------------------------------
    story += [CondPageBreak(70 * mm), Spacer(1, 10)] + section(7, "Technical conclusion")
    summary, recs = conclusion(a, ctx, devices, alerts, coverage)
    story += [P(t, "body") for t in summary]
    story.append(Spacer(1, 4))
    story.append(P("<b>Recommended actions</b>", "h3"))
    story += [P(f"• {txt(r)}", "bullet") for r in recs]
    story.append(Spacer(1, 14))
    story.append(P(f"Report {txt(ctx.reference)} generated {ctx.generated:%Y-%m-%d %H:%M:%S} by BackboneDashboard from "
                   "SNMPv2c measurements. Values are computed with the same rules as the web dashboard.", "small"))
    return story


def generate_pdf(destination, analysis: NetworkAnalysis | None = None, period: Period | None = None,
                 device: str | None = None, generated: datetime | None = None, **_legacy):
    """Write the report to a path or a binary stream.

    ``analysis`` defaults to a fresh analysis of the configured data files.
    """
    if analysis is None or not isinstance(analysis, NetworkAnalysis):
        from settings import get_settings
        from utils.service import MonitoringService
        analysis = MonitoringService(get_settings()).analysis()
    if period is None:
        period = resolve_period("24h", analysis.first_time, analysis.last_time)
    if device and analysis.settings.device(device) is None:
        raise ValueError(f"Unknown device {device!r}")
    generated = generated or datetime.now()
    ctx = ReportContext(analysis, period, device, generated)

    if isinstance(destination, (str, Path)):
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        destination = str(destination)

    f = analysis.freshness
    facts = [
        ("Reference", ctx.reference),
        ("Generated", f"{generated:%Y-%m-%d %H:%M:%S}"),
        ("Monitoring period", period.describe() if UNICODE else period.describe().replace("→", "->")),
        ("Scope", ctx.scope_label),
        ("Devices monitored", f"{len(analysis.settings.devices) if not device else 1}"),
        ("Data status", ("Live" if f["is_fresh"] else f"Stale — last collection {fmt_time(f['last_poll'])}")
         if f["has_data"] else "No data"),
    ]
    if not UNICODE:
        facts = [(k, v.replace("—", "-")) for k, v in facts]

    doc = BaseDocTemplate(destination, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                          topMargin=24 * mm, bottomMargin=20 * mm,
                          title=f"Network Monitoring Report {ctx.reference}", author="BackboneDashboard",
                          subject="SNMP network monitoring report", creator="BackboneDashboard")
    frame = Frame(MARGIN, 20 * mm, CONTENT_W, PAGE_H - 44 * mm, id="content", leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0)
    doc.addPageTemplates([
        PageTemplate(id="cover", frames=[frame], onPage=lambda c, d: _draw_cover(c, ctx, facts)),
        PageTemplate(id="content", frames=[frame], onPage=lambda c, d: _draw_page(c, ctx)),
    ])
    doc.build(build_story(ctx), canvasmaker=NumberedCanvas)
