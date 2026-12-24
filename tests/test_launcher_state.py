from __future__ import annotations

import json
from pathlib import Path

from launcher.state import LauncherState


def test_state_roundtrip_and_defaults(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    state = LauncherState(
        installed_version="0.6.0",
        previous_version="0.5.9",
        last_good_version="0.5.9",
        runtime_id="abc123",
        runtime_sha256="a" * 64,
        ffmpeg_version="9.1",
        ytdlp_version="2026.12.12",
        launcher_version="0.6.0",
        server_url="http://127.0.0.1:8000",
        server_pid=4321,
        control_token="token",
        last_update_check="2026-12-23T00:00:00Z",
    )
    state.save(path)
    loaded = LauncherState.load(path)
    assert loaded == state
    assert isinstance(loaded.server_pid, int)

    # Campos desconhecidos são ignorados e server_pid é normalizado.
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["campo_futuro"] = {"x": 1}
    raw["server_pid"] = "987"
    path.write_text(json.dumps(raw), encoding="utf-8")
    loaded2 = LauncherState.load(path)
    assert loaded2.server_pid == 987
    assert loaded2.installed_version == "0.6.0"

    bad = tmp_path / "bad.json"
    bad.write_text("{não é json", encoding="utf-8")
    assert LauncherState.load(bad) == LauncherState()
    assert LauncherState.load(tmp_path / "missing.json") == LauncherState()
