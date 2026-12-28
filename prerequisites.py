"""Lo que necesitan la app y los plugins (Claude Code, claude-swap, uv, Node, winget) y cómo
instalarlo si falta."""

import re

from paths import LINUX
from system import StepError, find, refresh_path, run


def run_shell_script(url, log):
    """El instalador oficial para Linux. pipefail: si la descarga falla, que se note."""
    run(["bash", "-c", 'set -o pipefail; curl -fsSL "$1" | bash', "instalar", url], log)


def run_installer_script(url, log):
    if LINUX:
        run_shell_script(url.removesuffix(".ps1") + ".sh", log)
        return
    run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
         f"irm {url} | iex"], log)


def winget_install(package, log):
    ensure("winget", log)
    run(["winget", "install", "-e", "--id", package, "--silent", "--disable-interactivity",
         "--accept-package-agreements", "--accept-source-agreements"], log)


def winget_uninstall(package, log):
    run(["winget", "uninstall", "-e", "--id", package, "--silent",
         "--disable-interactivity"], log)


def node_ok():
    exe = find("node")
    if not exe:
        return False
    try:
        version = run([exe, "--version"])
    except StepError:
        return False
    match = re.search(r"(\d+)", version)
    return bool(match) and int(match.group(1)) >= 22


def install_node(log):
    if LINUX:  # pkexec pide la contraseña en una ventana del escritorio
        run(["pkexec", "apt-get", "install", "-y", "nodejs", "npm"], log)
    else:
        winget_install("OpenJS.NodeJS.LTS", log)


def install_cswap(log):
    ensure("uv", log)
    run(["uv", "tool", "install", "claude-swap"], log)


# clave: (nombre, cómo saber si está, cómo instalarlo; None si no se puede instalar solo)
REQUIREMENTS = {
    "claude": ("Claude Code", lambda: bool(find("claude")),
               lambda log: run_installer_script("https://claude.ai/install.ps1", log)),
    "uv": ("uv", lambda: bool(find("uv")),
           lambda log: run_installer_script("https://astral.sh/uv/install.ps1", log)),
    "winget": ("winget", lambda: bool(find("winget")), None),
    "node": ("Node.js 22 o más nuevo", node_ok, install_node),
    "cswap": ("claude-swap", lambda: bool(find("cswap")), install_cswap),
}


def is_ready(key):
    return REQUIREMENTS[key][1]()


def ensure(key, log):
    """Si falta el requisito, lo descarga e instala."""
    name, check, install = REQUIREMENTS[key]
    if check():
        return
    if install is None:
        raise StepError(f"falta {name} y no se puede instalar automáticamente")
    log(f"Falta {name}: instalándolo…")
    install(log)
    refresh_path()
    if not check():
        raise StepError(f"{name} se instaló pero no aparece; cierra y vuelve a abrir la app")
    log(f"✔ {name} listo")
