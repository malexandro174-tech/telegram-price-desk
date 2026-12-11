"""Локальное распознавание OGG/Opus или записанного браузером WebM."""

from functools import lru_cache
import json
import os
from pathlib import Path
import shutil
import subprocess


class VoiceUnavailable(ValueError):
    pass


def model_path():
    return Path(
        os.environ.get("VOSK_MODEL_PATH")
        or Path(__file__).resolve().parent / "models" / "vosk-model-small-ru-0.22"
    )


def available():
    import importlib.util

    return bool(
        (model_path() / "am" / "final.mdl").is_file()
        and shutil.which("ffmpeg")
        and importlib.util.find_spec("vosk")
    )


@lru_cache(maxsize=1)
def model(path):
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    return Model(path)


def transcribe(data):
    if not available():
        raise VoiceUnavailable(
            "Локальное распознавание выключено. Установите зависимости и FFmpeg, затем запустите python scripts/install_voice_model.py или укажите VOSK_MODEL_PATH. Можно ввести текст расшифровки."
        )
    if not 0 < len(data) <= 4 * 1024 * 1024:
        raise ValueError("Допустим аудиофайл до 4 МБ.")
    try:
        pcm = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "pipe,fd",
                "-i",
                "pipe:0",
                "-t",
                "61",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            input=data,
            capture_output=True,
            timeout=18,
            check=True,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        raise ValueError("Не удалось декодировать запись.") from None
    if not pcm or len(pcm) > 60 * 32000:
        raise ValueError("Длительность записи должна быть до 60 секунд.")
    from vosk import KaldiRecognizer

    rec = KaldiRecognizer(model(str(model_path())), 16000)
    parts = []
    for i in range(0, len(pcm), 8000):
        if rec.AcceptWaveform(pcm[i : i + 8000]):
            parts.append(json.loads(rec.Result()).get("text", ""))
    parts.append(json.loads(rec.FinalResult()).get("text", ""))
    result = " ".join(filter(None, parts)).strip()
    if not result:
        raise ValueError(
            "Речь не удалось распознать. Повторите запись или введите текст."
        )
    return result
