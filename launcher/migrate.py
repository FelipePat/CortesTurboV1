from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

LEGACY_DATA_DIRS = ("output", "jobs", "assets")


class DataImportError(RuntimeError):
    pass


def import_legacy_data(source_root: Path, data_dir: Path, logger: logging.Logger | None = None) -> dict[str, Any]:
    """Copia dados antigos do repositório para a pasta de dados do usuário.

    Nunca remove nem sobrescreve arquivos existentes no destino.
    """
    log = logger or logging.getLogger("cortes.launcher")
    source_root = Path(source_root).expanduser().resolve()
    data_dir = Path(data_dir).expanduser().resolve()
    if not source_root.is_dir():
        raise DataImportError(f"Pasta de origem não encontrada: {source_root}")
    if source_root == data_dir:
        return {"source": str(source_root), "data_dir": str(data_dir), "copied": 0, "skipped": 0, "failed": 0, "bytes": 0}

    stats: dict[str, Any] = {
        "source": str(source_root),
        "data_dir": str(data_dir),
        "copied": 0,
        "skipped": 0,
        "failed": 0,
        "bytes": 0,
        "found_dirs": [],
    }
    for name in LEGACY_DATA_DIRS:
        src = source_root / name
        if not src.is_dir():
            continue
        stats["found_dirs"].append(name)
        dst_root = data_dir / name
        for item in sorted(src.rglob("*")):
            rel = item.relative_to(src)
            target = dst_root / rel
            try:
                if item.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not item.is_file():
                    stats["skipped"] += 1
                    continue
                if target.exists():
                    stats["skipped"] += 1
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                size = item.stat().st_size
                shutil.copy2(item, target)
                stats["copied"] += 1
                stats["bytes"] += size
            except Exception as e:  # noqa: BLE001
                stats["failed"] += 1
                log.warning("Falha ao importar %s: %s", item, e)
    log.info(
        "Importação de dados de %s: %s arquivos copiados, %s ignorados, %s falhas",
        source_root,
        stats["copied"],
        stats["skipped"],
        stats["failed"],
    )
    return stats
