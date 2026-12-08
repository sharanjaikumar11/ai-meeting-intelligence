"""Atomic JSON persistence for the single-process meeting service."""

import json
import threading
from pathlib import Path
from typing import Any


class JsonStore:
    """Serialize readers and atomic replacements within one server process."""

    def __init__(self) -> None:
        self._lock = threading.RLock()

    def save(self, folder: Path, name: str, value: Any) -> None:
        with self._lock:
            temporary = folder / (name + ".tmp")
            temporary.write_text(json.dumps(value, indent=2), encoding="utf-8")
            temporary.replace(folder / name)

    def read(self, path: Path) -> Any:
        with self._lock:
            return json.loads(path.read_text(encoding="utf-8"))
