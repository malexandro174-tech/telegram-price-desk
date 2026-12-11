"""Явная однократная передача сохранённой заявки в канал менеджера через брокер."""

import argparse
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from catalog import money
from dialogue import qty_label
from store import ROOT, Store

CAPABILITY = os.getenv("PRICEBOT_DELIVERY_CAPABILITY", "DEMO_TICKET_DELIVERY")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def post(base, path, payload):
    request = Request(
        base.rstrip("/") + path,
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with build_opener(NoRedirect()).open(request, timeout=12) as res:
            return res.status, json.loads(res.read(100_000))
    except HTTPError as e:
        return e.code, {}


def body(ticket):
    lines = [
        f"Демонстрационная заявка {ticket['ref']}",
        f"Прайс {ticket['filename']} · версия {ticket['revision']}",
    ]
    for i in ticket["quote"]["items"]:
        lines.append(
            f"{i['name']} · {qty_label(i['qty'])} {i['unit']} × {money(i['price'])} = {money(i['total'])}"
        )
    if ticket["shipping"] == "delivery":
        lines.append(
            f"Доставка: {ticket['address']} · {money(ticket['quote']['shipping'])}"
        )
    if ticket["shipping"] == "pickup":
        lines.append("Самовывоз")
    if ticket["slot"]:
        lines.append(f"Демонстрационная запись: {ticket['slot']} МСК")
    lines.append("Итого " + money(ticket["quote"]["total"]))
    return "\n".join(lines)


def dispatch(store, ref, base, requester, transport=post):
    host = urlsplit(base)
    local = host.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        host.username
        or host.password
        or host.query
        or host.fragment
        or not host.hostname
        or not ((host.scheme == "http" and local) or host.scheme == "https")
    ):
        raise ValueError(
            "Укажите HTTPS-адрес брокера или локальный HTTP-адрес для теста."
        )
    if not requester:
        raise ValueError(
            "Требуется идентификатор зарегистрированного у брокера клиента."
        )
    with store.db() as db:
        entry = db.execute(
            "SELECT body,dispatch FROM tickets WHERE ref=?", (ref,)
        ).fetchone()
        if not entry:
            raise ValueError("Заявка не найдена.")
        if entry["dispatch"] != "local":
            return dict(status=entry["dispatch"], new=False)
        ticket = json.loads(entry["body"])
    payload = {"requester_id": requester, "capability": CAPABILITY}
    try:
        status, r = transport(
            base,
            "/access/request",
            {**payload, "service_id": os.getenv("PRICEBOT_DELIVERY_SERVICE", "demo-notification-service")},
        )
    except Exception:
        raise ValueError(
            "Не получен ответ на запрос права. Отправка не начиналась."
        ) from None
    if status != 200 or r.get("result") != "GRANTED":
        raise ValueError(
            "Брокер не предоставил право на передачу заявки. Отправка не начиналась."
        )
    content = body(ticket)
    if len(content) > 4000:
        raise ValueError(
            "Текст заявки превышает допустимую длину для передачи в Telegram. Доступна выгрузка CSV."
        )
    with store.db() as db:
        changed = db.execute(
            "UPDATE tickets SET dispatch='sending' WHERE ref=? AND dispatch='local'",
            (ref,),
        ).rowcount
        if not changed:
            return dict(
                status=db.execute(
                    "SELECT dispatch FROM tickets WHERE ref=?", (ref,)
                ).fetchone()[0],
                new=False,
            )
    # После запроса любой неполный ответ требует сверки. Повтор мог бы создать дубликат.
    result_state = "uncertain"
    message_id = None
    try:
        status, r = transport(base, "/telegram/send", {**payload, "text": content})
        if (
            status == 200
            and r.get("status") == "PASS"
            and r.get("target_registered") is True
            and type(r.get("message_id")) is int
        ):
            result_state = "sent"
            message_id = r["message_id"]
        elif status == 403:
            result_state = "rejected"
    except Exception:
        pass
    with store.db() as db:
        ticket["broker_message_id"] = message_id
        db.execute(
            "UPDATE tickets SET dispatch=?, body=? WHERE ref=?",
            (result_state, json.dumps(ticket, ensure_ascii=False), ref),
        )
    return dict(status=result_state, message_id=message_id, new=True)


def main():
    p = argparse.ArgumentParser(
        description="Отправить одну заявку в зарегистрированный тестовый канал брокера."
    )
    p.add_argument("reference")
    p.add_argument(
        "--send", action="store_true", help="Фактически вызвать /telegram/send"
    )
    p.add_argument(
        "--data-dir", default=os.getenv("PRICEBOT_DATA", str(ROOT / "runtime"))
    )
    a = p.parse_args()
    store = Store(Path(a.data_dir) / "bot.sqlite3")
    try:
        if a.send:
            print(
                json.dumps(
                    dispatch(
                        store,
                        a.reference,
                        os.getenv("PRICEBOT_BROKER_URL", ""),
                        os.getenv("PRICEBOT_REQUESTER_ID", ""),
                    ),
                    ensure_ascii=False,
                )
            )
        else:
            ticket = next((t for t in store.tickets() if t["ref"] == a.reference), None)
            if not ticket:
                raise ValueError("Заявка не найдена.")
            print(body(ticket))
    except ValueError as e:
        p.exit(1, str(e) + "\n")


if __name__ == "__main__":
    main()
