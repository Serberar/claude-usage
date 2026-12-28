"""Dónde guarda cada sistema los datos de los programas."""

import os
import sys
from pathlib import Path

LINUX = sys.platform.startswith("linux")


def config_dir(env=os.environ, linux=LINUX):
    """%APPDATA% en Windows; ~/.config (o XDG_CONFIG_HOME) en Linux."""
    if linux:
        return Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(env.get("APPDATA", Path.home()))
