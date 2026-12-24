from __future__ import annotations

import logging
import os
import queue
import threading
from typing import Any, Callable


class SplashUI:
    """Janela tkinter mínima de progresso, com atualização segura entre threads."""

    def __init__(self, version: str) -> None:
        self.root: Any = None
        self._status_var: Any = None
        self._progress: Any = None
        self._indeterminate = False
        self._pending_status: "queue.Queue[tuple[str, float | None]]" = queue.Queue()
        self.enabled = False
        try:
            import tkinter as tk
            from tkinter import ttk

            root = tk.Tk()
            root.title("CortesTURBO")
            root.geometry("500x180+{}+{}".format(120, 120))
            root.resizable(False, False)
            root.configure(bg="#101012")
            try:
                root.attributes("-topmost", True)
            except Exception:  # noqa: BLE001
                pass

            title = tk.Label(
                root,
                text="CORTES TURBO",
                fg="#f5f5f5",
                bg="#101012",
                font=("Segoe UI", 20, "bold"),
            )
            title.pack(anchor="w", padx=24, pady=(22, 2))
            subtitle = tk.Label(
                root,
                text=f"v{version}  •  atualização e motores",
                fg="#ff7a1a",
                bg="#101012",
                font=("Segoe UI", 9),
            )
            subtitle.pack(anchor="w", padx=24)
            self._status_var = tk.StringVar(value="Iniciando...")
            status = tk.Label(
                root,
                textvariable=self._status_var,
                fg="#d0d0d0",
                bg="#101012",
                font=("Segoe UI", 9),
                anchor="w",
                justify="left",
                wraplength=450,
            )
            status.pack(fill="x", padx=24, pady=(18, 10))
            style = ttk.Style(root)
            try:
                style.theme_use("clam")
            except Exception:  # noqa: BLE001
                pass
            style.configure("Cortes.Horizontal.TProgressbar", troughcolor="#242428", background="#ff7a1a", bordercolor="#242428")
            self._progress = ttk.Progressbar(root, style="Cortes.Horizontal.TProgressbar", orient="horizontal", mode="determinate", maximum=1000)
            self._progress.pack(fill="x", padx=24)
            self.root = root
            self.enabled = True
            root.protocol("WM_DELETE_WINDOW", lambda: None)
        except Exception:  # noqa: BLE001
            self.root = None
            self.enabled = False

    def _apply_status(self, text: str, fraction: float | None) -> None:
        if not self.enabled or self.root is None:
            return
        try:
            self._status_var.set(text)
            if fraction is None:
                if not self._indeterminate:
                    self._indeterminate = True
                    self._progress.configure(mode="indeterminate")
                    self._progress.start(12)
            else:
                if self._indeterminate:
                    self._indeterminate = False
                    self._progress.stop()
                    self._progress.configure(mode="determinate")
                value = max(0.0, min(1.0, float(fraction)))
                self._progress["value"] = int(value * 1000)
            self.root.update_idletasks()
        except Exception:  # noqa: BLE001
            pass

    def set_status(self, text: str, fraction: float | None = None) -> None:
        """Chamável de qualquer thread; a UI aplica no pump() da thread principal."""
        if not self.enabled:
            return
        try:
            self._pending_status.put_nowait((str(text), fraction))
        except Exception:  # noqa: BLE001
            pass

    def pump(self, max_items: int = 50) -> None:
        if not self.enabled or self.root is None:
            return
        latest: tuple[str, float | None] | None = None
        for _ in range(max_items):
            try:
                latest = self._pending_status.get_nowait()
            except queue.Empty:
                break
            except Exception:  # noqa: BLE001
                break
        if latest is not None:
            self._apply_status(latest[0], latest[1])

    def close(self) -> None:
        if not self.enabled or self.root is None:
            return
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass
        self.root = None
        self.enabled = False


def show_error(message: str, logger: logging.Logger | None = None) -> None:
    if logger:
        logger.error(message)
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        messagebox.showerror("CortesTURBO", message)
        root.destroy()
    except Exception:  # noqa: BLE001
        try:
            print(message)
        except Exception:  # noqa: BLE001
            pass


def show_info(message: str) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        messagebox.showinfo("CortesTURBO", message)
        root.destroy()
    except Exception:  # noqa: BLE001
        try:
            print(message)
        except Exception:  # noqa: BLE001
            pass


def ask_yes_no(message: str) -> bool:
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        answer = bool(messagebox.askyesno("CortesTURBO", message))
        root.destroy()
        return answer
    except Exception:  # noqa: BLE001
        return False


class TrayController:
    def __init__(self, handlers: dict[str, Callable[[], None]], logger: logging.Logger | None = None) -> None:
        self.handlers = handlers
        self.log = logger or logging.getLogger("cortes.launcher")
        self._icon: Any = None

    def _make_image(self) -> Any:
        from PIL import Image, ImageDraw

        img = Image.new("RGBA", (64, 64), (16, 16, 18, 255))
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle((6, 6, 58, 58), radius=12, fill=(255, 122, 26, 255))
        draw.polygon([(22, 17), (22, 47), (47, 32)], fill=(16, 16, 18, 255))
        return img

    def _wrap(self, name: str) -> Callable[..., None]:
        def callback(icon: Any = None, item: Any = None) -> None:
            handler = self.handlers.get(name)
            if handler is None:
                return
            try:
                handler()
            except Exception as e:  # noqa: BLE001
                self.log.exception("Erro na ação da bandeja %s: %s", name, e)
        return callback

    def run(self) -> bool:
        try:
            import pystray

            menu = pystray.Menu(
                pystray.MenuItem("Abrir interface", self._wrap("open"), default=True),
                pystray.MenuItem("Verificar atualizações", self._wrap("check_updates")),
                pystray.MenuItem("Abrir pasta de dados", self._wrap("open_data")),
                pystray.MenuItem("Abrir logs", self._wrap("open_logs")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Sair", self._wrap("quit")),
            )
            icon = pystray.Icon("CortesTURBO", self._make_image(), "CortesTURBO", menu)
            self._icon = icon
            icon.run()
            return True
        except Exception as e:  # noqa: BLE001
            self.log.warning("Bandeja indisponível: %s", e)
            return False

    def notify(self, message: str, title: str = "CortesTURBO") -> None:
        icon = self._icon
        if icon is None:
            return
        try:
            icon.notify(message, title)
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        icon = self._icon
        if icon is not None:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                pass
