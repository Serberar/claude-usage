"""El icono junto al reloj: el % de la cuenta en uso y un menú para cambiar de cuenta."""

import os
import sys
import threading

from PIL import Image, ImageDraw, ImageFont

import usage
from paths import LINUX
from theme import TRACK, color_for
from windows import pin_tray_icon

try:
    import pystray
except Exception:  # falta algo del sistema: sin icono en la bandeja, la ventana sigue funcionando
    pystray = None


# GNOME (el escritorio de Ubuntu) escribe un texto al lado del icono: ahí va el porcentaje y el
# icono es un medidor. Los demás escritorios no lo enseñan, así que llevan el número dentro.
TEXT_BESIDE = LINUX and any(name in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
                            for name in ("GNOME", "UNITY"))


def gauge_image(used):
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    box = (4, 4, size - 5, size - 5)
    d.arc(box, 0, 360, fill="#6b6b6b", width=12)
    if used:
        d.arc(box, -90, -90 + 360 * min(used, 100) / 100, fill=color_for(used)[1], width=12)
    return img


def tray_label(used):
    return "" if used is None else f"{used:.0f}%"


def tray_image(used):
    if TEXT_BESIDE:
        return gauge_image(used)
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # la barra de tareas es oscura casi siempre: colores del tema oscuro
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=14,
                        fill=TRACK[1] if used is None else color_for(used)[1])
    label = "–" if used is None else f"{used:.0f}"
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf" if LINUX else "segoeuib.ttf", 40 if len(label) < 3 else 30)
    except OSError:
        font = ImageFont.load_default()
    d.text((size / 2, size / 2), label, fill="#111111", font=font, anchor="mm")
    return img


class Tray:
    """app es la ventana: el menú le pide mostrarse, refrescar, cambiar de cuenta y salir."""

    def __init__(self, app):
        self.app = app
        self.accounts = []
        self.update_tag = None
        self.icon = pystray.Icon("ClaudeUsage", tray_image(None), "Claude Usage",
                                 menu=pystray.Menu(self.menu_items))
        if LINUX:
            # run_detached cuenta con que la ventana sea de GTK. Esta es de Tk: sin un bucle
            # propio el icono no llega a salir nunca, y sin dar ningún error.
            threading.Thread(target=self.icon.run, name="bandeja", daemon=True).start()
        else:
            self.icon.run_detached()
        if getattr(sys, "frozen", False):
            # Windows crea la entrada del icono al mostrarlo por primera vez
            threading.Timer(5, pin_tray_icon).start()

    def menu_items(self):
        post = self.app.post
        yield pystray.MenuItem("Mostrar", lambda: post(self.app.show_window), default=True)
        yield pystray.MenuItem("Actualizar", lambda: post(self.app.refresh_usage))
        if self.update_tag:
            yield pystray.MenuItem(f"Instalar versión {self.update_tag}",
                                   lambda: post(self.app.start_update))
        yield pystray.Menu.SEPARATOR
        best = usage.best_account(self.accounts)
        if best:
            number = best.get("number")
            yield pystray.MenuItem(
                f"Usar la de más margen ({usage.display_name(best)})",
                lambda: post(lambda: self.app.switch_to(number)))
        for acc in self.accounts:
            yield self.account_item(acc)
        yield pystray.Menu.SEPARATOR
        yield pystray.MenuItem("Salir", lambda: post(self.app.quit_app))

    def account_item(self, acc):
        """Usar una cuenta. Sin poder usarse (sesión caducada o semanal agotado) sale, pero
        apagada y diciendo por qué."""
        number, view = acc.get("number"), usage.account_view(acc)
        label = f"Usar {view['name']}"
        if usage.needs_login(acc):
            label += " (inicia sesión otra vez)"
        elif usage.exhausted(acc, "sevenDay"):
            label += " (agotada esta semana)"
        return pystray.MenuItem(
            label, lambda: self.app.post(lambda: self.app.switch_to(number)),
            checked=lambda _item: view["active"], radio=True,
            enabled=view["active"] or view["can_switch"])

    def update(self, accounts, shows):
        """shows: qué marca el icono (ver usage.tray_value)."""
        self.accounts = accounts
        active = next((a for a in accounts if a.get("active")), None)
        if active:
            used = usage.tray_value(active, shows)
            self.icon.icon = tray_image(used)
            self.set_label(tray_label(used))
            self.icon.title = usage.tray_tooltip(active)
        self.icon.update_menu()

    def set_label(self, text):
        """El texto junto al icono (solo Linux con AppIndicator)."""
        indicator = getattr(self.icon, "_appindicator", None)
        if not TEXT_BESIDE or indicator is None:
            return
        from gi.repository import GLib
        # GTK solo se toca desde su hilo; None hace que no se repita
        GLib.idle_add(lambda: indicator.set_label(text, "100%") and None)

    def update_available(self, tag):
        self.update_tag = tag
        self.icon.update_menu()
        self.notify(f"Hay una versión nueva: {tag}")

    def notify(self, message):
        try:
            self.icon.notify(message, "Claude Usage")
        except Exception:  # no en todos los Windows salen los avisos
            pass

    def stop(self):
        self.icon.stop()
