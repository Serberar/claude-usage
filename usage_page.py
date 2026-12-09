"""La pestaña Uso: arriba, cómo se usan las cuentas (automático o qué cuenta va en Claude
Code y en la app de escritorio); debajo, una tarjeta por cuenta con sus dos límites."""

from tkinter import messagebox

import customtkinter as ctk

import state
import usage
from theme import ACCENT, AMBER, BORDER, GREEN, MUTED, ON_ACCENT, TEXT, TRACK, font
from widgets import Meter, Page, button, card, notice, pill, segmented, text

MODE_LABELS = {"auto": "Automático", "manual": "Manual"}
DARK_TEXT = ("#ffffff", "#0e1015")  # sobre el verde claro del tema oscuro


APPS = {"code": "Claude Code", "desktop": "Claude Desktop"}


class UseCard:
    """Cómo se usan las cuentas. Automático: Code y escritorio con la misma cuenta, pasan
    juntos a otra al agotarse; no hace falta elegir nada. Manual: cada cuenta con un selector
    para ponerle Claude Code o Claude Desktop (una puede llevar los dos)."""

    def __init__(self, master, actions):
        self.actions = actions
        self.accounts = []
        self.frame, inner = card(master)
        self.frame.pack(fill="x", pady=(0, 12))
        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x")
        text(head, "Cómo se usan", 15, bold=True).pack(side="left")
        self.mode = segmented(head, list(MODE_LABELS.values()), command=self.change_mode,
                              height=28)
        self.mode.pack(side="right")
        self.manual = ctk.CTkFrame(inner, fg_color="transparent")
        self.rows = []

    # ── datos ──

    def update(self, accounts):
        self.accounts = accounts
        mode = state.mode()
        self.mode.set(MODE_LABELS[mode])
        self.manual.pack_forget()
        if mode != "manual":
            return
        # solo lo que está instalado en este ordenador
        apps = [key for key, installed in (("code", self.actions["code_installed"]()),
                                           ("desktop", self.actions["desktop_installed"]()))
                if installed] or ["code"]  # sin ninguno no hay cuentas que enseñar
        for row in self.rows:
            row.destroy()
        self.rows = [self.account_row(acc, apps) for acc in accounts]
        self.manual.pack(fill="x", pady=(4, 0))

    def account_row(self, acc, apps):
        """Una cuenta: su nombre y un selector con las apps que lleva (se pueden marcar las
        dos). Lo que no se puede usar ahí (sin sesión, agotada) sale apagado."""
        line = ctk.CTkFrame(self.manual, fg_color="transparent")
        line.pack(fill="x", pady=(10, 0))
        name = usage.display_name(acc)
        if usage.needs_login(acc):
            name += " · sin sesión"
        elif usage.exhausted(acc, "sevenDay"):
            name += " · agotada"
        uses = {"code": bool(acc.get("active")), "desktop": bool(acc.get("desktop"))}
        usable = {"code": not usage.needs_login(acc) and not usage.exhausted(acc, "sevenDay"),
                  "desktop": not usage.exhausted(acc, "sevenDay")
                             and bool(acc.get("organizationUuid"))}
        picks = ctk.CTkFrame(line, fg_color="transparent")
        picks.pack(side="right")
        for key in reversed(apps):
            on = uses[key]
            ctk.CTkButton(
                picks, text=APPS[key], height=26, width=96, corner_radius=8,
                font=font(11), fg_color=ACCENT if on else TRACK,
                hover_color=ACCENT if on else BORDER, text_color=ON_ACCENT if on else TEXT,
                text_color_disabled=MUTED,
                state="normal" if on or usable[key] else "disabled",
                command=lambda key=key: self.pick(key, acc),
            ).pack(side="right", padx=(6, 0))
        text(line, name, 13, wrap=True).pack(side="left", fill="x", expand=True)
        return line

    # ── elegir ──

    def change_mode(self, label):
        mode = next(key for key, shown in MODE_LABELS.items() if shown == label)
        state.set_setting("mode", mode)
        self.actions["mode_changed"]()

    def pick(self, key, acc):
        """Pasar esa app a esta cuenta. La que ya la lleva no hace nada: cada app va siempre
        con una cuenta, se cambia eligiendo otra."""
        if key == "code" and not acc.get("active"):
            if self.confirm(f"¿Pasar Claude Code a {usage.display_name(acc)}?",
                            "Las sesiones abiertas siguen, ahora con esa cuenta."):
                self.actions["switch"](acc.get("number"))
        elif key == "desktop" and not acc.get("desktop"):
            if self.confirm(f"¿Pasar la app de escritorio a {usage.display_name(acc)}?",
                            "Se cerrará y se volverá a abrir con esa cuenta. La conversación "
                            "abierta se queda en la cuenta anterior."):
                self.actions["desktop"](acc)

    def confirm(self, question, detail):
        """Se pregunta antes de cambiar: un clic se da sin querer con facilidad."""
        return messagebox.askyesno("Cambiar de cuenta", f"{question}\n\n{detail}",
                                   parent=self.frame)


class AccountCard:
    """Una cuenta: nombre, dónde se está usando (CODE, ESCRITORIO) y sus límites.
    Lo que se enseña lo decide usage.account_view; aquí solo se dibuja."""

    def __init__(self, master, actions):
        """actions: login(acc)."""
        self.frame, inner = card(master)
        self.frame.pack(fill="x", pady=(0, 12))
        self.acc = None
        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x", pady=(0, 12))
        # las etiquetas se colocan antes que el nombre: si no cabe, salta de línea el nombre.
        # Solo se coloca con alguna dentro: un marco vacío ocupa 200x200 y lo descoloca todo
        self.tags = ctk.CTkFrame(head, fg_color="transparent", width=0, height=0)
        self.code_tag = pill(self.tags, "CODE", ACCENT)
        self.desk_tag = pill(self.tags, "ESCRITORIO", GREEN, color=DARK_TEXT)
        self.names = ctk.CTkFrame(head, fg_color="transparent")
        self.names.pack(side="left", fill="x", expand=True)
        self.name = text(self.names, "", 16, bold=True, wrap=True)
        self.name.pack(fill="x")
        self.email = text(self.names, "", 11, MUTED, wrap=True)
        self.meters = {}
        for key, title in usage.LIMITS:
            self.meters[key] = Meter(inner, title)
            self.meters[key].pack(fill="x", pady=(0, 10))
        self.warning = text(inner, "", 11, AMBER, wrap=True)
        self.login = button(inner, "Iniciar sesión", lambda: actions["login"](self.acc),
                            primary=True)

    def update(self, acc):
        self.acc = acc
        view = usage.account_view(acc)
        self.name.configure(text=view["name"])
        if view["email"]:
            self.email.configure(text=view["email"])
            self.email.pack(fill="x")
        else:
            self.email.pack_forget()
        self.code_tag.pack_forget()
        self.desk_tag.pack_forget()
        self.tags.pack_forget()
        if view["active"]:
            self.code_tag.pack(side="left", padx=(6, 0))
        if view["desktop"]:
            self.desk_tag.pack(side="left", padx=(6, 0))
        in_use = view["active"] or view["desktop"]
        if in_use:
            self.tags.pack(side="right", anchor="n", before=self.names)
        self.frame.configure(border_color=ACCENT if in_use else BORDER,
                             border_width=2 if in_use else 1)

        # se quitan y se vuelven a poner en orden: así un límite oculto vuelve a su sitio
        for widget in (*self.meters.values(), self.warning, self.login):
            widget.pack_forget()
        for key, meter in self.meters.items():
            shown = view["meters"][key]
            if not shown["visible"]:
                continue
            meter.pack(fill="x", pady=(0, 10))
            meter.heading.configure(text=shown["title"])
            meter.show(shown["used"])
            meter.show_bar(shown["bar"])
            meter.show_pace(shown["pace"])
            if not shown["value"]:
                meter.value.configure(text="")
            if not shown["left"] or not shown["value"]:
                meter.left.configure(text="")
            meter.note.configure(text=shown["note"])

        self.warning.configure(text=view["warning"])
        if view["warning"]:
            self.warning.pack(fill="x")
        if view["login"]:
            self.login.pack(anchor="w", pady=(8, 0))

    def tick(self):
        """Las cuentas atrás («en 2h 30m») avanzan sin esperar a cswap."""
        for key, meter in self.meters.items():
            meter.note.configure(text=usage.window_note(usage.window(self.acc or {}, key)))

    def destroy(self):
        self.frame.destroy()


class UsagePage(Page):
    """actions: switch(number), desktop(acc), login(acc), code_installed(),
    desktop_installed() y mode_changed()."""

    def __init__(self, master, actions):
        super().__init__(master)
        self.actions = actions
        self.cards = []
        self.best = None
        self.use = UseCard(self.body, actions)
        self.use.frame.pack_forget()  # hasta que haya más de una cuenta
        # en manual, si otra cuenta tiene claramente más margen que la de Claude Code
        self.best_note, self.best_text, _button = notice(
            self.body, "", "Usar en Code",
            lambda: self.best and actions["switch"](self.best.get("number")))

    def show(self, accounts):
        while len(self.cards) < len(accounts):
            self.cards.append(AccountCard(self.body, self.actions))
        while len(self.cards) > len(accounts):
            self.cards.pop().destroy()
        for account_card, acc in zip(self.cards, accounts):
            account_card.update(acc)
        first = self.cards[0].frame if self.cards else None
        self.use.frame.pack_forget()
        if len(accounts) > 1:
            self.use.update(accounts)
            self.use.frame.pack(fill="x", pady=(0, 12), before=first)
        self.best = usage.best_account(accounts) if state.mode() == "manual" else None
        self.best_note.pack_forget()
        if self.best and first:
            self.best_text.configure(
                text=f"{usage.display_name(self.best)} tiene más margen "
                     f"(le queda un {usage.headroom(self.best):.0f} %).")
            self.best_note.pack(fill="x", pady=(0, 12), before=first)

    def tick(self):
        for account_card in self.cards:
            account_card.tick()
