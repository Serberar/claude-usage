"""El tamaño correcto en pantallas de alta densidad en Linux. Tk no mira la escala del escritorio y, encima,
las letras sí salen agrandadas: sin esto, la ventana queda enana y el texto cortado."""

import re
import subprocess


def dpi_del_escritorio():
    """Los puntos por pulgada que pide el escritorio (96 es el 100 %, 192 el 200 %)."""
    try:
        recursos = subprocess.run(["xrdb", "-query"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return 96.0
    dpi = re.search(r"^Xft\.dpi:\s*([\d.]+)", recursos, re.M)
    return min(max(float(dpi[1]), 96.0), 480.0) if dpi else 96.0


def ajustar(raiz):
    """Hace que Tk mida las letras como el escritorio y devuelve por cuánto multiplicar los píxeles."""
    dpi = dpi_del_escritorio()
    raiz.tk.call("tk", "scaling", dpi / 72)
    return dpi / 96
