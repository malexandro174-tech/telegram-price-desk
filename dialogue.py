"""Диалог без генерации цен. Оба транспорта используют один обработчик."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
from catalog import money, norm

SAMPLE_ORDER = (
    "Нужно 30 кубов бетона М300 и 5 тонн арматуры 12 мм. Сколько будет стоить?"
)
SAMPLE_CLINIC = "Сколько стоит профессиональная гигиена? Можно записаться?"
DEMO_ADDRESS = "Демонстрационная зона доставки № 000"
WORDS = {
    "один": 1,
    "одна": 1,
    "одну": 1,
    "одного": 1,
    "два": 2,
    "две": 2,
    "три": 3,
    "четыре": 4,
    "пять": 5,
    "шесть": 6,
    "семь": 7,
    "восемь": 8,
    "девять": 9,
    "десять": 10,
    "одиннадцать": 11,
    "двенадцать": 12,
    "пятнадцать": 15,
    "двадцать": 20,
    "тридцать": 30,
    "сорок": 40,
    "пятьдесят": 50,
    "шестьдесят": 60,
    "семьдесят": 70,
    "восемьдесят": 80,
    "девяносто": 90,
    "сто": 100,
}


def qty_label(value):
    return format(Decimal(str(value)).normalize(), "f").replace(".", ",")


def line_cost(cents, qty):
    return int(
        (Decimal(cents) * Decimal(str(qty))).quantize(
            Decimal(1), rounding=ROUND_HALF_UP
        )
    )


def begin(scope, revision):
    state = dict(
        scope=scope,
        revision=revision,
        stage="start",
        lines=[],
        address="",
        shipping=None,
        service="",
        slot="",
        messages=[],
        unknown=[],
        order=None,
    )
    welcome = (
        "Пришлите список материалов и объёмы. Сверю позиции с прайсом и передам согласованный заказ менеджеру."
        if scope == "wholesale"
        else "Подскажу стоимость по прайсу стоматологии и покажу свободное демонстрационное время. Какой услугой вы интересуетесь?"
    )
    add(state, "bot", welcome)
    return state


def add(state, role, text, via="text"):
    state["messages"].append(dict(role=role, text=text, via=via))
    state["messages"] = state["messages"][-40:]


def candidates(fragment, catalog, scope):
    plain = " " + norm(fragment) + " "
    found = []
    for key, p in catalog.items():
        if p["scope"] != scope:
            continue
        matches = [
            norm(x)
            for x in [p["name"], key] + p["aliases"]
            if norm(x) and " " + norm(x) + " " in plain
        ]
        if matches:
            found.append((key, max(matches, key=len)))
    # Длинное «панорамный снимок» уточняет короткое «снимок».
    return [
        (key, alias)
        for key, alias in found
        if not any(
            alias != other and " " + alias + " " in " " + other + " "
            for _, other in found
        )
    ]


def quantity(fragment, alias):
    value = fragment.lower().replace("ё", "е").replace("³", " ")
    value = re.sub(r"(?<=\d),(?=\d)", ".", value)
    # Убираем из строки идентификаторы и размеры до чтения количества.
    value = re.sub(
        r"(?i)\b(?:[mмaа]\s*\d+[cс]?|[wc]-\d+)\b|\b\d+(?:[.,]\d+)?\s*мм\b", " ", value
    )
    if re.search(r"\b(?:минус|от|до|или)\b", value):
        return None
    nums = re.findall(r"(?<![а-яa-z\d])[-+]?\d+(?:\.\d+)?(?![а-яa-z\d])", value)
    if nums:
        if len(nums) != 1:
            return None
        n = Decimal(nums[0])
    else:
        ns = [WORDS[w] for w in re.findall(r"[а-я]+", value) if w in WORDS]
        if not ns:
            return None
        n = Decimal(sum(ns))
    if not 0 < n <= 1_000_000 or n.as_tuple().exponent < -3:
        return None
    return format(n.normalize(), "f")


HUNDREDS = {
    "сто": 100,
    "двести": 200,
    "триста": 300,
    "четыреста": 400,
    "пятьсот": 500,
    "шестьсот": 600,
    "семьсот": 700,
    "восемьсот": 800,
    "девятьсот": 900,
}
NUMBER_WORDS = {
    **WORDS,
    **HUNDREDS,
    "тринадцать": 13,
    "четырнадцать": 14,
    "шестнадцать": 16,
    "семнадцать": 17,
    "восемнадцать": 18,
    "девятнадцать": 19,
}
MEASURE = r"(?:куб\w*|м³|тонн\w*|т\b|меш(?:ок|к\w*)?)"


def material_words(text):
    value = text.lower().replace("ё", "е")
    # Марка материала поглощает своё число раньше, чем читаются объёмы.
    grades = "|".join(HUNDREDS)
    grade_re = rf"\b(?:марки?|марка|эм|м)\s*(?P<base>{grades}|\d{{2,4}})\b"

    def grade(match):
        token = match["base"]
        return "м" + str(HUNDREDS.get(token, token))

    value = re.sub(grade_re, grade, value)
    words = "|".join(sorted(NUMBER_WORDS, key=len, reverse=True))
    value = re.sub(
        rf"\b(?:{words})(?:\s+(?:{words}))*\b",
        lambda m: str(sum(NUMBER_WORDS[w] for w in m[0].split())),
        value,
    )
    return re.sub(r"\b(\d+)\s*миллиметр\w*\b", r"\1 мм", value)


def separate_requests(text, catalog):
    sections = re.split(r"(?:\s+(?:и|плюс)\s+|;|\n|,(?!\d))", text, flags=re.I)
    result = []
    for section in sections:
        amounts = list(
            re.finditer(rf"(?<![а-яa-z0-9])\d+(?:[.,]\d+)?\s*{MEASURE}", section)
        )
        start = 0
        for m in amounts[1:]:
            if candidates(
                section[start : m.start()], catalog, "wholesale"
            ) and candidates(section[m.end() :], catalog, "wholesale"):
                result.append(section[start : m.start()])
                start = m.start()
        result.append(section[start:])
    return result


def parse_order(text, catalog):
    # Вопрос о цене после уже перечисленных позиций не образует строку заказа.
    text = material_words(text)
    text = re.sub(
        r"(?i)[.?!]\s*(?:сколько|какая цена|посчитай|можно оформить|какова стоимость).*$",
        "",
        text.strip(),
    )
    parts = separate_requests(text, catalog)
    lines = {}
    unknown = []
    for part in filter(str.strip, parts):
        if re.fullmatch(
            r"(?i)\s*(?:здравствуйте|привет|добрый день|пожалуйста|спасибо)[.!? ]*",
            part,
        ):
            continue
        hits = candidates(part, catalog, "wholesale")
        if len(hits) != 1:
            unknown.append(part.strip()[:120])
            continue
        key, alias = hits[0]
        n = quantity(part, alias)
        if not n:
            unknown.append(part.strip()[:120])
            continue
        unit = catalog[key]["unit"]
        units = {
            "т": r"тонн\w*|т",
            "кг": r"килограмм\w*|кг",
            "м³": r"куб\w*|м³|м3",
            "меш.": r"мешок|мешк\w*",
            "л": r"литр\w*|л",
            "шт.": r"шт(?:ук\w*)?",
        }
        mentioned = {
            key
            for key, pattern in units.items()
            if re.search(rf"(?<![а-яa-z0-9])(?:{pattern})(?![а-яa-z0-9])", part, re.I)
        }
        wrong_unit = (
            any(typed != unit for typed in mentioned)
            or unit in ("меш.", "шт.")
            and Decimal(n) != Decimal(n).to_integral_value()
        )
        if wrong_unit:
            unknown.append(part.strip()[:120])
            continue
        lines[key] = lines.get(key, Decimal(0)) + Decimal(n)
    return [
        dict(request=k, qty=format(v, "f"), alternate=False) for k, v in lines.items()
    ], unknown


def quote(state, catalog):
    items = []
    for line in state["lines"]:
        original = catalog.get(line["request"])
        qty = line["qty"]
        if not original:
            items.append(
                dict(
                    code=line["request"],
                    name=line["request"],
                    qty=qty,
                    unit="",
                    price=0,
                    total=0,
                    status="missing",
                    alt=None,
                )
            )
            continue
        alt = catalog.get(original["alternative"])
        enough = Decimal(qty) <= original["stock"]
        alt_ok = alt and Decimal(qty) <= alt["stock"]
        chosen = original
        status = "ready" if enough else "missing"
        if not enough and alt_ok:
            status = "substituted" if line["alternate"] else "proposal"
            if line["alternate"]:
                chosen = alt
        items.append(
            dict(
                code=chosen["code"],
                name=chosen["name"],
                qty=qty,
                unit=chosen["unit"],
                price=chosen["price"],
                total=line_cost(chosen["price"], qty)
                if status in ("ready", "substituted")
                else 0,
                status=status,
                stock=original["stock"],
                original=original["name"],
                alt=(
                    dict(name=alt["name"], price=alt["price"], code=alt["code"])
                    if alt_ok
                    else None
                ),
            )
        )
    return items


def date_slots(booked):
    now = datetime.now(timezone(timedelta(hours=3)))
    slots = []
    for offset in range(1, 8):
        for t in ("10:00", "12:30", "16:00"):
            key = f"{(now + timedelta(days=offset)):%Y-%m-%d} {t}"
            if key not in booked:
                slots.append(key)
            if len(slots) == 3:
                return slots
    return slots


def short_slot(slot):
    return datetime.strptime(slot, "%Y-%m-%d %H:%M").strftime("%d.%m в %H:%M")


def view(state, catalog, slots):
    if state["order"]:
        return {
            **state,
            "quote": state["order"]["quote"],
            "actions": [dict(id="new", label="Новый диалог")],
        }
    items = quote(state, catalog)
    fee = (
        catalog["SHIP"]["price"]
        if state["shipping"] == "delivery" and state["address"]
        else 0
    )
    cost = sum(x["total"] for x in items)
    service = catalog.get(state["service"])
    scope = state["scope"]
    stage = state["stage"]
    if scope == "clinic" and service:
        cost = service["price"]
        items = [
            dict(
                code=service["code"],
                name=service["name"],
                qty="1",
                unit=service["unit"],
                price=cost,
                total=cost,
                status="ready",
            )
        ]
    q = dict(
        items=items,
        subtotal=cost,
        shipping=fee,
        total=cost + fee,
        complete=bool(items)
        and not state["unknown"]
        and all(i["status"] in ("ready", "substituted") for i in items),
    )
    act = []

    def action(i, t):
        act.append(dict(id=i, label=t))

    if scope == "wholesale":
        if stage == "start":
            action("sample", "Пример запроса")
        elif any(i["status"] == "proposal" for i in items):
            for i in items:
                if i["status"] == "proposal":
                    action(
                        "alt/" + i["code"],
                        "Согласовать замену"
                        if sum(x["status"] == "proposal" for x in items) == 1
                        else "Согласовать замену · " + i["alt"]["name"],
                    )
        if stage in ("quote", "shipping") and q["complete"]:
            action("delivery", "Нужна доставка")
            action("pickup", "Самовывоз")
        elif stage == "address":
            action("demoaddr", "Подставить демоадрес")
        elif stage == "review" and q["complete"]:
            action("confirm", "Подтвердить заявку")
            action("delivery", "Изменить доставку")
    else:
        if stage == "start":
            action("sample", "Пример вопроса")
            action("services", "Прайс клиники")
        elif stage == "service":
            action("slots", "Выбрать время")
            action("services", "Прайс клиники")
        elif stage == "slots":
            for slot in slots:
                action("slot/" + slot, short_slot(slot))
        elif stage == "review":
            action("confirm", "Подтвердить запись")
            action("slots", "Другое время")
    return {**state, "quote": q, "actions": act}


def describe_quote(state, catalog):
    lines = []
    for p in quote(state, catalog):
        if p["status"] == "proposal":
            lines.append(
                f"{p['name']}: нужно {qty_label(p['qty'])} {p['unit']}, в наличии {p['stock']}. Могу предложить {p['alt']['name']} по {money(p['alt']['price'])}/{p['unit']}. Подтвердите замену, если партия подходит."
            )
        elif p["status"] == "missing":
            lines.append(
                f"{p['name']}: такого объёма нет в прайсе. Уточните весь список и объёмы."
            )
        else:
            lines.append(
                f"{p['name']} · {qty_label(p['qty'])} {p['unit']} × {money(p['price'])} = {money(p['total'])}."
            )
    if state["unknown"]:
        lines.append(
            "Не удалось однозначно определить позицию и количество: "
            + ", ".join(state["unknown"])
            + ". Пришлите уточнённый список целиком."
        )
    elif lines and all(
        i["status"] in ("ready", "substituted") for i in quote(state, catalog)
    ):
        lines.append(
            "Материалы на "
            + money(sum(p["total"] for p in quote(state, catalog)))
            + ". Выберите доставку или самовывоз."
        )
    return (
        "\n".join(lines)
        or "Напишите наименования и количество. Например: 30 кубов бетона М300 и 5 тонн арматуры 12 мм."
    )


def act(state, catalog, slots, text="", action="", via="text"):
    current = view(state, catalog, slots)
    valid = {a["id"]: a["label"] for a in current["actions"]}
    if action and action not in valid:
        add(
            state,
            "bot",
            "Этот шаг уже изменился. Выберите действие под последним сообщением.",
        )
        return
    if not action and not text.strip():
        raise ValueError("Введите сообщение.")
    if not action:
        action = next(
            (key for key, label in valid.items() if norm(label) == norm(text)), ""
        )
    if action == "new" or norm(text) in (
        "начать заново",
        "новый заказ",
        "новый диалог",
        "start",
    ):
        fresh = begin(state["scope"], state["revision"])
        state.clear()
        state.update(fresh)
        return
    if action == "sample":
        text = SAMPLE_ORDER if state["scope"] == "wholesale" else SAMPLE_CLINIC
        action = ""
    add(state, "user", text if not action else valid[action], via)
    if state["order"]:
        add(
            state,
            "bot",
            "Заявка уже сохранена. Начните новый диалог для следующего обращения.",
        )
        return
    plain = norm(text)
    stage = state["stage"]
    scope = state["scope"]
    if not action:
        equal = [i for i, label in valid.items() if norm(label) == plain]
        if equal:
            action = equal[0]
        elif re.fullmatch(
            r"(?:да|согласен|согласна|согласовать|согласен на замену|подходит|подтверждаю замену)",
            plain,
        ):
            alts = [i for i in valid if i.startswith("alt/")]
            if len(alts) == 1:
                action = alts[0]
        elif "pickup" in valid and "самовывоз" in plain:
            action = "pickup"
        elif "delivery" in valid and plain in (
            "доставка",
            "с доставкой",
            "нужна доставка",
            "да доставка",
        ):
            action = "delivery"
        elif "slots" in valid and plain in (
            "запишите",
            "хочу записаться",
            "записаться",
            "да",
        ):
            action = "slots"
        elif "confirm" in valid and plain in (
            "подтвердить",
            "подтверждаю",
            "да подтверждаю",
        ):
            action = "confirm"
    if action == "confirm":
        state["stage"] = "committing"
        return
    if scope == "wholesale":
        if action.startswith("alt/"):
            for ln in state["lines"]:
                if ln["request"] == action[4:]:
                    ln["alternate"] = True
            state["stage"] = "quote"
            reply = "Замена согласована.\n" + describe_quote(state, catalog)
        elif action == "delivery":
            state.update(stage="address", shipping="delivery", address="")
            reply = f"Доставка в пределах демозоны — {money(catalog['SHIP']['price'])} за заявку. Напишите адрес."
        elif action == "pickup":
            state.update(stage="review", shipping="pickup", address="")
            reply = (
                "Выбран самовывоз. Итого "
                + money(current["quote"]["subtotal"])
                + ". Подтвердите заявку для передачи в журнал менеджера."
            )
        elif (
            action == "demoaddr"
            or stage == "address"
            and not candidates(text, catalog, "wholesale")
        ):
            address = DEMO_ADDRESS if action == "demoaddr" else text.strip()
            if len(address) < 6 or len(address) > 200 or not re.search(r"\d", address):
                reply = "Укажите улицу и номер дома. Для примера можно подставить демоадрес."
            else:
                state.update(address=address, stage="review")
                total = view(state, catalog, slots)["quote"]["total"]
                reply = f"Адрес: {address}. С доставкой {money(total)}. Подтвердите заявку для передачи в журнал менеджера."
        else:
            lines, unknown = parse_order(text, catalog)
            state.update(
                lines=lines, unknown=unknown, stage="quote", shipping=None, address=""
            )
            reply = describe_quote(state, catalog)
            hits = candidates(material_words(text), catalog, "wholesale")
            if (
                not lines
                and len(hits) == 1
                and re.search(r"цен[ау]|сколько стоит|по чем|почем", plain)
            ):
                product = catalog[hits[0][0]]
                reply = f"{product['name']} — {money(product['price'])}/{product['unit']} по текущему прайсу. Для расчёта укажите количество и название материала."
    else:
        medicine = re.search(
            r"болит|болят|боль|кровоточ|симптом|диагноз|что (?:принять|выпить|делать)|лечиться|лекарств|антибиотик",
            plain,
        )
        if action == "services" or plain in ("прайс", "услуги", "список услуг", "цены"):
            reply = (
                "Услуги из текущего прайса:\n"
                + "\n".join(
                    f"· {p['name']} — {money(p['price'])}"
                    for p in catalog.values()
                    if p["scope"] == "clinic"
                )
                + "\nНапишите название услуги."
            )
            state.update(service="", slot="", stage="start")
        elif action == "slots" or action.startswith("slot/"):
            if action == "slots":
                state.update(stage="slots", slot="")
                reply = "Выберите свободное демонстрационное время (МСК)."
            else:
                state.update(stage="review", slot=action[5:])
                reply = f"{catalog[state['service']]['name']} · {short_slot(state['slot'])} (МСК) · {money(catalog[state['service']]['price'])}. Подтвердите демонстрационную запись."
        elif medicine:
            state.update(stage="start", service="", slot="")
            reply = "Я могу подсказать цену услуги и помочь с демонстрационной записью. Медицинский вопрос следует обсудить со стоматологом."
        else:
            hits = candidates(text, catalog, "clinic")
            if len(hits) == 1:
                service = catalog[hits[0][0]]
                state.update(stage="service", service=service["code"], slot="")
                reply = (
                    f"{service['name']} стоит {money(service['price'])} по текущему прайсу. Можно выбрать время для демонстрационной записи."
                    if service["stock"]
                    else "Эта услуга временно недоступна."
                )
                if not service["stock"]:
                    state.update(stage="start", service="")
            else:
                state.update(stage="start", service="", slot="")
                reply = "Уточните название одной услуги из прайса. Для услуг вне каталога я не могу назвать цену."
    add(state, "bot", reply)
