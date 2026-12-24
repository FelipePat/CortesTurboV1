from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from .fsutil import atomic_write_json


@dataclass
class LauncherState:
    installed_version: str = ""
    previous_version: str = ""
    last_good_version: str = ""
    runtime_id: str = ""
    runtime_sha256: str = ""
    ffmpeg_version: str = ""
    ytdlp_version: str = ""
    launcher_version: str = ""
    server_url: str = ""
    server_pid: int = 0
    control_token: str = ""
    last_update_check: str = ""

    @classmethod
    def load(cls, path: Path) -> "LauncherState":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return cls()
        if not isinstance(data, dict):
            return cls()
        valid = {f.name for f in fields(cls)}
        filtered: dict[str, Any] = {k: v for k, v in data.items() if k in valid}
        if "server_pid" in filtered:
            try:
                filtered["server_pid"] = int(filtered["server_pid"] or 0)
            except (TypeError, ValueError):
                filtered["server_pid"] = 0
        return cls(**filtered)

    def save(self, path: Path) -> None:
        try:
            atomic_write_json(path, asdict(self))
        except Exception:  # noqa: BLE001
            # Estado é importante, mas não deve derrubar o app por disco cheio/permissão.
            raise
