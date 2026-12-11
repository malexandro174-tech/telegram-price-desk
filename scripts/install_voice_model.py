"""Install the pinned Russian Vosk model used by the Price Desk voice demo."""

import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

NAME = "vosk-model-small-ru-0.22"
URL = f"https://alphacephei.com/vosk/models/{NAME}.zip"
SHA256 = "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4"
ROOT = Path(__file__).resolve().parents[1] / "models"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(archive):
    target = ROOT / NAME
    checks = {}
    for line in (ROOT / "files.sha256").read_text().splitlines():
        checksum, name = line.split("  ", 1)
        checks[name] = checksum

    def checked(folder):
        return all((folder / name).is_file() and digest(folder / name) == expected
                   for name, expected in checks.items())

    if target.is_dir():
        if checked(target):
            return target
        raise ValueError(f"Модель в {target} отличается от эталона. Переместите её перед установкой.")

    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        staging = Path(temp)
        if archive is None:
            archive = staging / "model.zip"
            with urlopen(URL, timeout=90) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out)
        if digest(archive) != SHA256:
            raise ValueError("Контрольная сумма архива расходится с опубликованной.")
        model = staging / NAME
        with ZipFile(archive) as source:
            for name in checks:
                output = model / name
                output.parent.mkdir(parents=True, exist_ok=True)
                with source.open(f"{NAME}/{name}") as src, output.open("wb") as dest:
                    shutil.copyfileobj(src, dest)
        if not checked(model):
            raise ValueError("Файлы модели не прошли проверку.")
        try:
            model.rename(target)
        except OSError:
            if not checked(target):
                raise
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Local copy of the official model ZIP")
    try:
        print(install(parser.parse_args().archive))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Установка модели: {error}\n")
