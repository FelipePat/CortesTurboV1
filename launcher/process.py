from __future__ import annotations

import ctypes
import json
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from .engines import EngineLocations, EngineManager
from .paths import LauncherPaths


class ServerStartError(RuntimeError):
    pass


class ServerBusyError(RuntimeError):
    pass


def http_json(
    url: str,
    *,
    method: str = "GET",
    timeout: float = 3.0,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any] | None]:
    data = None
    req_headers = {"User-Agent": "CortesTURBO-Launcher/0.6", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:  # noqa: BLE001
                body = None
            return int(getattr(resp, "status", 200)), body
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
            body = json.loads(raw.decode("utf-8")) if raw else None
        except Exception:  # noqa: BLE001
            body = None
        return int(e.code), body
    except Exception:  # noqa: BLE001
        return 0, None


def get_health(base_url: str, timeout: float = 1.5) -> dict[str, Any] | None:
    code, data = http_json(base_url.rstrip("/") + "/health", timeout=timeout)
    if code == 200 and isinstance(data, dict) and data.get("service") == "cortes-turbo":
        return data
    return None


def request_shutdown(base_url: str, token: str, timeout: float = 3.0) -> bool:
    origin = base_url.rstrip("/")
    code, data = http_json(
        origin + "/api/shutdown",
        method="POST",
        timeout=timeout,
        headers={"X-Cortes-Token": token or "", "Origin": origin},
        payload={},
    )
    if code == 409:
        raise ServerBusyError((data or {}).get("error") or "Há um job em execução.")
    if code == 200 and isinstance(data, dict) and data.get("ok"):
        return True
    if code == 0:
        # Já não está rodando.
        return True
    raise ServerStartError(f"Falha ao encerrar servidor (HTTP {code}): {(data or {}).get('error', '')}")


def open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001
        pass


def _tail(path: Path, max_chars: int = 2500) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[-max_chars:]


def pick_free_port(preferred: int, host: str = "127.0.0.1", attempts: int = 12) -> int:
    for offset in range(max(1, attempts)):
        port = int(preferred) + offset
        if not (1 <= port <= 65535):
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def terminate_process(proc: subprocess.Popen[Any] | None, timeout: float = 5.0) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
            return
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
    except Exception:  # noqa: BLE001
        pass


class ServerProcess:
    def __init__(
        self,
        paths: LauncherPaths,
        engine_manager: EngineManager,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        self.paths = paths
        self.engine_manager = engine_manager
        self.log = logger or logging.getLogger("cortes.launcher")
        self.proc: subprocess.Popen[Any] | None = None
        self.port: int = 0
        self.base_url: str = ""
        self.token: str = ""
        self._log_handle: Any = None

    def log_path(self) -> Path:
        return self.paths.logs_dir / "server.log"

    def start(
        self,
        *,
        app_dir: Path,
        runtime_python: Path,
        locations: EngineLocations,
        token: str,
        preferred_port: int = 8000,
    ) -> str:
        self.stop_running()
        port = pick_free_port(preferred_port)
        env = self.engine_manager.build_server_env(app_dir, runtime_python, locations, token)
        self.paths.logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = self.log_path()
        self._log_handle = log_file.open("ab")
        cmd = [
            str(runtime_python),
            str(app_dir / "server.py"),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--data-dir",
            str(self.paths.data_dir),
        ]
        kwargs: dict[str, Any] = {
            "cwd": str(app_dir),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": self._log_handle,
            "stderr": subprocess.STDOUT,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.log.info("Iniciando servidor em %s: %s", port, " ".join(cmd))
        self.proc = subprocess.Popen(cmd, **kwargs)
        try:
            self._log_handle.close()
        except Exception:  # noqa: BLE001
            pass
        self._log_handle = None
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.token = token
        return self.base_url

    def wait_ready(self, *, timeout: float = 60.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                tail = _tail(self.log_path())
                raise ServerStartError(f"Servidor encerrou durante a inicialização (código {self.proc.returncode}).\n{tail}")
            health = get_health(self.base_url, timeout=1.0)
            if health is not None:
                return health
            time.sleep(0.35)
        tail = _tail(self.log_path())
        raise ServerStartError(f"Servidor não respondeu em {int(timeout)}s.\n{tail}")

    def stop_running(self) -> None:
        terminate_process(self.proc)
        self.proc = None
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except Exception:  # noqa: BLE001
                pass
            self._log_handle = None

    def is_alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None


class SingleInstance:
    """Mutex global do Windows; fallback permissivo em outros SOs/testes."""

    def __init__(self, name: str = "Local\\CortesTURBO_Launcher_v1") -> None:
        self.name = name
        self._handle: Any = None
        self._owned = False
        self._kernel32: Any = None

    def acquire(self) -> bool:
        if os.name != "nt":
            return True
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel32.CreateMutexW(None, False, self.name)
            if not handle:
                return True
            ERROR_ALREADY_EXISTS = 183
            if int(ctypes.get_last_error()) == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                return False
            self._handle = handle
            self._kernel32 = kernel32
            self._owned = True
            return True
        except Exception:  # noqa: BLE001
            return True

    def release(self) -> None:
        if os.name == "nt" and self._handle:
            try:
                kernel32 = self._kernel32
                if kernel32 is None:
                    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel32.CloseHandle(ctypes.c_void_p(self._handle))
            except Exception:  # noqa: BLE001
                pass
        self._handle = None
        self._kernel32 = None
        self._owned = False

    def __enter__(self) -> "SingleInstance":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        self.release()


def process_image_path(pid: int) -> Path | None:
    """Retorna o caminho da imagem executável do PID, ou None se indisponível."""
    if pid <= 0:
        return None
    if os.name != "nt":
        try:
            return Path(os.readlink(f"/proc/{int(pid)}/exe")).resolve()
        except OSError:
            return None
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
        kernel32.QueryFullProcessImageNameW.restype = ctypes.c_bool
        kernel32.QueryFullProcessImageNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            size = 32768
            buf = ctypes.create_unicode_buffer(size)
            length = ctypes.c_ulong(size)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(length)):
                return None
            value = buf.value
            return Path(value).resolve() if value else None
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return None


def wait_for_pid_exit(pid: int, timeout: float = 30.0) -> bool:
    if pid <= 0:
        return True
    if os.name == "nt":
        try:
            SYNCHRONIZE = 0x00100000
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
            kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
            if not handle:
                return True
            try:
                result = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
                return result == 0
            finally:
                kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.2)
    return False
