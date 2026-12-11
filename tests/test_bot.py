import csv
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
import threading
import unittest
from openpyxl import load_workbook
from broker_dispatch import dispatch
from broker_inbox import prepare
from catalog import load_catalog
from dialogue import SAMPLE_ORDER, parse_order
from store import ROOT, Store
from telegram_bridge import handle
import voice


class BotTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "bot.sqlite3"
        self.s = Store(self.path)
        self.catalog = {i["code"]: i for i in self.s.catalog()["items"]}
        self.allowed = {"12345"}

    def talk(self, text="", action="", key="web:test", scope="wholesale", **kw):
        return self.s.chat(key, scope, text, action, **kw)

    def confirmed(self):
        for name in ("sample", "alt/W-102", "delivery", "demoaddr", "confirm"):
            result = self.talk(action=name)
        return result

    def test_independent_formats(self):
        for file in ("price.pdf", "price.xlsx"):
            with self.subTest(file=file):
                self.assertEqual(
                    load_catalog((ROOT / "examples" / file).read_bytes(), file),
                    self.catalog,
                )

    def test_invalid_upload_keeps_last_version(self):
        with self.assertRaises(ValueError):
            self.s.import_catalog(b"fake", "broken.pdf")
        self.assertEqual(self.s.catalog()["revision"], 1)

    def test_catalog_reference_validation(self):
        wb = load_workbook(ROOT / "examples" / "price.xlsx")
        wb.active["H3"] = "W-000"
        buf = BytesIO()
        wb.save(buf)
        with self.assertRaisesRegex(ValueError, "аналог"):
            self.s.import_catalog(buf.getvalue(), "bad.xlsx")

    def test_mismatched_unit_alternative_rejected(self):
        wb = load_workbook(ROOT / "examples" / "price.xlsx")
        wb.active["D4"] = "меш."
        buf = BytesIO()
        wb.save(buf)
        with self.assertRaisesRegex(ValueError, "W-102"):
            self.s.import_catalog(buf.getvalue(), "units.xlsx")
        self.assertEqual(self.s.catalog()["revision"], 1)

    def test_parse_free_forms(self):
        pairs = [
            ("М300 12,5 кубов, крышки на 2 шт.", ["12.5"], 1),
            ("Нужно три тонны песка и две тонны щебня", ["3", "2"], 0),
            (SAMPLE_ORDER, ["30", "5"], 0),
            (
                "двадцать кубов бетона марки триста две тонны арматуры двенадцать миллиметров",
                ["20", "2"],
                0,
            ),
            ("пять тонн цемента и 1 мешок цемента М500", ["1"], 1),
        ]
        for text, quantities, errors in pairs:
            with self.subTest(text=text):
                lines, unmatched = parse_order(text, self.catalog)
                self.assertEqual([x["qty"] for x in lines], quantities)
                self.assertEqual(len(unmatched), errors)

    def test_unknown_and_mismatched_unit_block_confirmation(self):
        x = self.talk("2 тонны бетона М300 и пять тракторов")
        self.assertFalse(x["quote"]["complete"])
        self.assertEqual(len(x["unknown"]), 2)
        self.assertFalse(self.talk(action="confirm")["order"])

    def test_substitute_requires_individual_consent(self):
        x = self.talk(SAMPLE_ORDER)
        self.assertEqual(x["quote"]["subtotal"], 17_700_000)
        self.assertFalse(x["quote"]["complete"])
        self.assertIsNone(self.talk(action="confirm")["order"])
        self.assertEqual(self.talk(action="alt/W-102")["quote"]["total"], 47_450_000)

    def test_delivery_order_persists_and_preserves_input(self):
        x = self.confirmed()
        self.assertEqual(x["order"]["quote"]["total"], 47_900_000)
        self.assertIn("зона доставки", x["address"])
        self.assertEqual(x["order"]["quote"]["items"][1]["status"], "substituted")
        self.assertEqual(Store(self.path).tickets()[0]["ref"], x["order"]["ref"])
        self.assertEqual(self.talk("Подтверждаю")["order"]["ref"], x["order"]["ref"])
        self.assertEqual(len(self.s.tickets()), 1)

    def test_old_confirm_after_import_requires_new_review(self):
        self.talk("30 кубов бетона М300")
        self.talk(action="pickup")
        file = ROOT / "examples" / "price_updated.xlsx"
        self.s.import_catalog(file.read_bytes(), file.name)
        x = self.talk(action="confirm")
        self.assertIsNone(x["order"])
        self.assertEqual(x["quote"]["total"], 18_600_000)
        self.assertEqual(x["stage"], "quote")
        self.talk(action="pickup")
        self.assertEqual(self.talk(action="confirm")["order"]["revision"], 2)

    def test_committed_price_is_historical(self):
        x = self.confirmed()
        file = ROOT / "examples" / "price_updated.xlsx"
        self.s.import_catalog(file.read_bytes(), file.name)
        self.assertEqual(self.talk()["quote"], x["quote"])
        self.assertEqual(self.talk()["catalog_name"], "price.xlsx")
        self.assertEqual(self.s.tickets()[0]["quote"]["total"], 47_900_000)

    def test_clinic_guards_and_unknown_service(self):
        x = self.talk("У меня болит зуб, что делать?", scope="clinic")
        self.assertFalse(x["quote"]["items"])
        self.assertIn("стоматологом", x["messages"][-1]["text"])
        x = self.talk("Сколько стоит консультация ортодонта?", scope="clinic")
        self.assertFalse(x["quote"]["items"])
        self.assertNotIn("₽", x["messages"][-1]["text"])

    def test_clinic_double_booking_atomic(self):
        keys = ["web:p1", "web:p2"]
        slot = None
        for key in keys:
            self.talk(action="sample", key=key, scope="clinic")
            x = self.talk(action="slots", key=key, scope="clinic")
            slot = slot or x["actions"][0]["id"]
            self.talk(action=slot, key=key, scope="clinic")
        with ThreadPoolExecutor(2) as pool:
            res = list(
                pool.map(
                    lambda key: self.talk(action="confirm", key=key, scope="clinic"),
                    keys,
                )
            )
        self.assertEqual(sorted(x["stage"] for x in res), ["done", "slots"])
        self.assertEqual(len(self.s.tickets()), 1)

    def test_event_replay_is_idempotent(self):
        self.talk("30 кубов бетона М300")
        self.talk(action="pickup")
        x = self.talk(action="confirm", event="evt-1")
        y = self.talk(action="confirm", event="evt-1")
        self.assertEqual(x, y)
        self.assertEqual(len(self.s.tickets()), 1)

    def test_csv_columns_and_injection_escape(self):
        self.talk("30 кубов бетона М300")
        self.talk(action="delivery")
        self.talk("=Демо-город, 12")
        self.talk(action="confirm")
        rows = list(
            csv.DictReader(StringIO(self.s.export().decode("utf-8-sig")), delimiter=";")
        )
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["Адрес / способ"].startswith("'="))
        self.assertEqual(rows[1]["Код"], "SHIP")

    def test_telegram_stdio_voice_transcript_replayed(self):
        for l in (
            (ROOT / "examples" / "telegram_updates.ndjson").read_text().splitlines()
        ):
            packet = json.loads(l)
            first = handle(self.s, packet, self.allowed)
            self.assertEqual(handle(self.s, packet, self.allowed), first)
        self.assertIn("479\xa0000", first["text"])
        self.assertEqual(len(self.s.tickets()), 1)
        self.assertEqual(self.s.tickets()[0]["channel"], "Telegram")

    def test_telegram_blocks_other_chats_and_groups(self):
        for id, kind in [(54321, "private"), (12345, "supergroup")]:
            self.assertIsNone(
                handle(
                    self.s,
                    {
                        "update_id": 5,
                        "message": {"chat": {"id": id, "type": kind}, "text": "/opt"},
                    },
                    self.allowed,
                )
            )

    def test_telegram_reply_keyboard_text(self):
        def tg(uid, text):
            return handle(
                self.s,
                {
                    "update_id": uid,
                    "message": {"chat": {"id": 12345, "type": "private"}, "text": text},
                },
                self.allowed,
            )

        tg(1, "/opt")
        x = tg(2, "Пример запроса")
        self.assertIn("М300", x["text"])
        x = tg(3, x["reply_markup"]["keyboard"][0][0]["text"])
        self.assertIn("474\xa0500", x["text"])

    @unittest.skipUnless(voice.available(), "Для аудио требуется Vosk и ffmpeg")
    def test_actual_russian_asr(self):
        text = voice.transcribe((ROOT / "examples" / "voice_request.ogg").read_bytes())
        lines, unknown = parse_order(text, self.catalog)
        self.assertFalse(unknown)
        self.assertEqual(
            [(i["request"], i["qty"]) for i in lines], [("W-101", "30"), ("W-102", "5")]
        )
        self.assertIn("бетона", text)

    def test_real_broker_inbound_shape_text_only(self):
        packet = {
            "event_id": "batch-a",
            "updates": [
                {
                    "chat_id": 54321,
                    "user_id": 12345,
                    "username": "demo",
                    "text": "/opt",
                },
                {
                    "chat_id": 54321,
                    "user_id": 12345,
                    "username": "demo",
                    "text": SAMPLE_ORDER,
                },
                {"chat_id": 12, "user_id": 12345, "text": "Посторонний чат"},
            ],
        }
        x = prepare(self.s, packet, "54321", self.allowed, "local-demo")
        self.assertEqual(x["delivery"], "prepared")
        self.assertEqual(len(x["outbound"]), 2)
        p = x["outbound"][1]["body"]
        self.assertEqual(p["capability"], "DEMO_MESSAGE_SEND")
        self.assertIn("Согласовать замену", p["text"])
        self.assertNotIn("chat_id", p)
        self.assertEqual(
            prepare(self.s, packet, "54321", self.allowed, "local-demo"), x
        )

    def test_broker_local_http_receipt_and_dedupe(self):
        ref = self.confirmed()["order"]["ref"]
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                p = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, p))
                r = (
                    {
                        "result": "GRANTED",
                        "connection_handle": "broker://demo/notification-service",
                    }
                    if self.path == "/access/request"
                    else {"status": "PASS", "message_id": 9, "target_registered": True}
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(r).encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            r = dispatch(self.s, ref, url, "test-caller")
            self.assertEqual((r["status"], r["message_id"]), ("sent", 9))
            self.assertFalse(dispatch(self.s, ref, url, "test-caller")["new"])
            self.assertEqual(
                [c[0] for c in calls], ["/access/request", "/telegram/send"]
            )
            self.assertEqual(calls[0][1]["capability"], "DEMO_TICKET_DELIVERY")
            self.assertIn(ref, calls[1][1]["text"])
            self.assertNotIn("chat_id", calls[1][1])
        finally:
            server.shutdown()
            server.server_close()

    def test_ambiguous_network_result_blocks_duplicate_send(self):
        ref = self.confirmed()["order"]["ref"]
        calls = []

        def fake(base, path, payload):
            calls.append(path)
            if path == "/access/request":
                return 200, {"result": "GRANTED"}
            raise TimeoutError

        r = dispatch(self.s, ref, "http://127.0.0.1", "demo", fake)
        self.assertEqual(r["status"], "uncertain")
        self.assertFalse(dispatch(self.s, ref, "http://127.0.0.1", "demo", fake)["new"])
        self.assertEqual(calls.count("/telegram/send"), 1)

    def test_broker_denied_never_sends(self):
        ref = self.confirmed()["order"]["ref"]
        calls = []

        def denied(base, path, p):
            calls.append(path)
            return 200, {"result": "DENIED_BY_POLICY"}

        with self.assertRaisesRegex(ValueError, "право"):
            dispatch(self.s, ref, "http://127.0.0.1", "demo", denied)
        self.assertEqual(calls, ["/access/request"])
        self.assertEqual(self.s.tickets()[0]["dispatch"], "local")


if __name__ == "__main__":
    unittest.main()
