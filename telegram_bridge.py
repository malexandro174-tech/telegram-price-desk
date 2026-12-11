"""Telegram Update → движок → метод Bot API. Регистрацию/опрос Telegram не выполняет."""

import argparse
import base64
import binascii
import hmac
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import urlopen
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from catalog import MAX_FILE, money
from dialogue import qty_label
from store import ROOT, Store
import voice


class BridgeError(ValueError):
    pass


def chat_allowlist():
    return {
        n.strip()
        for n in os.getenv("PRICEBOT_ALLOWED_CHATS", "").split(",")
        if re.fullmatch(r"[1-9][0-9]{0,18}", n.strip())
    }


def telegram_audio(file_id):
    token = os.environ.get("PRICEBOT_TELEGRAM_TOKEN", "")
    if not token:
        raise BridgeError(
            "Для голосовых файлов выделенного бота не настроен доступ к Telegram."
        )
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,512}", file_id):
        raise BridgeError("Некорректный идентификатор аудио.")
    try:
        with urlopen(
            f"https://api.telegram.org/bot{token}/getFile?file_id={file_id}", timeout=12
        ) as res:
            info = json.loads(res.read(100_000)).get("result", {})
        path = info.get("file_path", "")
        if (
            not re.fullmatch(r"voice/[\w.-]{1,180}|voice_documents/[\w.-]{1,180}", path)
            or int(info.get("file_size", 0)) > MAX_FILE
        ):
            raise BridgeError("Неподдерживаемый файл Telegram.")
        with urlopen(
            f"https://api.telegram.org/file/bot{token}/{path}", timeout=20
        ) as res:
            return res.read(MAX_FILE + 1)
    except BridgeError:
        raise
    except Exception:
        raise BridgeError("Не удалось получить аудио из Telegram.") from None


def reply(chat, text, actions=()):
    keys = [[dict(text=a["label"])] for a in actions]
    return {
        "method": "sendMessage",
        "chat_id": chat,
        "text": text[:4000],
        "reply_markup": {"keyboard": keys, "resize_keyboard": True}
        if keys
        else {"remove_keyboard": True},
    }


def handle(store, packet, allowed, live=False, namespace="direct"):
    update = packet.get("update", packet)
    if not isinstance(update, dict):
        raise BridgeError("Ожидается объект Telegram Update.")
    m = update.get("message")
    if not isinstance(m, dict):
        return None
    chat = m.get("chat") or {}
    chat_id = chat.get("id")
    uid = update.get("update_id")
    if chat.get("type") != "private" or str(chat_id) not in allowed:
        return None
    if not isinstance(uid, int) or uid < 0:
        raise BridgeError("Требуется целочисленный update_id.")
    key = f"tg:{namespace}:{chat_id}"
    text = m.get("text", "")
    via = "text"
    event = f"{key}:{uid}"
    packed = store.event_reply(event)
    if packed is not None:
        return packed
    if not isinstance(text, str):
        return None
    if "voice" in m:
        transcript = packet.get("voice_transcript", "") if not live else ""
        if isinstance(transcript, str) and transcript.strip():
            text = transcript.strip()
            via = "transcript"
        else:
            encoded = packet.get("voice_base64", "") if not live else ""
            try:
                if not voice.available():
                    raise voice.VoiceUnavailable(
                        "Распознавание голоса не настроено. Пришлите запрос текстом."
                    )
                if encoded:
                    if len(encoded) > MAX_FILE * 4 // 3 + 8:
                        raise BridgeError("Аудиофайл слишком велик.")
                    data = base64.b64decode(encoded, validate=True)
                elif live and int(m["voice"].get("file_size", 0)) <= MAX_FILE:
                    data = telegram_audio(m["voice"].get("file_id", ""))
                else:
                    raise BridgeError(
                        "Передайте voice_base64 или voice_transcript вместе с Update."
                    )
                text = voice.transcribe(data)
                via = "voice"
            except (ValueError, binascii.Error) as e:
                return reply(chat_id, str(e))
    if not text.strip():
        return reply(
            chat_id,
            "Пришлите текст или голос. Сценарии: /opt — опт, /clinic — стоматология.",
        )
    command = text.strip().lower().split("@")[0]
    if command == "/start":
        return reply(
            chat_id,
            "Выберите демонстрационный сценарий.",
            [{"label": "/opt"}, {"label": "/clinic"}],
        )
    scope = {"/opt": "wholesale", "/clinic": "clinic"}.get(
        command, store.scope(key) or "wholesale"
    )
    reset = command in ("/opt", "/clinic")
    s = store.chat(
        key,
        scope,
        text="" if reset else text,
        via=via,
        event="processed:" + event,
        reset=reset,
    )
    body = next(x["text"] for x in reversed(s["messages"]) if x["role"] == "bot")
    if s["order"]:
        q = s["order"]["quote"]
        body += "\n\n" + "\n".join(
            f"{i['name']} · {qty_label(i['qty'])} {i['unit']} × {money(i['price'])} = {money(i['total'])}"
            for i in q["items"]
        )
        if s["address"]:
            body += f"\nДоставка: {s['address']} · {money(q['shipping'])}"
        if s["slot"]:
            body += f"\nВремя: {s['slot']} МСК"
    result = reply(chat_id, body, s["actions"])
    store.save_event_reply(event, result)
    return result


def webhook_app(store, allowed, secret):
    if not allowed or not re.fullmatch(r"[A-Za-z0-9_-]{20,256}", secret):
        raise BridgeError(
            "Для webhook нужны разрешённые личные чаты и секрет длиной от 20 символов."
        )
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/telegram/webhook")
    async def hook(request: Request):
        if not hmac.compare_digest(
            request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), secret
        ):
            return JSONResponse({}, 403)
        raw = await request.body()
        if len(raw) > 1_000_000:
            return JSONResponse({}, 413)
        try:
            packet = json.loads(raw)
            if not isinstance(packet, dict) or "update" in packet:
                return JSONResponse({}, 400)
            result = handle(store, packet, allowed, live=True)
        except (ValueError, TypeError):
            return JSONResponse({}, 400)
        return result or {}

    return app


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["stdio", "webhook"])
    p.add_argument(
        "--data-dir", default=os.getenv("PRICEBOT_DATA", str(ROOT / "runtime"))
    )
    p.add_argument("--port", type=int, default=8722)
    p.add_argument(
        "--sandbox",
        action="store_true",
        help="Только stdio: разрешить синтетический chat.id 12345",
    )
    a = p.parse_args()
    allowed = chat_allowlist()
    if a.sandbox and a.mode != "stdio":
        p.error("--sandbox поддерживается только в stdio")
    if a.sandbox:
        allowed = {"12345"}
    if not allowed:
        p.error("Укажите PRICEBOT_ALLOWED_CHATS или используйте stdio --sandbox.")
    store = Store(Path(a.data_dir) / "bot.sqlite3")
    if a.mode == "webhook":
        import uvicorn

        app = webhook_app(store, allowed, os.getenv("PRICEBOT_WEBHOOK_SECRET", ""))
        uvicorn.run(
            app, host="127.0.0.1", port=a.port, access_log=False, log_level="warning"
        )
        return
    for line in sys.stdin:
        try:
            if len(line) > 6_000_000:
                raise BridgeError("Событие слишком большое.")
            packet = json.loads(line)
            if not isinstance(packet, dict):
                raise BridgeError("Ожидается JSON-объект.")
            result = handle(store, packet, allowed)
            answer = {
                "outbound": result,
                "delivery": "prepared" if result else "ignored",
            }
        except (ValueError, TypeError):
            answer = {"error": "Не удалось обработать событие."}
        print(json.dumps(answer, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
