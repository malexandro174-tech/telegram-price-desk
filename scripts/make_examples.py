"""Сборка примеров. Генератор не требуется для запуска самого бота."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from catalog import HEADER
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph

ROWS = [
    (
        "W-101",
        "опт",
        "Бетон М300",
        "м³",
        5900,
        170,
        "бетон м300|бетона м300|м300|м 300|m300",
        "",
    ),
    (
        "W-102",
        "опт",
        "Арматура А500С 12 мм",
        "т",
        58000,
        2,
        "арматура 12 мм|арматуры 12 мм|арматуру 12 мм|арматура 12|арматуры 12",
        "W-103",
    ),
    (
        "W-103",
        "опт",
        "Арматура А500С 12 мм, партия Б",
        "т",
        59500,
        18,
        "партия б|партии б",
        "",
    ),
    ("W-104", "опт", "Песок карьерный", "т", 850, 95, "песок|песка", ""),
    ("W-105", "опт", "Щебень гранитный", "т", 2350, 80, "щебень|щебня|щебенку", ""),
    ("W-106", "опт", "Цемент М500", "меш.", 520, 130, "цемент|цемента|м500", ""),
    (
        "C-201",
        "клиника",
        "Консультация стоматолога",
        "приём",
        1500,
        1,
        "консультация стоматолога|консультацию стоматолога|консультации стоматолога|прием стоматолога|прием к стоматологу",
        "",
    ),
    (
        "C-202",
        "клиника",
        "Профессиональная гигиена",
        "услуга",
        4900,
        1,
        "гигиена|гигиену|гигиены|чистка зубов|чистку|чистки",
        "",
    ),
    (
        "C-203",
        "клиника",
        "Прицельный снимок зуба",
        "услуга",
        650,
        1,
        "снимок|снимка|снимку|снимки",
        "",
    ),
    (
        "C-204",
        "клиника",
        "Панорамный снимок",
        "услуга",
        1600,
        1,
        "панорамный снимок|панорамного снимка|ортопантомограмма",
        "",
    ),
    (
        "SHIP",
        "доставка",
        "Доставка по демозоне",
        "рейс",
        4500,
        1,
        "курьер|доставка",
        "",
    ),
]


def workbook(rows, target):
    wb = Workbook()
    ws = wb.active
    ws.title = "Прайс"
    ws.append(HEADER)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    for c in ws[1]:
        c.font = Font(color="FFFFFF", bold=True)
        c.fill = PatternFill("solid", fgColor="183C3B")
    for key, width in zip("ABCDEFGH", [12, 14, 34, 11, 13, 12, 65, 13]):
        ws.column_dimensions[key].width = width
    wb.save(target)


def pdf(rows, target):
    pdfmetrics.registerFont(
        TTFont("DemoSans", str(ROOT / "static" / "Manrope_400Regular.ttf"))
    )
    style = ParagraphStyle("cell", fontName="DemoSans", fontSize=9, leading=13)
    data = [[Paragraph(str(v), style) for v in row] for row in [HEADER] + rows]
    table = Table(data, colWidths=[62, 78, 190, 57, 65, 72, 303, 72], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#7e9290")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#cddfdc")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 9),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ]
        )
    )
    SimpleDocTemplate(
        str(target), pagesize=landscape(A3), title="Демонстрационный прайс"
    ).build([table])


if __name__ == "__main__":
    dest = ROOT / "examples"
    workbook(ROWS, dest / "price.xlsx")
    pdf(ROWS, dest / "price.pdf")
    changed = [(*r[:4], 6200, *r[5:]) if r[0] == "W-101" else r for r in ROWS]
    workbook(changed, dest / "price_updated.xlsx")
