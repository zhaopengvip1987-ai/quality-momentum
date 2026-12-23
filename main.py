"""Sandbox entrypoint for predicted-stocks-week-01.

The make.fun grading sandbox runs this offline; it only copies the
bind-by-receipt file PREDICTED.json to /output/PREDICTED.json. The live
trading bot is bot.py and runs on the entrant's own machine.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def main() -> int:
    candidates = [Path("/bot/PREDICTED.json"), Path(__file__).with_name("PREDICTED.json")]
    source = next((p for p in candidates if p.exists()), None)
    if source is None:
        raise FileNotFoundError("PREDICTED.json not found next to main.py or in /bot")
    out_dir = Path(os.environ.get("OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out_dir / "PREDICTED.json")
    os.chmod(out_dir / "PREDICTED.json", 0o644)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
