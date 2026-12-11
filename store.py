import csv
from contextlib import contextmanager
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import sqlite3
from catalog import load_catalog, money
from dialogue import act, add, begin, date_slots, qty_label, view

ROOT = Path(__file__).resolve().parent


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS catalog (id INTEGER PRIMARY KEY, rev INTEGER, name TEXT, items TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS dialogs (key TEXT PRIMARY KEY, state TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS tickets (seq INTEGER PRIMARY KEY, ref TEXT UNIQUE, body TEXT NOT NULL, slot TEXT UNIQUE, dispatch TEXT NOT NULL DEFAULT 'local')"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS events (key TEXT PRIMARY KEY, answer TEXT NOT NULL)"
            )
            if not db.execute("SELECT 1 FROM catalog").fetchone():
                file = ROOT / "examples" / "price.xlsx"
                catalog = load_catalog(file.read_bytes(), file.name)
                db.execute(
                    "INSERT INTO catalog VALUES(1,1,?,?)", (file.name, dump(catalog))
                )

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=12)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def catalog(self):
        with self.db() as db:
            row = db.execute("SELECT * FROM catalog").fetchone()
            return dict(
                revision=row["rev"],
                filename=row["name"],
                items=list(json.loads(row["items"]).values()),
            )

    def import_catalog(self, data, filename):
        cat = load_catalog(data, filename)
        filename = Path(filename.replace("\\", "/")).name[:120]
        with self.db() as db:
            db.execute(
                "UPDATE catalog SET rev=rev+1,name=?,items=?", (filename, dump(cat))
            )
            rev = db.execute("SELECT rev FROM catalog").fetchone()[0]
        return dict(revision=rev, filename=filename, count=len(cat))

    def chat(self, key, scope, text="", action="", via="text", event="", reset=False):
        if scope not in ("wholesale", "clinic"):
            raise ValueError("Неизвестный сценарий.")
        if len(text) > 2000 or len(action) > 180:
            raise ValueError("Сообщение слишком длинное.")
        with self.db() as db:
            if event:
                saved = db.execute(
                    "SELECT answer FROM events WHERE key=?", (event,)
                ).fetchone()
                if saved:
                    return json.loads(saved[0])
            row = db.execute("SELECT * FROM catalog").fetchone()
            revision = row["rev"]
            cat = json.loads(row["items"])
            row_state = db.execute(
                "SELECT state FROM dialogs WHERE key=?", (key,)
            ).fetchone()
            state = (
                json.loads(row_state[0])
                if row_state and not reset
                else begin(scope, revision)
            )
            if state["scope"] != scope:
                state = begin(scope, revision)
            slots = date_slots(
                {
                    r[0]
                    for r in db.execute(
                        "SELECT slot FROM tickets WHERE slot IS NOT NULL"
                    )
                }
            )
            stale = revision != state["revision"] and not state["order"]
            if stale:
                state.update(revision=revision, slot="", address="", shipping=None)
                for item in state["lines"]:
                    item["alternate"] = False
                if scope == "wholesale":
                    state["stage"] = "quote" if state["lines"] else "start"
                else:
                    state["stage"] = (
                        "service"
                        if state["service"] in cat and cat[state["service"]]["stock"]
                        else "start"
                    )
                    if state["stage"] == "start":
                        state["service"] = ""
                add(
                    state,
                    "bot",
                    "Прайс обновлён. Я пересчитал текущие позиции. Проверьте сумму и согласуйте заказ заново.",
                )
            if (text or action) and not (
                stale
                and (action or text.casefold() in ("подтверждаю", "да", "подтвердить"))
            ):
                act(state, cat, slots, text, action, via)
            if state["stage"] == "committing":
                q = view(state, cat, slots)["quote"]
                if not q["complete"]:
                    raise ValueError("Есть несогласованные позиции.")
                if scope == "clinic" and state["slot"] not in slots:
                    state.update(stage="slots", slot="")
                    add(
                        state,
                        "bot",
                        "Это время уже занято. Выберите другое свободное время.",
                    )
                else:
                    prefix = "ОПТ" if scope == "wholesale" else "СТМ"
                    seq = db.execute(
                        "SELECT COALESCE(MAX(seq),0)+1 FROM tickets"
                    ).fetchone()[0]
                    ref = f"{prefix}-{seq:04}"
                    channel = "Telegram" if key.startswith("tg:") else "Веб-витрина"
                    ticket = dict(
                        ref=ref,
                        scope=scope,
                        channel=channel,
                        created=now(),
                        revision=revision,
                        filename=row["name"],
                        quote=q,
                        address=state["address"],
                        shipping=state["shipping"],
                        slot=state["slot"],
                        dispatch="local",
                    )
                    db.execute(
                        "INSERT INTO tickets(seq,ref,body,slot) VALUES(?,?,?,?)",
                        (seq, ref, dump(ticket), state["slot"] or None),
                    )
                    state.update(order=ticket, stage="done")
                    add(
                        state,
                        "bot",
                        f"{ref} · Сохранено в демонстрационном журнале менеджера. Итого {money(q['total'])}.",
                    )
            output = view(state, cat, slots)
            output["catalog_name"] = (
                state["order"]["filename"] if state["order"] else row["name"]
            )
            db.execute("INSERT OR REPLACE INTO dialogs VALUES(?,?)", (key, dump(state)))
            if event:
                db.execute("INSERT INTO events VALUES(?,?)", (event, dump(output)))
            return output

    def tickets(self):
        with self.db() as db:
            return [
                {**json.loads(r["body"]), "dispatch": r["dispatch"]}
                for r in db.execute(
                    "SELECT body,dispatch FROM tickets ORDER BY seq DESC"
                )
            ]

    def export(self, ref=None):
        out = StringIO(newline="")
        w = csv.writer(out, delimiter=";")
        w.writerow(
            [
                "Заявка",
                "Создана UTC",
                "Сценарий",
                "Канал",
                "Прайс",
                "Версия",
                "Код",
                "Наименование",
                "Количество",
                "Ед",
                "Цена, руб",
                "Сумма, руб",
                "Итого заявки, руб",
                "Адрес / способ",
                "Время МСК",
                "Передача",
            ]
        )

        def safe(v):
            v = str(v)
            return (
                "'" + v
                if v.lstrip().startswith(("=", "+", "-", "@", "\t", "\r"))
                else v
            )

        def rub(value):
            return f"{value // 100},{value % 100:02d}"

        for t in self.tickets():
            if ref and t["ref"] != ref:
                continue
            items = list(t["quote"]["items"])
            if t["shipping"] == "delivery":
                items.append(
                    dict(
                        code="SHIP",
                        name="Доставка",
                        qty="1",
                        unit="рейс",
                        price=t["quote"]["shipping"],
                        total=t["quote"]["shipping"],
                    )
                )
            for i in items:
                w.writerow(
                    map(
                        safe,
                        [
                            t["ref"],
                            t["created"],
                            "Опт" if t["scope"] == "wholesale" else "Стоматология",
                            t["channel"],
                            t["filename"],
                            t["revision"],
                            i["code"],
                            i["name"],
                            qty_label(i["qty"]),
                            i["unit"],
                            rub(i["price"]),
                            rub(i["total"]),
                            rub(t["quote"]["total"]),
                            t["address"]
                            or ("Самовывоз" if t["shipping"] == "pickup" else ""),
                            t["slot"],
                            t["dispatch"],
                        ],
                    )
                )
        return ("\ufeff" + out.getvalue()).encode("utf-8")

    def scope(self, key):
        with self.db() as db:
            row = db.execute("SELECT state FROM dialogs WHERE key=?", (key,)).fetchone()
            return json.loads(row[0])["scope"] if row else None

    def event_reply(self, event):
        with self.db() as db:
            row = db.execute(
                "SELECT answer FROM events WHERE key=?", ("reply:" + event,)
            ).fetchone()
            return json.loads(row[0]) if row else None

    def save_event_reply(self, event, reply):
        with self.db() as db:
            db.execute(
                "INSERT OR IGNORE INTO events VALUES(?,?)",
                ("reply:" + event, dump(reply)),
            )
