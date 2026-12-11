"""Сохраняет результаты реального локального прогона в examples/."""

from pathlib import Path
import sys
import tempfile
import json

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from store import Store


def main():
    with tempfile.TemporaryDirectory() as d:
        db = Store(Path(d) / "sample.sqlite3")
        for action in ("sample", "alt/W-102", "delivery", "demoaddr", "confirm"):
            order = db.chat("web:fictional-order", "wholesale", action=action)
        key = "web:fictional-appointment"
        db.chat(key, "clinic", action="sample")
        shown = db.chat(key, "clinic", action="slots")
        db.chat(key, "clinic", action=shown["actions"][0]["id"])
        booking = db.chat(key, "clinic", action="confirm")
        dest = ROOT / "examples"
        (dest / "confirmed_order.json").write_text(
            json.dumps(order["order"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (dest / "confirmed_booking.json").write_text(
            json.dumps(booking["order"], ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (dest / "manager_export.csv").write_bytes(db.export())


if __name__ == "__main__":
    main()
