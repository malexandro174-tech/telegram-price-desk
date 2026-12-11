"""Чтение двух поддерживаемых форматов каталога. Деньги хранятся в копейках."""

from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import re

HEADER = ("Код", "Раздел", "Позиция", "Ед", "Цена", "Наличие", "Синонимы", "Аналог")
SCOPES = {"опт": "wholesale", "клиника": "clinic", "доставка": "delivery"}
MAX_FILE = 4 * 1024 * 1024


def clean(value):
    return " ".join(str(value if value is not None else "").split())


def norm(value):
    return re.sub(r"[^а-яa-z0-9]+", " ", clean(value).lower().replace("ё", "е")).strip()


def money(cents):
    rub, rest = divmod(int(cents), 100)
    return f"{rub:,}".replace(",", " ") + (f",{rest:02}" if rest else "") + " ₽"


def load_catalog(data, filename):
    if not data or len(data) > MAX_FILE:
        raise ValueError("Размер файла должен быть от 1 байта до 4 МБ.")
    ext = Path(filename).suffix.lower()
    if ext not in (".xlsx", ".pdf"):
        raise ValueError("Поддерживаются XLSX и PDF с текстовой таблицей.")
    try:
        if ext == ".xlsx":
            from openpyxl import load_workbook

            with ZipFile(BytesIO(data)) as archive:
                if (
                    sum(member.file_size for member in archive.infolist())
                    > 24 * 1024 * 1024
                ):
                    raise ValueError("Слишком большой объём распакованных данных.")
            wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
            try:
                sheet = wb.active
                if sheet.max_row and sheet.max_row > 2001:
                    raise ValueError("Допустимо до 2000 позиций.")
                rows = list(sheet.iter_rows(max_col=len(HEADER), values_only=True))
            finally:
                wb.close()
        else:
            import pdfplumber

            rows = []
            with pdfplumber.open(BytesIO(data)) as doc:
                if len(doc.pages) > 30:
                    raise ValueError("Допустимо до 30 страниц PDF.")
                for page in doc.pages:
                    for table in page.extract_tables():
                        rows.extend(table)
    except ValueError:
        raise
    except Exception:
        raise ValueError(
            "Не удалось прочитать файл. Проверьте формат по образцу."
        ) from None
    if not rows or tuple(map(clean, rows[0])) != HEADER:
        raise ValueError(
            "Заголовки таблицы должны совпадать с образцом. Для PDF нужны текст и видимая сетка."
        )
    result = {}
    for number, row in enumerate(rows[1:], 2):
        cells = tuple(map(clean, row))
        if not any(cells) or cells == HEADER:
            continue
        if len(cells) != len(HEADER):
            raise ValueError(f"Строка {number} содержит неверное число ячеек.")
        code, scope, name, unit, price, stock, aliases, alternative = cells
        if code in result or not re.fullmatch(r"[A-Z0-9-]{1,20}", code):
            raise ValueError(f"Строка {number}. Проверьте уникальный код.")
        try:
            amount = Decimal(price.replace(" ", "").replace(",", ".")) * 100
            if (
                not amount.is_finite()
                or amount < 0
                or amount > 100_000_000
                or amount != amount.to_integral_value()
            ):
                raise ValueError
            quantity = int(stock)
            if not 0 <= quantity <= 1_000_000:
                raise ValueError
        except (ValueError, InvalidOperation, OverflowError):
            raise ValueError(f"Строка {number}. Проверьте цену и остаток.") from None
        if (
            scope not in SCOPES
            or not name
            or not unit
            or len(name) > 120
            or len(aliases) > 500
        ):
            raise ValueError(
                f"Строка {number}. Проверьте раздел, название, синонимы и единицу."
            )
        result[code] = dict(
            code=code,
            scope=SCOPES[scope],
            name=name,
            unit=unit,
            price=int(amount),
            stock=quantity,
            aliases=[s.strip() for s in aliases.split("|") if s.strip()],
            alternative=alternative,
        )
    if not 1 <= len(result) <= 2000:
        raise ValueError("Каталог должен содержать от 1 до 2000 позиций.")
    for item in result.values():
        alt = item["alternative"]
        if alt and (
            alt == item["code"]
            or alt not in result
            or result[alt]["scope"] != item["scope"]
        ):
            raise ValueError(f"Некорректный аналог для {item['code']}.")
        if alt and result[alt]["unit"].casefold() != item["unit"].casefold():
            raise ValueError(
                f"Единицы позиции {item['code']} и аналога {alt} должны совпадать."
            )
    if not any(p["scope"] == "wholesale" for p in result.values()) or not any(
        p["scope"] == "clinic" for p in result.values()
    ):
        raise ValueError("В общем прайсе должны быть разделы «опт» и «клиника».")
    if "SHIP" not in result or result["SHIP"]["scope"] != "delivery":
        raise ValueError(
            "Для расчёта доставки добавьте строку SHIP из раздела «доставка»."
        )
    return result
