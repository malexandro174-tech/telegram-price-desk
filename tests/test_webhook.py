import json
from pathlib import Path
import socket
import secrets
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uvicorn
from store import Store
from telegram_bridge import webhook_app


class WebhookTest(unittest.TestCase):
    def test_local_authenticated_update(self):
        with tempfile.TemporaryDirectory() as d:
            secret = secrets.token_urlsafe(24)
            store = Store(Path(d) / "state.sqlite3")
            api = webhook_app(store, {"12345"}, secret)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
                server = uvicorn.Server(
                    uvicorn.Config(api, log_level="critical", access_log=False)
                )
                worker = threading.Thread(
                    target=server.run, kwargs={"sockets": [sock]}, daemon=True
                )
                worker.start()
                try:
                    for i in range(100):
                        if server.started:
                            break
                        time.sleep(0.02)

                    def call(message, auth=None):
                        heads = {"Content-Type": "application/json"}
                        if auth:
                            heads["X-Telegram-Bot-Api-Secret-Token"] = auth
                        data = {"update_id": 123, "message": message}
                        req = Request(
                            f"http://127.0.0.1:{port}/telegram/webhook",
                            data=json.dumps(data).encode(),
                            headers=heads,
                        )
                        with urlopen(req, timeout=4) as resp:
                            return json.loads(resp.read())

                    message = {
                        "chat": {"id": 12345, "type": "private"},
                        "text": "/clinic",
                    }
                    with self.assertRaises(HTTPError) as failed:
                        call(message)
                    self.assertEqual(failed.exception.code, 403)
                    result = call(message, secret)
                    self.assertEqual(result["method"], "sendMessage")
                    self.assertIn("стоматологии", result["text"])
                    self.assertEqual(call(message, secret), result)
                    message["chat"]["id"] = 12
                    self.assertEqual(call(message, secret), {})
                finally:
                    server.should_exit = True
                    worker.join(4)
