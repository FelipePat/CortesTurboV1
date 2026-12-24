from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import __version__
from .engines import EngineError, EngineLocations, EngineManager
from .fsutil import DownloadError, ManifestError, fetch_json, is_newer, normalize_version, rmtree_safe, sha256_file
from .paths import LauncherPaths
from .process import (
    ServerBusyError,
    ServerProcess,
    ServerStartError,
    SingleInstance,
    get_health,
    http_json,
    open_browser,
    process_image_path,
    request_shutdown,
    terminate_process,
    wait_for_pid_exit,
)
from .state import LauncherState
from .ui import SplashUI, TrayController, ask_yes_no, show_error, show_info
from .updater import (
    AppUpdater,
    UpdateError,
    download_launcher_update,
    fetch_update_manifest,
    launcher_update_available,
    min_launcher_compatible,
)

DEFAULT_MANIFEST_URL = "https://github.com/FelipePat/CortesTURBO/releases/latest/download/update.json"
DEFAULT_PORT = 8000


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")


def _pid_is_our_runtime(pid: int, runtime_root: Path) -> bool:
    """Confere se o PID ainda corresponde a um runtime Python deste CortesTURBO."""
    if pid <= 0 or pid == os.getpid():
        return False
    image = process_image_path(pid)
    if image is None:
        return False
    try:
        image_s = os.path.normcase(str(Path(image).resolve()))
        root_s = os.path.normcase(str(Path(runtime_root).resolve()))
        return os.path.commonpath([image_s, root_s]) == root_s
    except (OSError, ValueError):
        return False


def setup_logging(paths: LauncherPaths, *, verbose: bool = False, to_console: bool = False) -> logging.Logger:
    paths.logs_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("cortes.launcher")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001
            pass
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    try:
        fh = RotatingFileHandler(paths.logs_dir / "launcher.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(fh)
    except Exception:  # noqa: BLE001
        pass
    if to_console or (not is_frozen() and getattr(sys, "stderr", None)):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        logger.addHandler(sh)
    if not logger.handlers:
        logger.addHandler(logging.NullHandler())
    return logger


def _args_after_finish_helper(argv: list[str]) -> list[str]:
    return list(argv)


def finish_launcher_update(
    old_pid: int,
    target_path: Path,
    forwarded_args: list[str],
    *,
    expected_sha256: str = "",
    canonical_target: Path | None = None,
    source_exe: Path | None = None,
) -> int:
    """Executado pela cópia baixada (CortesTURBO.update.exe) após o processo antigo sair.

    Segurança (fail-closed): só substitui o alvo canônico do launcher e só quando o
    SHA-256 do executável em execução confere com o hash esperado do manifesto verificado.
    """
    log = logging.getLogger("cortes.launcher")
    if not log.handlers:
        # helper pode rodar em processo separado; registra no launcher.log padrão.
        try:
            paths = LauncherPaths.from_env()
            setup_logging(paths)
            log = logging.getLogger("cortes.launcher")
        except Exception:
            pass

    wait_for_pid_exit(old_pid, timeout=45.0)
    source = Path(source_exe or sys.executable).resolve()
    target = Path(target_path).resolve()
    canonical = Path(canonical_target).resolve() if canonical_target is not None else LauncherPaths.from_env().launcher_exe.resolve()
    expected = str(expected_sha256 or "").strip().lower()

    if target != canonical:
        log.error("Atualização do launcher bloqueada: alvo não canônico (%s != %s).", target, canonical)
        return 2
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        log.error("Atualização do launcher bloqueada: hash esperado ausente/inválido.")
        return 2
    try:
        actual = sha256_file(source).lower()
    except Exception as e:
        log.error("Atualização do launcher bloqueada: falha ao calcular SHA-256 de %s: %s", source, e)
        return 2
    if actual != expected:
        log.error("Atualização do launcher bloqueada: SHA-256 divergente (esperado=%s atual=%s).", expected, actual)
        return 2
    if not source.is_file():
        log.error("Atualização do launcher bloqueada: executável de origem ausente: %s", source)
        return 2

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".new")
    last_error: Exception | None = None
    for _ in range(20):
        try:
            with source.open("rb") as src, tmp.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            os.replace(tmp, target)
            last_error = None
            break
        except Exception as e:  # noqa: BLE001
            last_error = e
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            time.sleep(0.5)
    if last_error is not None:
        log.error("Atualização do launcher falhou ao copiar para %s: %s", target, last_error)
        return 1
    log.info("Launcher atualizado com sucesso em %s (sha256=%s).", target, expected)
    try:
        flags: dict[str, Any] = {"cwd": str(target.parent), "close_fds": True}
        if os.name == "nt":
            flags["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(target), *forwarded_args], **flags)
    except Exception as e:  # noqa: BLE001
        log.error("Launcher atualizado mas falhou ao reabrir %s: %s", target, e)
        return 1
    return 0


def maybe_self_install(paths: LauncherPaths, forwarded_args: list[str], logger: logging.Logger) -> subprocess.Popen[Any] | None:
    """Se o .exe estiver em Downloads/Desktop, copia para %LOCALAPPDATA% e inicia a cópia estável."""
    if not is_frozen():
        return None
    current = Path(sys.executable).resolve()
    target = paths.launcher_exe.resolve()
    if current == target or current.parent == paths.install_dir.resolve():
        # Limpa sobras de atualização do lançador.
        for leftover in (paths.install_dir / "CortesTURBO.update.exe", target.with_name(target.name + ".new")):
            try:
                if leftover.exists() and leftover.resolve() != current:
                    leftover.unlink()
            except OSError:
                pass
        return None
    paths.install_dir.mkdir(parents=True, exist_ok=True)
    need_install = not target.exists()
    if not need_install:
        try:
            need_install = current.stat().st_size != target.stat().st_size or sha256_file(current) != sha256_file(target)
        except OSError:
            need_install = False
    if need_install:
        tmp = target.with_name(target.name + ".installing")
        try:
            shutil.copy2(current, tmp)
            os.replace(tmp, target)
            logger.info("Lançador instalado/atualizado em %s", target)
        except OSError as e:
            # Alvo pode estar em execução (outra instância): usa a cópia existente.
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            if not target.exists():
                raise
            logger.warning("Não foi possível substituir %s (%s); usando cópia instalada.", target, e)
    flags: dict[str, Any] = {"cwd": str(paths.install_dir), "close_fds": True}
    if os.name == "nt":
        flags["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    return subprocess.Popen([str(target), *forwarded_args], **flags)


@dataclass
class RuntimeContext:
    paths: LauncherPaths
    state: LauncherState
    logger: logging.Logger
    app_dir: Path
    version: str
    runtime_python: Path
    locations: EngineLocations
    server_url: str
    controller: ServerProcess | None
    control_token: str
    manifest_url: str
    args: argparse.Namespace
    restart_requested: bool = False
    exit_requested: bool = False
    adopted: bool = False
    tray: TrayController | None = None


@dataclass
class StartupResult:
    exited_for_update: bool = False
    context: RuntimeContext | None = None
    attached_url: str = ""


class StartupRunner:
    def __init__(
        self,
        paths: LauncherPaths,
        args: argparse.Namespace,
        logger: logging.Logger,
        status_cb: Callable[[str, float | None], None],
        progress_cb: Callable[[int, int], None],
    ) -> None:
        self.paths = paths
        self.args = args
        self.log = logger
        self.status_cb = status_cb
        self.progress_cb = progress_cb
        self.state = LauncherState.load(paths.state_file)

    def _status(self, message: str) -> None:
        self.log.info(message)
        self.status_cb(message, None)

    def _manifest_url(self) -> str:
        raw = getattr(self.args, "manifest_url", "") or os.environ.get("CORTES_UPDATE_URL", "") or DEFAULT_MANIFEST_URL
        return str(raw).strip()

    def prepare(self) -> StartupResult:
        self.paths.ensure()
        self.state.launcher_version = __version__
        self.state.save(self.paths.state_file)

        # Nunca atualizar durante um job ativo: se o servidor existente está ocupado,
        # apenas abre a interface atual e não toca em app/runtime/motores.
        existing_url = self.state.server_url
        if existing_url:
            health = get_health(existing_url, timeout=1.0)
            if health and health.get("busy"):
                self.log.info("Servidor ocupado em %s; ignorando atualização durante job ativo.", existing_url)
                return StartupResult(attached_url=existing_url)

        old_installed = self.state.installed_version

        manifest: dict[str, Any] | None = None
        manifest_url = self._manifest_url()
        updates_enabled = manifest_url.lower() not in {"", "off", "0", "false", "none", "disabled"} and not getattr(self.args, "no_update", False)
        if updates_enabled:
            self.status_cb("Verificando atualizações...", None)
            try:
                manifest = fetch_update_manifest(manifest_url, timeout=4.0)
                self.state.last_update_check = _utc_now()
                self.log.info("Release estável mais recente: v%s", manifest.get("version"))
            except UpdateError as e:
                self.log.warning("Não foi possível verificar/validar atualização: %s", e)
                if not self.state.installed_version:
                    raise UpdateError(
                        "Não foi possível obter a primeira instalação (verifique a internet e tente novamente).\n"
                        f"Detalhe: {e}"
                    ) from e

        if manifest is not None:
            if not min_launcher_compatible(manifest, __version__) and not launcher_update_available(manifest, __version__):
                raise UpdateError("Esta versão do lançador é antiga demais para o release atual. Baixe o executável novamente.")
            if launcher_update_available(manifest, __version__):
                if is_frozen():
                    self._status(f"Atualizando lançador para v{manifest.get('launcher', {}).get('version')}...")
                    try:
                        new_exe = download_launcher_update(manifest, self.paths, progress_cb=self.progress_cb, logger=self.log)
                    except UpdateError as e:
                        if not min_launcher_compatible(manifest, __version__):
                            raise
                        self.log.warning("Atualização do lançador falhou; continuando com a versão atual: %s", e)
                    else:
                        flags: dict[str, Any] = {"cwd": str(self.paths.install_dir), "close_fds": True}
                        if os.name == "nt":
                            flags["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                        forwarded = list(getattr(self.args, "forwarded_args", []))
                        expected_sha = str((manifest.get("launcher") or {}).get("sha256") or "").strip().lower()
                        cmd = [
                            str(new_exe),
                            "--finish-launcher-update",
                            str(os.getpid()),
                            str(self.paths.launcher_exe),
                            expected_sha,
                            *forwarded,
                        ]
                        subprocess.Popen(cmd, **flags)
                        self.log.info("Atualização do lançador entregue ao helper; encerrando processo atual.")
                        return StartupResult(exited_for_update=True)
                else:
                    self.log.info("Atualização de lançador ignorada em modo código-fonte.")

        app_updater = AppUpdater(
            self.paths,
            self.state,
            logger=self.log,
            status_cb=self._status,
            progress_cb=self.progress_cb,
        )

        if manifest is not None:
            try:
                app_dir, version, app_updated = app_updater.ensure_app(manifest)
            except UpdateError:
                current = app_updater.current_app_dir()
                if current is None:
                    raise
                self.log.exception("Falha ao preparar atualização; mantendo versão instalada.")
                app_dir, version, app_updated = current, self.state.installed_version, False
        else:
            current = app_updater.current_app_dir()
            if current is None:
                raise UpdateError("Aplicativo não instalado e não foi possível consultar o manifesto de release.")
            app_dir, version, app_updated = current, self.state.installed_version, False
        if old_installed and old_installed != version:
            self.log.info("App atualizado de v%s para v%s", old_installed, version)

        engines = EngineManager(
            self.paths,
            self.state,
            logger=self.log,
            status_cb=self._status,
            progress_cb=self.progress_cb,
        )
        try:
            runtime_python = self._ensure_runtime(engines, manifest)
            ffmpeg_pair = self._ensure_ffmpeg(engines, manifest)
            ytdlp_path = self._ensure_ytdlp(engines, manifest)

            if not getattr(self.args, "no_ytdlp_update", False) and os.environ.get("CORTES_DISABLE_YTDLP_UPDATE", "") not in {"1", "true", "yes"}:
                updated = engines.update_ytdlp_latest()
                if updated is not None and updated.is_file():
                    ytdlp_path = updated

            locations = EngineLocations(
                runtime_python=runtime_python,
                ffmpeg=ffmpeg_pair[0],
                ffprobe=ffmpeg_pair[1],
                ytdlp=ytdlp_path,
            )

            self._ensure_whisper(engines, runtime_python, app_dir, first_install=not bool(old_installed))

            token = self.state.control_token or secrets.token_urlsafe(24)
            self.state.control_token = token
            self.state.save(self.paths.state_file)

            controller = ServerProcess(self.paths, engines, logger=self.log)
            runtime = self._launch_server(
                controller=controller,
                app_dir=app_dir,
                runtime_python=runtime_python,
                locations=locations,
                token=token,
                app_updater=app_updater,
                app_updated=app_updated,
            )
        except Exception:
            # Falha antes de confirmar a nova versão: desfaz a ativação do app.
            if app_updated and self.state.previous_version:
                rolled = app_updater.rollback()
                if rolled is not None:
                    self.log.warning("Falha após preparar v%s; app revertido para v%s.", version, rolled[1])
            raise
        if runtime is None:
            raise ServerStartError("Não foi possível iniciar o servidor com a versão atual nem com a anterior.")
        context, server_was_updated = runtime
        if server_was_updated:
            app_updater.confirm_active()

        if not context.adopted:
            self.state.server_url = context.server_url
            if context.controller is not None and context.controller.proc is not None:
                self.state.server_pid = int(context.controller.proc.pid)
            self.state.save(self.paths.state_file)
        if not getattr(self.args, "no_browser", False):
            open_browser(context.server_url)
        self.log.info("Pronto: v%s em %s%s", context.version, context.server_url, " (servidor existente)" if context.adopted else "")
        return StartupResult(context=context)

    def _ensure_runtime(self, engines: EngineManager, manifest: dict[str, Any] | None) -> Path:
        spec = manifest.get("runtime") if manifest else None
        if isinstance(spec, dict):
            return engines.ensure_runtime(spec)
        current = engines.current_runtime_python()
        if current is None:
            raise EngineError("Runtime Python não instalado e manifesto sem informação de runtime.")
        return current

    def _ensure_ffmpeg(self, engines: EngineManager, manifest: dict[str, Any] | None) -> tuple[Path, Path]:
        spec = (manifest or {}).get("engines", {}).get("ffmpeg")
        if isinstance(spec, dict):
            return engines.ensure_ffmpeg(spec)
        current = engines.current_ffmpeg()
        if current is None:
            raise EngineError("FFmpeg não instalado e manifesto sem informação do motor.")
        return current

    def _ensure_ytdlp(self, engines: EngineManager, manifest: dict[str, Any] | None) -> Path:
        spec = (manifest or {}).get("engines", {}).get("ytdlp")
        if isinstance(spec, dict):
            return engines.ensure_ytdlp(spec)
        current = engines.current_ytdlp()
        if current is None:
            raise EngineError("yt-dlp não instalado e manifesto sem informação do motor.")
        return current

    def _ensure_whisper(self, engines: EngineManager, runtime_python: Path, app_dir: Path, *, first_install: bool) -> None:
        if engines.has_whisper_model("small"):
            return
        if os.environ.get("CORTES_SKIP_WHISPER", "") in {"1", "true", "yes"}:
            return
        try:
            engines.ensure_whisper_model(runtime_python, app_dir, "small")
        except EngineError as e:
            if first_install:
                raise
            self.log.warning("Modelo Whisper small não ficou pronto agora; será baixado quando necessário: %s", e)

    def _adopt_or_stop_orphan(self, token: str) -> tuple[str, bool]:
        """Retorna (url_existente_ou_vazio, ocupado). Encerra servidor ocioso de execução anterior."""
        old_url = self.state.server_url
        if not old_url:
            return "", False
        health = get_health(old_url, timeout=1.0)
        if not health:
            return "", False
        if health.get("busy"):
            self.log.info("Servidor existente ocupado em %s; mantendo-o.", old_url)
            return old_url, True
        self.log.info("Encerrando servidor ocioso anterior em %s", old_url)
        try:
            request_shutdown(old_url, token or self.state.control_token, timeout=2.0)
        except Exception as e:  # noqa: BLE001
            self.log.warning("Falha ao encerrar servidor anterior via API: %s", e)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if get_health(old_url, timeout=0.5) is None:
                return "", False
            time.sleep(0.2)
        pid = int(self.state.server_pid or 0)
        if pid > 0:
            if not _pid_is_our_runtime(pid, self.paths.runtime_root):
                self.log.warning(
                    "PID %s do servidor anterior não corresponde a um runtime deste CortesTURBO; não encerrando à força.",
                    pid,
                )
            else:
                self.log.warning("Forçando encerramento do servidor ocioso PID %s", pid)
                try:
                    if os.name == "nt":
                        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    else:
                        os.kill(pid, 15)
                except Exception as e:  # noqa: BLE001
                    self.log.warning("Falha ao encerrar o PID %s à força: %s", pid, e)
                time.sleep(0.5)
                if get_health(old_url, timeout=0.5) is None:
                    return "", False
        self.log.warning("Servidor anterior não encerrou; mantendo-o em execução.")
        return old_url, False

    def _make_context(
        self,
        *,
        app_dir: Path,
        version: str,
        runtime_python: Path,
        locations: EngineLocations,
        controller: ServerProcess | None,
        server_url: str,
        token: str,
        adopted: bool = False,
    ) -> RuntimeContext:
        return RuntimeContext(
            paths=self.paths,
            state=self.state,
            logger=self.log,
            app_dir=app_dir,
            version=version,
            runtime_python=runtime_python,
            locations=locations,
            server_url=server_url,
            controller=controller,
            control_token=token,
            manifest_url=self._manifest_url(),
            args=self.args,
            adopted=adopted,
        )

    def _launch_server(
        self,
        *,
        controller: ServerProcess,
        app_dir: Path,
        runtime_python: Path,
        locations: EngineLocations,
        token: str,
        app_updater: AppUpdater,
        app_updated: bool,
    ) -> tuple[RuntimeContext, bool] | None:
        try:
            preferred = int(os.environ.get("CORTES_PORT", "") or DEFAULT_PORT)
        except ValueError:
            preferred = DEFAULT_PORT

        existing_url, busy = self._adopt_or_stop_orphan(token)
        if existing_url:
            # Servidor antigo permaneceu ativo (job em andamento ou não encerrou).
            # Não confirma a versão nova e desfaz a ativação do app se houve atualização.
            adopted_version = self.state.installed_version or self.state.last_good_version
            if app_updated and self.state.previous_version:
                rolled = app_updater.rollback()
                if rolled is not None:
                    app_dir, adopted_version = rolled
            self.log.warning(
                "Servidor existente em %s (%s); reutilizando sem atualizar.",
                existing_url,
                "ocupado" if busy else "não encerrou",
            )
            context = self._make_context(
                app_dir=app_dir,
                version=adopted_version,
                runtime_python=runtime_python,
                locations=locations,
                controller=None,
                server_url=existing_url,
                token=token,
                adopted=True,
            )
            return context, False

        self.state.server_url = ""
        self.state.server_pid = 0
        self.state.control_token = token
        self.state.save(self.paths.state_file)

        self.status_cb("Iniciando servidor...", None)
        try:
            controller.start(
                app_dir=app_dir,
                runtime_python=runtime_python,
                locations=locations,
                token=token,
                preferred_port=preferred,
            )
            health = controller.wait_ready(timeout=75.0)
            if not health.get("ok"):
                raise ServerStartError("Health check retornou estado inválido.")
        except Exception as e:  # noqa: BLE001
            self.log.exception("Falha ao iniciar servidor: %s", e)
            controller.stop_running()
            if app_updated and self.state.previous_version:
                rolled = app_updater.rollback()
                if rolled is not None:
                    prev_dir, prev_version = rolled
                    self.log.warning("Tentando rollback para v%s após falha no servidor.", prev_version)
                    try:
                        self.state.control_token = token
                        controller2 = ServerProcess(self.paths, EngineManager(self.paths, self.state, logger=self.log), logger=self.log)
                        controller2.start(
                            app_dir=prev_dir,
                            runtime_python=runtime_python,
                            locations=locations,
                            token=token,
                            preferred_port=preferred,
                        )
                        health2 = controller2.wait_ready(timeout=75.0)
                        if not health2.get("ok"):
                            raise ServerStartError("Health check inválido após rollback.")
                        context = self._make_context(
                            app_dir=prev_dir,
                            version=prev_version,
                            runtime_python=runtime_python,
                            locations=locations,
                            controller=controller2,
                            server_url=controller2.base_url,
                            token=token,
                        )
                        return context, False
                    except Exception as rollback_error:  # noqa: BLE001
                        self.log.exception("Rollback também falhou: %s", rollback_error)
                        try:
                            controller2.stop_running()
                        except Exception:  # noqa: BLE001
                            pass
            raise ServerStartError(f"Falha ao iniciar o servidor:\n{e}") from e

        context = self._make_context(
            app_dir=app_dir,
            version=self.state.installed_version,
            runtime_python=runtime_python,
            locations=locations,
            controller=controller,
            server_url=controller.base_url,
            token=token,
        )
        return context, True


def _progress_printer(status_cb: Callable[[str, float | None], None], label: str) -> Callable[[int, int], None]:
    def cb(downloaded: int, total: int) -> None:
        if total and total > 0:
            mb_done = downloaded / (1024 * 1024)
            mb_total = total / (1024 * 1024)
            status_cb(f"{label} ({mb_done:.1f}/{mb_total:.1f} MB)", min(1.0, downloaded / total))
        else:
            status_cb(f"{label} ({downloaded / (1024 * 1024):.1f} MB)", None)

    return cb


def _startup_worker(
    paths: LauncherPaths,
    args: argparse.Namespace,
    logger: logging.Logger,
    ui: SplashUI,
    result_queue: "queue.Queue[tuple[str, Any]]",
) -> None:
    def status_cb(text: str, fraction: float | None = None) -> None:
        ui.set_status(text, fraction)

    progress_cb = _progress_printer(status_cb, "Baixando")

    def target() -> None:
        runner = StartupRunner(paths, args, logger, status_cb, progress_cb)
        return runner.prepare()

    try:
        result = target()
        result_queue.put(("ok", result))
    except Exception as e:  # noqa: BLE001
        logger.exception("Falha na inicialização: %s", e)
        result_queue.put(("error", e))


def _show_startup_ui_and_run(runner_fn: Callable[[], Any], ui_enabled: bool) -> Any:
    if not ui_enabled:
        return runner_fn()
    # Implementado em _run_with_splash; mantido separado para testes não-GUI.
    raise NotImplementedError


def _run_with_splash(paths: LauncherPaths, args: argparse.Namespace, logger: logging.Logger) -> StartupResult:
    use_ui = not getattr(args, "no_ui", False)
    if not use_ui:
        status_cb = lambda text, fraction=None: logger.info("%s", text)  # noqa: E731
        runner = StartupRunner(paths, args, logger, status_cb, _progress_printer(status_cb, "Baixando"))
        return runner.prepare()

    ui = SplashUI(__version__)
    if not ui.enabled:
        status_cb = lambda text, fraction=None: logger.info("%s", text)  # noqa: E731
        runner = StartupRunner(paths, args, logger, status_cb, _progress_printer(status_cb, "Baixando"))
        return runner.prepare()

    result_queue: "queue.Queue[tuple[str, Any]]" = queue.Queue()
    thread = threading.Thread(
        target=_startup_worker,
        args=(paths, args, logger, ui, result_queue),
        name="cortes-startup",
        daemon=True,
    )
    thread.start()
    while True:
        try:
            kind, payload = result_queue.get_nowait()
            ui.close()
            if kind == "error":
                raise payload
            return payload
        except queue.Empty:
            pass
        try:
            if not ui.enabled or ui.root is None:
                raise RuntimeError("UI indisponível")
            ui.pump()
            ui.root.update()
        except Exception:  # noqa: BLE001
            ui.close()
            kind, payload = result_queue.get()
            if kind == "error":
                raise payload
            return payload
        time.sleep(0.05)


def _spawn_launcher_again(args: argparse.Namespace, logger: logging.Logger) -> None:
    try:
        if is_frozen():
            cmd = [sys.executable]
        else:
            root = Path(__file__).resolve().parents[1]
            cmd = [sys.executable, str(root / "launcher_app.py")]
        safe: list[str] = []
        if getattr(args, "no_browser", False):
            safe.append("--no-browser")
        if getattr(args, "no_ui", False):
            safe.append("--no-ui")
        if getattr(args, "no_tray", False):
            safe.append("--no-tray")
        if getattr(args, "no_update", False):
            safe.append("--no-update")
        if getattr(args, "no_ytdlp_update", False):
            safe.append("--no-ytdlp-update")
        if getattr(args, "verbose", False):
            safe.append("--verbose")
        manifest_url = getattr(args, "manifest_url", "")
        if manifest_url:
            safe.extend(["--manifest-url", str(manifest_url)])
        flags: dict[str, Any] = {"cwd": str(Path.cwd()), "close_fds": True}
        if os.name == "nt":
            flags["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(cmd + safe, **flags)
        logger.info("Novo lançador iniciado para aplicar atualização.")
    except Exception as e:  # noqa: BLE001
        logger.exception("Falha ao reiniciar lançador: %s", e)


def _make_tray_handlers(context: RuntimeContext) -> dict[str, Callable[[], None]]:
    tray_holder: dict[str, TrayController | None] = {"tray": context.tray}
    logger = context.logger
    paths = context.paths

    def notify(msg: str) -> None:
        tray = tray_holder["tray"]
        if tray:
            tray.notify(msg)
        else:
            logger.info("Notificação: %s", msg)

    def open_ui() -> None:
        open_browser(context.server_url)

    def open_data() -> None:
        try:
            if os.name == "nt":
                os.startfile(str(paths.data_dir))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(paths.data_dir)])
        except Exception as e:  # noqa: BLE001
            logger.warning("Falha ao abrir pasta de dados: %s", e)

    def open_logs() -> None:
        try:
            logs = paths.logs_dir
            logs.mkdir(parents=True, exist_ok=True)
            if paths.state_dir.exists():
                pass
            if os.name == "nt":
                os.startfile(str(logs))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", str(logs)])
        except Exception as e:  # noqa: BLE001
            logger.warning("Falha ao abrir logs: %s", e)

    def stop_server() -> bool:
        try:
            health = get_health(context.server_url, timeout=1.5)
            if health and health.get("busy"):
                notify("Há um job em execução. Aguarde ou cancele antes de encerrar.")
                return False
            request_shutdown(context.server_url, context.control_token, timeout=2.5)
        except ServerBusyError:
            notify("Há um job em execução. Aguarde ou cancele antes de encerrar.")
            return False
        except Exception as e:  # noqa: BLE001
            logger.warning("Falha ao pedir encerramento do servidor: %s", e)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if get_health(context.server_url, timeout=0.5) is None:
                break
            time.sleep(0.2)
        if context.controller is not None:
            context.controller.stop_running()
        return True

    def quit_app() -> None:
        if not stop_server():
            return
        context.state.server_url = ""
        context.state.server_pid = 0
        try:
            context.state.save(paths.state_file)
        except Exception:  # noqa: BLE001
            pass
        context.exit_requested = True
        tray = tray_holder["tray"]
        if tray:
            tray.stop()

    def check_updates() -> None:
        if not context.manifest_url or context.manifest_url.lower() in {"off", "0", "false", "none", "disabled"}:
            notify("Verificação de atualizações está desativada.")
            return
        try:
            manifest = fetch_update_manifest(context.manifest_url, timeout=5.0)
        except Exception as e:  # noqa: BLE001
            notify(f"Não foi possível verificar atualizações agora: {e}")
            return
        target = manifest["version"]
        if not is_newer(target, context.state.installed_version):
            notify(f"Você já está na versão mais recente (v{context.state.installed_version}).")
            return
        health = get_health(context.server_url, timeout=1.5)
        if health and health.get("busy"):
            notify(f"Atualização v{target} disponível, mas há um job em execução. Ela será aplicada depois.")
            return
        if not ask_yes_no(f"Atualização v{target} disponível.\n\nBaixar, reiniciar e atualizar agora?"):
            return
        if not stop_server():
            return
        context.restart_requested = True
        tray = tray_holder["tray"]
        if tray:
            tray.stop()

    return {
        "open": open_ui,
        "check_updates": check_updates,
        "open_data": open_data,
        "open_logs": open_logs,
        "quit": quit_app,
    }


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="CortesTURBO", description="Lançador local do CortesTURBO.")
    parser.add_argument("--version", action="version", version=f"CortesTURBO {__version__}")
    parser.add_argument("--manifest-url", default="", help="URL alternativa do update.json (debug)")
    parser.add_argument("--no-update", action="store_true", help="Não busca atualizações nesta execução")
    parser.add_argument("--no-ytdlp-update", action="store_true", help="Não busca yt-dlp mais novo nesta execução")
    parser.add_argument("--no-browser", action="store_true", help="Não abre o navegador automaticamente")
    parser.add_argument("--no-ui", action="store_true", help="Sem janela de splash (logs no console)")
    parser.add_argument("--no-tray", action="store_true", help="Sem ícone na bandeja (debug)")
    parser.add_argument("--import-data-from", default="", help="Copia output/jobs/assets de uma pasta antiga sem apagar originais")
    parser.add_argument("--verbose", action="store_true")
    args, unknown = parser.parse_known_args(argv)
    args.forwarded_args = list(argv)
    return args


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "--finish-launcher-update":
        if len(raw_argv) < 4:
            return 2
        try:
            old_pid = int(raw_argv[1])
        except ValueError:
            return 2
        target = Path(raw_argv[2])
        expected_sha256 = str(raw_argv[3] or "").strip()
        return finish_launcher_update(old_pid, target, raw_argv[4:], expected_sha256=expected_sha256)

    args = _parse_args(raw_argv)
    paths = LauncherPaths.from_env()
    try:
        paths.ensure()
    except Exception as e:  # noqa: BLE001
        show_error(f"Não foi possível criar as pastas do CortesTURBO:\n{e}")
        return 1
    logger = setup_logging(paths, verbose=bool(args.verbose), to_console=(not is_frozen()) or bool(args.verbose))
    logger.info("==== CortesTURBO launcher v%s iniciado ====", __version__)

    # Auto-instalação/cópia estável para %LOCALAPPDATA% (somente .exe congelado).
    try:
        proc = maybe_self_install(paths, raw_argv, logger)
    except Exception as e:  # noqa: BLE001
        logger.exception("Falha na autoinstalação do launcher: %s", e)
        show_error(f"Falha ao instalar o CortesTURBO em {paths.install_dir}:\n{e}", logger)
        return 1
    if proc is not None:
        return 0

    single = SingleInstance()
    if not single.acquire():
        logger.info("Já existe uma instância; abrindo interface existente.")
        state = LauncherState.load(paths.state_file)
        url = state.server_url or f"http://127.0.0.1:{DEFAULT_PORT}"
        # Se a primeira instância ainda estiver preparando, aguarda um pouco.
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and get_health(url, timeout=0.4) is None:
            time.sleep(0.35)
        open_browser(url)
        return 0

    exit_code = 0
    context: RuntimeContext | None = None
    try:
        import_from = str(getattr(args, "import_data_from", "") or os.environ.get("CORTES_IMPORT_DATA_FROM", "")).strip()
        if import_from:
            from .migrate import import_legacy_data

            stats = import_legacy_data(Path(import_from), paths.data_dir, logger)
            logger.info("Dados importados para %s (%s copiados, %s ignorados).", paths.data_dir, stats["copied"], stats["skipped"])
            args.import_data_from = ""
        result = _run_with_splash(paths, args, logger)
        if result.exited_for_update:
            return 0
        if result.attached_url:
            logger.info("Servidor existente ocupado em %s; abrindo interface sem atualizar.", result.attached_url)
            if not getattr(args, "no_browser", False):
                open_browser(result.attached_url)
            return 0
        context = result.context
        if context is None:
            return 1

        if getattr(args, "no_tray", False):
            logger.info("Bandeja desativada (--no-tray). Servidor em %s", context.server_url)
            # Mantém o processo enquanto o servidor estiver vivo.
            try:
                while True:
                    health = get_health(context.server_url, timeout=1.0)
                    if health is None:
                        break
                    if context.controller is not None and not context.controller.is_alive():
                        break
                    if context.controller is None and context.adopted and not health.get("busy"):
                        # Servidor adotado ficou ocioso; nada mais a supervisionar aqui.
                        break
                    time.sleep(0.8)
            except KeyboardInterrupt:
                pass
        else:
            tray = TrayController({}, logger=logger)
            context.tray = tray
            tray.handlers = _make_tray_handlers(context)
            try:
                tray.notify(f"CortesTURBO v{context.version} iniciado.")
            except Exception:  # noqa: BLE001
                pass
            ran = tray.run()
            if not ran:
                logger.warning("Bandeja indisponível; mantendo processo até o servidor encerrar.")
                try:
                    while get_health(context.server_url, timeout=1.0) is not None:
                        if context.controller is not None and not context.controller.is_alive():
                            break
                        time.sleep(0.8)
                except KeyboardInterrupt:
                    pass
    except UpdateError as e:
        logger.error("Erro de atualização: %s", e)
        show_error(str(e), logger)
        exit_code = 1
    except (EngineError, ServerStartError, DownloadError, ManifestError) as e:
        logger.error("Erro na inicialização: %s", e)
        show_error(str(e), logger)
        exit_code = 1
    except Exception as e:  # noqa: BLE001
        logger.exception("Erro inesperado: %s", e)
        show_error(f"Erro inesperado no CortesTURBO:\n{e}", logger)
        exit_code = 1
    finally:
        restart = bool(context and context.restart_requested)
        if context is not None and not restart and not context.adopted:
            if context.controller is not None:
                context.controller.stop_running()
            try:
                context.state.server_url = ""
                context.state.server_pid = 0
                context.state.save(paths.state_file)
            except Exception:  # noqa: BLE001
                pass
        single.release()
        if restart:
            _spawn_launcher_again(args, logger)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
