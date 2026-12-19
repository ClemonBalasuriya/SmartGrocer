"""SmartGrocer 3.0 - report exports: Excel (.xlsx), PDF and CSV (Phase 8).

Takes a report from report_catalog (title, columns, rows) and returns the
file's bytes, so the till can save it and the dashboard can send it as a
download. Excel needs openpyxl, PDF needs reportlab (both in
requirements.txt); CSV needs nothing extra.
"""

from __future__ import annotations

import csv
import io

SHOP_NAME = "SmartGrocer"


def _value(kind: str, v):
    if v is None:
        return ""
    if kind == "money":
        try:
            return round(float(v), 2)
        except (TypeError, ValueError):
            return v
    if kind == "int":
        try:
            return int(v)
        except (TypeError, ValueError):
            return v
    return v


def to_csv(report) -> bytes:
    title, cols, rows = report
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([label or key for key, label, _ in cols])
    for r in rows:
        w.writerow([_value(kind, r.get(key)) for key, _, kind in cols])
    return buf.getvalue().encode("utf-8-sig")   # Excel opens UTF-8 CSV correctly with the BOM


def to_xlsx(report, period: str = "", shop_name: str = SHOP_NAME) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    title, cols, rows = report
    wb = Workbook()
    ws = wb.active
    ws.title = "".join("-" if ch in '\\/*?:[]' else ch for ch in title)[:31]  # Excel forbids these
    ws.append([f"{shop_name} - {title}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([period])
    ws.append([])
    ws.append([label or key for key, label, _ in cols])
    head = ws.max_row
    for c in ws[head]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0F766E")
        c.alignment = Alignment(horizontal="center")
    for r in rows:
        ws.append([_value(kind, r.get(key)) for key, _, kind in cols])
    for i, (key, label, kind) in enumerate(cols, start=1):
        letter = get_column_letter(i)
        width = max([len(str(label or key))] + [len(str(r.get(key) or "")) for r in rows[:500]]) + 2
        ws.column_dimensions[letter].width = min(max(width, 8), 50)
        if kind == "money":
            for cell in ws[letter][head:]:
                cell.number_format = "#,##0.00"
    if rows and any(kind == "money" for _, _, kind in cols) and title != "Profit and loss":
        total_row = ["TOTAL"] + [""] * (len(cols) - 1)
        ws.append(total_row)
        last = ws.max_row
        ws.cell(last, 1).font = Font(bold=True)
        for i, (key, _, kind) in enumerate(cols, start=1):
            if kind == "money" and i > 1:
                letter = get_column_letter(i)
                ws.cell(last, i, f"=SUM({letter}{head + 1}:{letter}{last - 1})").number_format = "#,##0.00"
                ws.cell(last, i).font = Font(bold=True)
    ws.freeze_panes = ws.cell(head + 1, 1)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def to_pdf(report, period: str = "", shop_name: str = SHOP_NAME) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    title, cols, rows = report
    wide = len(cols) > 5
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4) if wide else A4, leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=title)
    styles = getSampleStyleSheet()
    story = [Paragraph(f"{shop_name} - {title}", styles["Title"]), Paragraph(period, styles["Normal"]),
             Spacer(1, 6)]
    data = [[label or key for key, label, _ in cols]]
    for r in rows:
        line = []
        for key, _, kind in cols:
            v = _value(kind, r.get(key))
            line.append(f"{v:,.2f}" if kind == "money" and isinstance(v, (int, float)) else str(v))
        data.append(line)
    if len(data) == 1:
        data.append(["Nothing to show for this period."] + [""] * (len(cols) - 1))
    table = Table(data, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0F766E")),
             ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
             ("FONTSIZE", (0, 0), (-1, -1), 8), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
             ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")])]
    for i, (_, _, kind) in enumerate(cols):
        if kind in ("money", "num", "int"):
            style.append(("ALIGN", (i, 1), (i, -1), "RIGHT"))
    table.setStyle(TableStyle(style))
    story.append(table)
    doc.build(story)
    return buf.getvalue()


FORMATS = {"csv": ("text/csv", to_csv), "xlsx": (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", to_xlsx), "pdf": ("application/pdf", to_pdf)}


def export(report, fmt: str, period: str = "", shop_name: str = SHOP_NAME) -> tuple[bytes, str]:
    """(file bytes, media type)."""
    if fmt not in FORMATS:
        raise ValueError("Format must be csv, xlsx or pdf.")
    media, fn = FORMATS[fmt]
    data = fn(report) if fmt == "csv" else fn(report, period, shop_name)
    return data, media
