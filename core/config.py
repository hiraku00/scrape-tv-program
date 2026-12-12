"""config/programs.json の読み込み。"""

import json
from pathlib import Path

CONFIG_PATH = Path(__file__).parent.parent / "config" / "programs.json"


def load_config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
