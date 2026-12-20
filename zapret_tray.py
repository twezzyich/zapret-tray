"""
ZapretTray - небольшой GUI и трей-менеджер для сборки zapret (.bat-стратегии).

Что умеет:
  * выбор папки со сборкой и стратегии (.bat) из списка;
  * запуск / остановка (winws.exe) одной кнопкой или из трея;
  * индикатор статуса (иконка в трее меняет цвет);
  * проверка доступности Discord;
  * автозапуск при входе в Windows с правами администратора (через Планировщик задач).

Установка:  pip install pystray pillow
Запуск:     pythonw zapret_tray.py     (права администратора запросятся сами)
Только Windows.
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import pystray
from PIL import Image, ImageDraw

APP = "ZapretTray"
CFG_PATH = Path(os.environ.get("APPDATA", ".")) / APP / "config.json"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
SKIP_PREFIXES = ("service", "check", "update")  # служебные .bat не показываем
DISCORD_URLS = [
    "https://discord.com/api/v9/gateway",
    "https://cdn.discordapp.com/",
]


# ---------- утилиты ----------
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> None:
    params = " ".join(f'"{a}"' for a in sys.argv)
    ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)


def run_hidden(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, creationflags=NO_WINDOW, errors="ignore"
    )


PROC_NAMES = ("winws.exe", "winws2.exe")  # старая и новая версии сборки


def winws_running() -> bool:
    out = run_hidden(["tasklist", "/NH"]).stdout.lower()
    return any(n in out for n in PROC_NAMES)


def load_cfg() -> dict:
    try:
        return json.loads(CFG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"folder": "", "strategy": ""}


def save_cfg(cfg: dict) -> None:
    CFG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CFG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def list_strategies(folder: str) -> list[str]:
    p = Path(folder)
    if not folder or not p.is_dir():
        return []
    return sorted(
        f.name for f in p.glob("*.bat") if not f.name.lower().startswith(SKIP_PREFIXES)
    )


def make_icon(color: str) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill=color, outline="white", width=3)
    d.rectangle((28, 16, 36, 48), fill="white")  # простая буква "I" как метка
    return img


# ---------- автозапуск через Планировщик (нужны права админа без UAC-окна) ----------
def autostart_enabled() -> bool:
    return run_hidden(["schtasks", "/Query", "/TN", APP]).returncode == 0


def set_autostart(enable: bool) -> bool:
    if enable:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        exe = pyw if pyw.exists() else Path(sys.executable)
        script = Path(sys.argv[0]).resolve()
        r = run_hidden([
            "schtasks", "/Create", "/TN", APP, "/TR", f'"{exe}" "{script}"',
            "/SC", "ONLOGON", "/RL", "HIGHEST", "/F",
        ])
    else:
        r = run_hidden(["schtasks", "/Delete", "/TN", APP, "/F"])
    return r.returncode == 0


# ---------- приложение ----------
class ZapretTray:
    def __init__(self) -> None:
        self.cfg = load_cfg()
        self.running = False

        self.root = tk.Tk()
        self.root.title("Zapret Tray")
        self.root.geometry("460x270")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)

        self.folder_var = tk.StringVar(value=self.cfg.get("folder", ""))
        self.strategy_var = tk.StringVar(value=self.cfg.get("strategy", ""))
        self.status_var = tk.StringVar(value="Статус: ...")
        self.check_var = tk.StringVar(value="")
        self.auto_var = tk.BooleanVar(value=autostart_enabled())

        self._build_ui()
        self._refresh_strategies()

        self.icon = pystray.Icon(APP, make_icon("#888888"), "Zapret", self._tray_menu())
        self.icon.run_detached()
        self._poll()

    # --- интерфейс ---
    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 4}
        f = ttk.Frame(self.root)
        f.pack(fill="both", expand=True, padx=6, pady=6)

        ttk.Label(f, text="Папка со сборкой:").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(f, textvariable=self.folder_var, width=38).grid(row=1, column=0, **pad)
        ttk.Button(f, text="Обзор...", command=self.pick_folder).grid(row=1, column=1, **pad)

        ttk.Label(f, text="Стратегия:").grid(row=2, column=0, sticky="w", **pad)
        self.combo = ttk.Combobox(f, textvariable=self.strategy_var, state="readonly", width=35)
        self.combo.grid(row=3, column=0, **pad)
        self.combo.bind("<<ComboboxSelected>>", lambda e: self._save())
        ttk.Button(f, text="Обновить", command=self._refresh_strategies).grid(row=3, column=1, **pad)

        btns = ttk.Frame(f)
        btns.grid(row=4, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(btns, text="Запустить", command=self.start).pack(side="left", padx=2)
        ttk.Button(btns, text="Остановить", command=self.stop).pack(side="left", padx=2)
        ttk.Button(btns, text="Проверить Discord", command=self.check_discord).pack(side="left", padx=2)

        ttk.Checkbutton(
            f, text="Автозапуск при входе в Windows",
            variable=self.auto_var, command=self.toggle_autostart,
        ).grid(row=5, column=0, columnspan=2, sticky="w", **pad)

        ttk.Label(f, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).grid(
            row=6, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(f, textvariable=self.check_var).grid(row=7, column=0, columnspan=2, sticky="w", **pad)

    def _tray_menu(self) -> pystray.Menu:
        def strategy_items():
            for name in list_strategies(self.cfg.get("folder", "")):
                yield pystray.MenuItem(
                    name,
                    lambda icon, item, n=name: self.ui(lambda: self.select_and_start(n)),
                    checked=lambda item, n=name: self.cfg.get("strategy") == n,
                    radio=True,
                )

        return pystray.Menu(
            pystray.MenuItem("Открыть", lambda: self.ui(self.show), default=True),
            pystray.MenuItem(lambda item: "Остановить" if self.running else "Запустить",
                             lambda: self.ui(self.toggle)),
            pystray.MenuItem("Стратегия", pystray.Menu(strategy_items)),
            pystray.MenuItem("Проверить Discord", lambda: self.ui(self.check_discord)),
            pystray.MenuItem("Выход", lambda: self.ui(self.quit)),
        )

    # --- логика ---
    def ui(self, fn) -> None:
        """Безопасно вызвать функцию в потоке Tk (трей работает в другом потоке)."""
        self.root.after(0, fn)

    def _save(self) -> None:
        self.cfg["folder"] = self.folder_var.get()
        self.cfg["strategy"] = self.strategy_var.get()
        save_cfg(self.cfg)

    def pick_folder(self) -> None:
        d = filedialog.askdirectory(title="Папка со сборкой zapret")
        if d:
            self.folder_var.set(d)
            self._save()
            self._refresh_strategies()

    def _refresh_strategies(self) -> None:
        items = list_strategies(self.folder_var.get())
        self.combo["values"] = items
        if self.strategy_var.get() not in items:
            self.strategy_var.set(items[0] if items else "")
        self._save()
        if hasattr(self, "icon"):
            self.icon.update_menu()

    def start(self) -> None:
        folder, bat = self.folder_var.get(), self.strategy_var.get()
        if not (folder and bat and (Path(folder) / bat).is_file()):
            messagebox.showwarning(APP, "Выберите папку со сборкой и стратегию.")
            return
        self._save()
        self.status_var.set("Статус: запускаю...")

        def work():
            self._kill()
            subprocess.Popen(["cmd", "/c", bat], cwd=folder, creationflags=NO_WINDOW)
            time.sleep(2.5)
            self.ui(self._update_status)

        threading.Thread(target=work, daemon=True).start()

    def _kill(self) -> None:
        for n in PROC_NAMES:
            run_hidden(["taskkill", "/IM", n, "/F"])
        run_hidden(["sc", "stop", "WinDivert"])

    def stop(self) -> None:
        threading.Thread(
            target=lambda: (self._kill(), self.ui(self._update_status)), daemon=True
        ).start()

    def toggle(self) -> None:
        self.stop() if self.running else self.start()

    def select_and_start(self, name: str) -> None:
        self.strategy_var.set(name)
        self._save()
        self.start()

    def toggle_autostart(self) -> None:
        if not set_autostart(self.auto_var.get()):
            messagebox.showerror(APP, "Не удалось изменить автозапуск (нужны права администратора).")
            self.auto_var.set(autostart_enabled())

    def check_discord(self) -> None:
        self.check_var.set("Проверяю Discord...")

        def work():
            ok_count = 0
            for url in DISCORD_URLS:
                try:
                    urllib.request.urlopen(url, timeout=6).close()
                    ok_count += 1
                except urllib.error.HTTPError:
                    ok_count += 1  # сервер ответил, значит доступ есть
                except Exception:
                    pass
            if ok_count == len(DISCORD_URLS):
                msg = "Discord: доступен"
            elif ok_count:
                msg = f"Discord: частично ({ok_count}/{len(DISCORD_URLS)}), попробуйте другую стратегию"
            else:
                msg = "Discord: недоступен, попробуйте другую стратегию"
            self.ui(lambda: self.check_var.set(msg))

        threading.Thread(target=work, daemon=True).start()

    def _update_status(self) -> None:
        running = winws_running()
        if running != self.running or not hasattr(self, "_shown"):
            self.running = running
            self._shown = True
            self.icon.icon = make_icon("#2ecc71" if running else "#e74c3c")
            self.icon.update_menu()
        self.status_var.set("Статус: работает" if running else "Статус: остановлен")

    def _poll(self) -> None:
        threading.Thread(target=lambda: self.ui(self._update_status), daemon=True).start()
        self.root.after(4000, self._poll)

    # --- окно ---
    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()

    def hide(self) -> None:
        self.root.withdraw()

    def quit(self) -> None:
        self.icon.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    if os.name != "nt":
        sys.exit("Приложение работает только в Windows.")
    if not is_admin():
        relaunch_as_admin()
        sys.exit(0)
    ZapretTray().run()
