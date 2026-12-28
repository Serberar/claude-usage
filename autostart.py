"""Abrir la app al iniciar sesión. En Linux, un .desktop en ~/.config/autostart; en Windows, un valor en HKCU\\...\\Run (el mismo que crea el
instalador, que también lo borra al desinstalar)."""

import sys
from pathlib import Path

from paths import LINUX, config_dir
from system import write_atomic

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DESKTOP_FILE = config_dir() / "autostart" / "claude-usage.desktop"
LAUNCHER = Path("/usr/bin/claude-usage")  # lo pone el paquete .deb


def autostart_command():
    if LINUX:
        script = Path(__file__).with_name("claude_usage.pyw")
        program = str(LAUNCHER) if LAUNCHER.exists() else f'"{sys.executable}" "{script}"'
        return f"{program} --tray"
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    script = Path(__file__).with_name("claude_usage.pyw")
    return f'"{pythonw}" "{script}" --tray'


def autostart_enabled():
    if LINUX:
        return DESKTOP_FILE.exists()
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, "ClaudeUsage")
        return True
    except OSError:
        return False


def set_autostart(enabled):
    if LINUX:
        if enabled:
            write_atomic(DESKTOP_FILE, "\n".join((
                "[Desktop Entry]", "Type=Application", "Name=Claude Usage",
                f"Exec={autostart_command()}", "Icon=claude-usage", "Terminal=false", "")))
        else:
            DESKTOP_FILE.unlink(missing_ok=True)
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "ClaudeUsage", 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, "ClaudeUsage")
            except FileNotFoundError:
                pass
