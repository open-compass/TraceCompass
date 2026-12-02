"""Filesystem paths for uploads with deeply nested Windows directories."""
import os
from pathlib import Path


def filesystem_path(path: Path) -> Path:
    path = Path(path).resolve()
    value = str(path)
    if os.name == "nt" and not value.startswith("\\\\?\\"):
        value = "\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value
    return Path(value)
