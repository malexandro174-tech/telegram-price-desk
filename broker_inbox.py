"""Преобразует уже выданную владельцу порцию /telegram/updates. Только STDIN → STDOUT."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from store import ROOT, Store
from telegram_bridge import handle, chat_allowlist


def prepare(store, packet, target, actors, requester):
    batch_id = packet.get("event_id", "")
    if not isinstance(batch_id, str) or not 1 <= len(batch_id) <= 150:
        raise ValueError("Нужен устойчивый event_id от владельца очереди.")
    entries = packet.get("updates")
    out = []
    if not isinstance(entries, list) or len(entries) > 100:
        raise ValueError("Нужен массив updates до 100 элементов.")
    for i, m in enumerate(entries):
        if (
            not isinstance(m, dict)
            or str(m.get("chat_id")) != target
            or str(m.get("user_id")) not in actors
            or not isinstance(m.get("text"), str)
        ):
            continue
        digest = hashlib.sha256(f"{batch_id}:{i}".encode()).digest()
        uid = int.from_bytes(digest[:12], "big")
        user = m["user_id"]
        # Состояние закреплено за автором. Назначение ответа остаётся фиксированным у брокера.
        synthetic = {
            "update_id": uid,
            "message": {"chat": {"type": "private", "id": user}, "text": m["text"]},
        }
        result = handle(store, synthetic, actors, namespace="broker")
        text = result["text"]
        buttons = result["reply_markup"].get("keyboard", [])
        if buttons:
            text += "\n\nДоступные ответы:\n" + "\n".join(
                "· " + b["text"] for row in buttons for b in row
            )
        out.append(
            {
                "path": "/telegram/send",
                "body": {
                    "requester_id": requester,
                    "capability": os.getenv("PRICEBOT_REPLY_CAPABILITY", "DEMO_MESSAGE_SEND"),
                    "text": text[:4000],
                },
            }
        )
    return {"outbound": out, "delivery": "prepared" if out else "ignored"}


def main():
    p = argparse.ArgumentParser(
        description="Обработать уже принятый текст из фиксированного тестового чата брокера."
    )
    p.add_argument("--sandbox", action="store_true")
    p.add_argument(
        "--data-dir", default=os.getenv("PRICEBOT_DATA", str(ROOT / "runtime"))
    )
    a = p.parse_args()
    target = "54321" if a.sandbox else os.getenv("PRICEBOT_BROKER_TARGET", "")
    actors = {"12345"} if a.sandbox else chat_allowlist()
    requester = "local-demo" if a.sandbox else os.getenv("PRICEBOT_REQUESTER_ID", "")
    if not target or not actors or not requester:
        p.error(
            "Для адаптера нужны PRICEBOT_BROKER_TARGET, PRICEBOT_ALLOWED_CHATS и PRICEBOT_REQUESTER_ID."
        )
    store = Store(Path(a.data_dir) / "bot.sqlite3")
    for line in sys.stdin:
        try:
            if len(line) > 1_000_000:
                raise ValueError
            packet = json.loads(line)
            if not isinstance(packet, dict):
                raise ValueError
            answer = prepare(store, packet, target, actors, requester)
        except (ValueError, TypeError):
            answer = {"error": "Не удалось обработать события."}
        print(json.dumps(answer, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
