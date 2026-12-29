"""Comprueba lo delicado: lo que escribe en tus archivos, el estado guardado, los plugins,
qué se enseña del consumo y la descarga de versiones nuevas.

Se ejecuta con: python tests.py
"""

import hashlib
import io
import json
import logging
import os
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import accounts
import applog
import autostart
import catalog
import claude_session
import desktop
import escala
import paths
import plugins
import prerequisites
import state
import system
import tray
import updater
import usage
import windows

NOW = datetime(2026, 10, 24, 12, 0, tzinfo=timezone.utc)


def as_windows(fn):
    """La prueba es de la versión de Windows, se pase donde se pase."""
    import functools

    @functools.wraps(fn)
    def test(*args):
        with mock.patch.object(updater, "LINUX", False):
            fn(*args)
    test.takes_tmp = bool(fn.__code__.co_argcount)
    return test


def iso(dt):
    return dt.isoformat()


def test_versions():
    # 1.10 es más nueva que 1.9 (no se comparan como texto)
    assert updater.version_tuple("v1.10.0") > updater.version_tuple("v1.9.0")
    assert updater.version_tuple("v1.1.2") > updater.version_tuple("1.1.1")
    assert not updater.version_tuple("v1.1.2") > updater.version_tuple("v1.1.2")


def test_write_atomic(tmp):
    target = tmp / "sub" / "a.txt"
    system.write_atomic(target, "uno\r\ndos\r\n")
    assert target.read_bytes() == b"uno\r\ndos\r\n"  # los saltos de línea, tal cual
    system.write_atomic(target, "otro")
    assert target.read_text(encoding="utf-8") == "otro"
    assert [p.name for p in target.parent.iterdir()] == ["a.txt"]  # sin temporales sueltos


def test_state(tmp):
    state.STATE_FILE = tmp / "state.json"
    state.save_state(a=1)
    state.save_state(b=2)
    assert state.load_state() == {"a": 1, "b": 2}
    # roto: se aparta (no se pierde) y la app sigue con lo que hay
    state.STATE_FILE.write_text("{a medias", encoding="utf-8")
    assert state.load_state() == {}
    assert (tmp / "state.json.roto").read_text(encoding="utf-8") == "{a medias"


def test_claude_md_rules(tmp):
    # activar y desactivar las reglas no toca el resto, ni los saltos de línea de Windows,
    # ni las líneas que no son UTF-8
    plugins.CLAUDE_DIR = tmp
    claude_md = tmp / "CLAUDE.md"
    original = "# Mis reglas\r\nHabla en espa\xf1ol\r\n@RTK.md\r\n".encode("latin-1")
    claude_md.write_bytes(original)
    rules = plugins.ClaudeMdRules("https://example.invalid", "reglas.md", name="x",
                                  description="", pros="", cons="")
    rules.file.write_text("regla", encoding="utf-8")
    rules.set_enabled(True, print)
    assert rules.status({}) == "enabled"
    rules.set_enabled(True, print)  # dos veces no la duplica
    assert claude_md.read_bytes().count(b"@reglas.md") == 1
    rules.set_enabled(False, print)
    assert rules.status({}) == "disabled"
    assert claude_md.read_bytes() == original


def test_custom_plugins(tmp):
    # se guardan, salen tras el catálogo y se reconocen ya instalados por nombre Y
    # repositorio: otro "cosa" de otro repositorio no es el nuestro
    state.STATE_FILE = tmp / "state.json"
    catalog.save_custom_plugin({"repo": "alguien/cosa", "plugin": "cosa", "name": "Cosa",
                                "saving": 0.05, "quality": "empeora"})
    custom = catalog.all_tools()[-1]
    assert custom.custom and custom.name == "Cosa" and custom.quality == "empeora"
    assert len(catalog.all_tools()) == len(catalog.TOOLS) + 1
    other = {"cosa@otro": {"enabled": True, "repo": "otra-persona/cosa"}}
    assert custom.status(other) == "missing"
    ours = {"cosa@su-marketplace": {"enabled": False, "repo": "Alguien/Cosa"}}
    assert custom.status(ours) == "disabled"
    assert custom.plugin_id == "cosa@su-marketplace"  # para desinstalarlo o activarlo
    catalog.save_custom_plugin(dict(catalog.custom_plugins()[0], name="Cosa 2"), replaces="Cosa")
    assert [p["name"] for p in catalog.custom_plugins()] == ["Cosa 2"]
    catalog.remove_custom_plugin("Cosa 2")
    assert catalog.custom_plugins() == []


def test_detected_plugins(tmp):
    # lo instalado por fuera sale como uno más; lo del catálogo no se repite
    state.STATE_FILE = tmp / "state.json"
    tools = catalog.all_tools()
    installed = {"token-diet@token-diet": {"enabled": True, "repo": "Serberar/token-diet"},
                 "caveman@caveman": {"enabled": False, "repo": None},
                 "token-diet@otro": {"enabled": True, "repo": "x/token-diet"}}
    for tool in tools:
        tool.status(installed)
    found = catalog.detected_plugins(installed, tools)
    assert [t.name for t in found] == ["caveman", "token-diet@otro"]  # sin chocar de nombre
    assert all(t.detected for t in found) and found[0].status(installed) == "disabled"


def test_plugin_edits(tmp):
    # una ficha del catálogo cambiada se aplica sin tocar el catálogo y se puede deshacer
    state.STATE_FILE = tmp / "state.json"
    original = catalog.TOOLS[0]
    catalog.save_plugin_edit(original.name, {"description": "mía", "pros": "", "cons": "",
                                             "saving": None, "quality": "empeora"})
    edited = catalog.all_tools()[0]
    assert edited.edited and edited.description == "mía" and edited.quality == "empeora"
    assert not original.edited and original.description != "mía"
    catalog.save_plugin_edit(original.name, None)
    assert not catalog.all_tools()[0].edited


def test_plugin_form():
    base = {"description": "d", "pros": "", "cons": "", "quality": "sin_probar"}
    item = catalog.plugin_from_form(dict(base, repo="JuliusBrussee/caveman", plugin="",
                                         name=""), "8,5 %", set(), custom=True)
    assert item["plugin"] == "caveman" and item["name"] == "caveman" and item["saving"] == 0.085
    assert catalog.plugin_from_form(base, "", set(), custom=False)["saving"] is None
    # un rango se guarda como rango, se escribe igual y la barra cuenta su punto medio
    ranged = catalog.plugin_from_form(base, "45-53 %", set(), custom=False)["saving"]
    assert ranged == [0.45, 0.53] and plugins.saving_text(ranged) == "45-53"
    assert plugins.saving_text(0.085) == "8,5" and plugins.saving_text(None) == ""
    tool = plugins.Tool("x", "", "", "", saving=ranged)
    assert abs(plugins.estimated_spend([tool]) - 0.51) < 1e-9
    for repo, plugin, saving, taken in (("sin-barra", "", "", set()),
                                        ("a/b", "--scope", "", set()),  # parecería una opción
                                        ("a/b", "", "150", set()),
                                        ("a/b", "", "53-45", set()),
                                        ("a/b", "", "1-2-3", set()),
                                        ("a/b", "", "mucho", set()),
                                        ("a/b", "", "", {"b"})):
        try:
            catalog.plugin_from_form(dict(base, repo=repo, plugin=plugin, name=""), saving,
                                     taken, custom=True)
        except ValueError:
            continue
        raise AssertionError(f"debía rechazar {repo} {plugin} {saving} {taken}")


def test_catalog_version(tmp):
    market = tmp / "market"
    (market / ".claude-plugin").mkdir(parents=True)
    (market / "sub" / ".claude-plugin").mkdir(parents=True)
    (market / "sub" / ".claude-plugin" / "plugin.json").write_text('{"version": "2.0"}')
    (market / ".claude-plugin" / "marketplace.json").write_text(json.dumps({"plugins": [
        {"name": "fija", "version": "1.0"},
        {"name": "npm", "source": {"source": "npm", "version": "3.0"}},
        {"name": "carpeta", "source": "./sub"},
    ]}))
    assert plugins.catalog_version(market, "fija") == "1.0"
    assert plugins.catalog_version(market, "npm") == "3.0"
    assert plugins.catalog_version(market, "carpeta") == "2.0"
    assert plugins.catalog_version(market, "no-existe") is None
    assert plugins.catalog_version(tmp / "sin-catalogo", "fija") is None


def test_usage_view():
    week = {"pct": 40.0, "resetsAt": iso(NOW + timedelta(days=3))}
    acc = {"email": "a@b.c", "active": True,
           "usage": {"fiveHour": {"pct": 100.0, "resetsAt": iso(NOW + timedelta(hours=1))},
                     "sevenDay": week}}
    view = usage.account_view(acc)
    five = view["meters"]["fiveHour"]
    assert view["name"] == "a@b.c" and view["email"] is None  # sin alias ya es el nombre
    assert five["title"] == "Límite de 5 horas agotado" and not five["left"] and five["bar"]
    assert view["active"] and not view["can_switch"]

    # semanal agotado: no se puede usar, solo se dice cuándo se recarga
    out = {"email": "x@y.z", "alias": "trabajo",
           "usage": {"fiveHour": {"pct": 0.0}, "sevenDay": {"pct": 100.0}}}
    view = usage.account_view(out)
    assert view["name"] == "trabajo" and view["email"] == "x@y.z"
    assert not view["meters"]["fiveHour"]["visible"]
    week_view = view["meters"]["sevenDay"]
    assert week_view["title"] == "Límite semanal agotado" and not week_view["bar"]
    assert not view["can_switch"]

    # sin datos de un límite (la API puede no darlo): no rompe nada
    view = usage.account_view({"email": "q", "usage": {"fiveHour": {"pct": None}}})
    assert view["meters"]["fiveHour"]["used"] is None and view["can_switch"]


def test_tray_value():
    # con el semanal agotado el icono no puede decir 0 en verde
    assert usage.tray_value({"usage": {"fiveHour": {"pct": 0}, "sevenDay": {"pct": 100}}}) == 100
    assert usage.tray_value({"usage": {"fiveHour": {"pct": 30}, "sevenDay": {"pct": 50}}}) == 30
    assert usage.tray_value({"usage": {}}) is None


def acc_with(number, five, week, active=False, email=None):
    return {"number": number, "email": email or f"c{number}@x", "active": active,
            "usage": {"fiveHour": {"pct": five}, "sevenDay": {"pct": week}}}


def test_tray_shows():
    acc = acc_with(1, 30, 60)
    assert usage.tray_value(acc, "five") == 30
    assert usage.tray_value(acc, "week") == 60
    assert usage.tray_value(acc, "worst") == 60


def test_best_account():
    # la de más margen, solo si es otra y le saca al menos 10 puntos
    accounts = [acc_with(1, 80, 20, active=True), acc_with(2, 10, 30), acc_with(3, 0, 100)]
    assert usage.best_account(accounts)["number"] == 2
    accounts[0] = acc_with(1, 25, 20, active=True)  # 75 de margen contra 70: no compensa
    assert usage.best_account(accounts) is None
    assert usage.best_account([acc_with(1, 0, 100, active=True), acc_with(2, 0, 100)]) is None


def test_alerts():
    before = [acc_with(1, 85, 20, active=True), acc_with(2, 0, 100)]
    after = [acc_with(1, 92, 21, active=True), acc_with(2, 0, 3)]
    messages = usage.alerts(before, after)
    assert messages == ["c1@x lleva un 92 % del límite de 5 horas", "c2@x vuelve a estar disponible"]
    assert usage.alerts(after, after) == []  # sin cambios, sin avisos repetidos
    assert usage.alerts([], after) == []      # la primera lectura no avisa de nada
    assert usage.alerts(before, [acc_with(1, 100, 20, active=True)]) == [
        "c1@x ha agotado el límite de 5 horas"]


def test_settings(tmp):
    state.STATE_FILE = tmp / "state.json"
    assert state.setting("auto_threshold") == 90  # sin tocar: el valor por defecto
    state.set_setting("auto_threshold", 80)
    state.save_state(otra="cosa")  # guardar otra cosa no borra las opciones
    assert state.setting("auto_threshold") == 80 and state.load_state()["otra"] == "cosa"


def test_forget_past_windows():
    # un límite cuya recarga ya pasó sale recargado aunque cswap aún no haya vuelto a preguntar
    accounts = [{"usage": {"fiveHour": {"pct": 100.0, "resetsAt": iso(NOW - timedelta(hours=2))},
                           "sevenDay": {"pct": 40.0, "resetsAt": iso(NOW + timedelta(days=6))}}}]
    usage.forget_past_windows(accounts, NOW)
    assert accounts[0]["usage"]["fiveHour"] == {"pct": 0.0, "reloaded": True}
    assert accounts[0]["usage"]["sevenDay"]["pct"] == 40.0
    assert usage.window_note(accounts[0]["usage"]["fiveHour"]) == usage.RELOADED_NOTE


@as_windows
def test_download_update(tmp):
    # solo se acepta el .exe publicado: con otra huella se borra y no se instala
    body = b"MZ" + b"x" * 100
    real_request, real_executable = updater.github_request, sys.executable
    updater.github_request = lambda url, timeout: io.BytesIO(body)
    sys.executable = str(tmp / "ClaudeUsage.exe")
    try:
        good = {"assets": [{"name": "ClaudeUsage.exe", "browser_download_url": "u",
                            "digest": "sha256:" + hashlib.sha256(body).hexdigest()}]}
        assert updater.download_update(good).read_bytes() == body
        bad = {"assets": [dict(good["assets"][0], digest="sha256:" + "0" * 64)]}
        try:
            updater.download_update(bad)
            raise AssertionError("aceptó un .exe con otra huella")
        except RuntimeError:
            pass
        assert not (tmp / "ClaudeUsage.new.exe").exists()
        # sin huella publicada no se ofrece instalarla
        assert updater.exe_asset({"assets": [{"name": "ClaudeUsage.exe"}]}) is None
    finally:
        updater.github_request, sys.executable = real_request, real_executable


@as_windows
def test_desktop_usage():
    org1, org2 = "org-1", "org-2"
    t = NOW - timedelta(minutes=5)
    latest = {org1: {"t": t.timestamp() * 1000, "org": org1, "u": {"fh": 40, "sd": 70}}}
    old_reset = iso(NOW + timedelta(days=2))
    accs = [
        # sesión de Claude Code caducada: cswap no sabe el consumo, la app de escritorio sí
        {"number": 1, "organizationUuid": org1, "usageStatus": "relogin_required",
         "usage": None, "lastGoodUsage": {"sevenDay": {"pct": 10, "resetsAt": old_reset},
                                           "fiveHour": {"pct": 99, "resetsAt": iso(t - timedelta(hours=1))}}},
        {"number": 2, "organizationUuid": org2, "active": True, "usageStatus": "ok",
         "usage": {"fiveHour": {"pct": 5}}},
    ]
    usage.add_desktop(accs, latest, org1)
    assert accs[0]["desktop"] and not accs[1]["desktop"]
    assert usage.used(accs[0], "fiveHour") == 40 and usage.used(accs[0], "sevenDay") == 70
    assert accs[0]["usage"]["sevenDay"]["resetsAt"] == old_reset   # la recarga posterior vale
    assert "resetsAt" not in accs[0]["usage"]["fiveHour"]          # la de antes del dato, no
    assert "app de escritorio" in usage.window_note(accs[0]["usage"]["fiveHour"])
    assert usage.used(accs[1], "fiveHour") == 5                     # sin dato del escritorio
    # el escritorio apunta que se agotó después de la última lectura de cswap: manda él
    fresh = {"number": 3, "organizationUuid": org1, "usageStatus": "ok",
             "usageFetchedAt": iso(t - timedelta(minutes=8)),
             "usage": {"fiveHour": {"pct": 93, "resetsAt": iso(NOW + timedelta(hours=1))}}}
    newer = dict(fresh, usageFetchedAt=iso(t + timedelta(minutes=1)),
                 usage={"fiveHour": {"pct": 93}})
    usage.add_desktop([fresh, newer], latest, org1)
    assert usage.used(fresh, "fiveHour") == 40 and fresh["usage"]["fiveHour"]["resetsAt"]
    assert usage.used(newer, "fiveHour") == 93                      # el de cswap es más nuevo
    view = usage.account_view(accs[0])
    assert view["login"] and not view["can_switch"] and view["desktop"]
    assert "caducó" in view["warning"]
    assert usage.best_account(accs) is None  # no propone una cuenta que no se puede usar


def test_login_expires_soon():
    soon = {"usageStatus": "ok", "loginExpiresAt": iso(NOW + timedelta(days=1))}
    later = {"usageStatus": "ok", "loginExpiresAt": iso(NOW + timedelta(days=20))}
    assert usage.login_expires_soon(soon, NOW) and not usage.login_expires_soon(later, NOW)
    assert usage.account_view(soon, NOW)["login"]
    assert not usage.account_view(later, NOW)["login"]
    before = [{"number": 1, "usageStatus": "ok"}]
    after = [{"number": 1, "usageStatus": "relogin_required"}]
    assert any("caducó" in m for m in usage.alerts(before, after))
    soon_now = [{"number": 1, "usageStatus": "ok",
                 "loginExpiresAt": iso(datetime.now(timezone.utc) + timedelta(days=1))}]
    assert any("caduca" in m for m in usage.alerts(before, soon_now))
    assert not usage.alerts(soon_now, soon_now)                     # solo una vez


def test_desktop_target():
    def acc(org, five, desk=False, active=False):
        return {"organizationUuid": org, "desktop": desk, "active": active,
                "usage": {"fiveHour": {"pct": five}}}
    full, free, other = acc("a", 100, True), acc("b", 20), acc("c", 50)
    assert usage.desktop_target([full, free, other], lambda org: True) == (free, None)
    assert usage.desktop_target([full, free, other], lambda org: org == "c") == (other, None)
    # en automático van juntas: a la de Claude Code aunque otra tenga más margen
    code = acc("c", 50, active=True)
    assert usage.desktop_target([full, free, code], lambda org: True) == (code, None)
    target, warning = usage.desktop_target([full, free], lambda org: False)  # sin sesión
    assert target is None and "Manual" in warning
    assert usage.desktop_target([acc("a", 50, True), free], lambda org: True) == (None, None)
    assert usage.desktop_target([full, acc("b", 100)], lambda org: True) == (None, None)


def test_mode(tmp):
    state.STATE_FILE = tmp / "state.json"
    assert state.mode() == "manual"
    state.set_setting("auto_switch", True)  # de una versión anterior
    assert state.mode() == "auto"
    state.set_setting("mode", "manual")     # lo elegido manda
    assert state.mode() == "manual"

@as_windows
def test_desktop_profiles(tmp):
    data, profiles = tmp / "Claude", tmp / "perfiles"
    (data / "Network").mkdir(parents=True)
    (data / "Network" / "Cookies").write_text("cuenta1")
    (data / "IndexedDB").mkdir()
    (data / "config.json").write_text(json.dumps(
        {"locale": "es-ES", "oauth:tokenCache": "t1", "lastKnownAccountUuid": "u1"}))
    desktop.save_profile("org-1", data, profiles)
    assert desktop.has_profile("org-1", profiles) and not desktop.has_profile("org-2", profiles)
    # a una cuenta sin sesión guardada: se queda sin sesión, pero los ajustes siguen
    assert not desktop.restore_profile("org-2", data, profiles)
    config = json.loads((data / "config.json").read_text())
    assert config == {"locale": "es-ES"} and not (data / "Network").exists()
    # la otra cuenta inicia sesión, se guarda y se vuelve a la primera
    (data / "Network").mkdir()
    (data / "Network" / "Cookies").write_text("cuenta2")
    config["oauth:tokenCache"] = "t2"
    (data / "config.json").write_text(json.dumps(config))
    desktop.save_profile("org-2", data, profiles)
    assert desktop.restore_profile("org-1", data, profiles)
    assert (data / "Network" / "Cookies").read_text() == "cuenta1"
    config = json.loads((data / "config.json").read_text())
    assert config["oauth:tokenCache"] == "t1" and config["locale"] == "es-ES"
    assert desktop.restore_profile("org-2", data, profiles)
    assert (data / "Network" / "Cookies").read_text() == "cuenta2"
    # al guardar otra vez no quedan carpetas a medias
    desktop.save_profile("org-2", data, profiles)
    assert sorted(p.name for p in profiles.iterdir()) == ["org-1", "org-2"]


def test_desktop_current_org(tmp):
    data = tmp / "Claude"
    data.mkdir()
    (data / "plan-usage-history.json").write_text(json.dumps({"samples": [
        {"t": 1000, "org": "a", "u": {"fh": 1}}, {"t": 3000, "org": "b", "u": {"fh": 2}},
        {"t": 2000, "org": "a", "u": {"fh": 3}}]}))
    assert desktop.latest_samples(desktop.usage_samples(data))["a"]["t"] == 2000
    assert desktop.current_org(data, log=data / 'main.log', switched={}) == "b"
    # entrar en otra organización después cuenta, y que la cambiemos nosotros también
    (data / "config.json").write_text(json.dumps(
        {desktop.ALLOWLIST + "c": "1970-01-01T00:00:04Z"}))
    assert desktop.current_org(data, log=data / 'main.log', switched={}) == "c"
    assert desktop.current_org(data, log=data / 'main.log', switched={"org": "d", "at": 5}) == "d"
    # tras cambiarla nosotros, entra con otra cuenta (su lista de plugins es posterior)
    import os
    plugins = data / "plugin-list" / "cuenta" / "e" / "plugins.json"
    plugins.parent.mkdir(parents=True)
    plugins.write_text("[]")
    os.utime(plugins, (6, 6))
    assert desktop.current_org(data, log=data / 'main.log', switched={"org": "d", "at": 5}) == "e"
    # lo que más manda: el registro de la app dice en qué organización entró y cuándo
    (data / "main.log").write_text(
        "2026-11-19 17:03:09 [info] otra cosa\n"
        "2026-11-19 17:03:10 [info] [LocalSessionManager] Org changed from null to "
        "29a13ee8-a3bd-4fb9-9a8b-ca6eaa505ec2, reinitializing sessions\n", encoding="utf-8")
    assert desktop.current_org(data, log=data / "main.log",
                               switched={"org": "d", "at": 5}) == "29a13ee8-a3bd-4fb9-9a8b-ca6eaa505ec2"


def test_desktop_near_limit():
    def acc(five, desk=True):
        return {"number": 1, "desktop": desk, "usage": {"fiveHour": {"pct": five}}}
    assert usage.desktop_near_limit([acc(85)], [acc(91)])["number"] == 1
    assert usage.desktop_near_limit([acc(91)], [acc(93)]) is None       # solo al cruzar
    assert usage.desktop_near_limit([acc(85)], [acc(100)]) is None      # ya es tarde
    assert usage.desktop_near_limit([acc(85, False)], [acc(91, False)]) is None


def test_relay(tmp):
    import relay_mcp
    out = io.BytesIO()
    pct = {"value": 50}
    server = relay_mcp.Server(out, tmp, pct=lambda: pct["value"])
    reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-03-26"}})
    assert reply["result"]["protocolVersion"] == "2025-03-26"
    assert reply["result"]["capabilities"]["tools"]["listChanged"]
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    # por debajo del 90 %: Claude solo guarda si se lo piden, y no se avisa de nada
    listed = server.handle({"id": 2, "method": "tools/list"})["result"]["tools"]
    assert [t["name"] for t in listed] == ["guardar_relevo", "leer_relevo"]
    assert "No la llames por tu cuenta" in listed[0]["description"]
    assert not server.check() and out.getvalue() == b""
    # al cruzar el 90 %: un aviso (uno solo) y la lista nueva le dice que guarde solo
    pct["value"] = 93
    assert server.check() and not server.check()
    assert b"notifications/tools/list_changed" in out.getvalue()
    listed = server.handle({"id": 3, "method": "tools/list"})["result"]["tools"]
    assert "93 %" in listed[0]["description"] and "sin que el usuario" in listed[0]["description"]
    pct["value"] = 0  # recargada: vuelve a avisar para dejar de gastar
    assert server.check()
    # de dónde sale el %: lo que apunta Claude Usage, mientras sea reciente
    relay_mcp.write_status(50, tmp, now=1000)
    assert relay_mcp.desktop_pct(tmp, now=1060) == 50
    text, error = relay_mcp.call_tool("leer_relevo", {}, tmp)
    assert not error and "No hay" in text
    assert relay_mcp.call_tool("guardar_relevo", {"resumen": " "}, tmp)[1]
    for i in range(relay_mcp.KEEP + 3):
        relay_mcp.save_relay(f"paso {i}", "prueba", tmp, NOW + timedelta(seconds=i))
    text, error = relay_mcp.call_tool("leer_relevo", {}, tmp)
    assert not error and f"paso {relay_mcp.KEEP + 2}" in text and "Relevo: prueba" in text
    assert len(list((tmp / "anteriores").glob("*.md"))) == relay_mcp.KEEP
    # darlo de alta sin tocar lo demás de la configuración, y quitarlo
    config = tmp / "claude_desktop_config.json"
    config.write_text(json.dumps({"preferences": {"a": 1}}))
    relay_mcp.set_installed(True, config, {"command": "x", "args": []})
    assert relay_mcp.installed(config)
    assert json.loads(config.read_text())["preferences"] == {"a": 1}
    relay_mcp.set_installed(False, config)
    assert json.loads(config.read_text()) == {"preferences": {"a": 1}}
    config.write_text("{roto")
    try:
        relay_mcp.set_installed(True, config)
        raise AssertionError("pisó una configuración rota")
    except OSError:
        pass


def test_list_accounts_format():
    import accounts
    real = accounts.cswap
    try:
        accounts.cswap = lambda *a, **k: json.dumps(
            {"schemaVersion": 1, "accounts": [{"number": 1}, "basura"]})
        assert accounts.list_accounts() == [{"number": 1}] and not accounts.schema_too_new()
        accounts.cswap = lambda *a, **k: json.dumps({"schemaVersion": 2, "accounts": []})
        assert accounts.list_accounts() == [] and accounts.schema_too_new()
        for broken in ("no es json", "[1, 2]", json.dumps({"accounts": "x"})):
            accounts.cswap = lambda *a, b=broken, **k: b
            try:
                accounts.list_accounts()
                raise AssertionError(f"aceptó {broken!r}")
            except accounts.StepError:
                pass
    finally:
        accounts.cswap = real


def test_cannot_switch_to_dead_login():
    dead = {"number": 1, "usageStatus": "relogin_required", "usage": None}
    full = {"number": 2, "usage": {"sevenDay": {"pct": 100}}}
    ok = {"number": 3, "usage": {"fiveHour": {"pct": 10}}}
    assert not usage.account_view(dead)["can_switch"]
    assert not usage.account_view(full)["can_switch"]
    assert usage.account_view(ok)["can_switch"]



def test_wrong_browser_account():
    import accounts
    text = accounts.wrong_browser_account("b@x.com", "a@x.com")
    assert "b@x.com" in text and "a@x.com" in text and "ventana privada" in text
    assert "no se terminó" in accounts.wrong_browser_account(None, "a@x.com")


FAKE_LOGIN = """
import sys
print("Opening browser to sign in...")
print("If the browser didn't open, visit: https://claude.com/cai/oauth/authorize?code=true&state=x")
print("Paste code here if prompted > ", end="", flush=True)
code = sys.stdin.readline().strip()
if code == "bueno#estado":
    print("Login successful")
    sys.exit(0)
print("Login failed: Request failed with status code 400")
sys.exit(1)
"""


def test_login_with_code(tmp):
    import accounts
    fake = tmp / "fake_login.py"
    fake.write_text(FAKE_LOGIN, encoding="utf-8")
    args = [sys.executable, str(fake)]
    seen = {}

    def ask(code):
        def ask_code(url, finished):
            seen["url"] = url
            return code
        return ask_code
    accounts.wait_login(args, ask("bueno#estado"))  # el código bueno: sin error
    assert seen["url"] == "https://claude.com/cai/oauth/authorize?code=true&state=x"
    for code, expected in (("malo", "el código no vale"), (None, "cancelado")):
        try:
            accounts.wait_login(args, ask(code))
            raise AssertionError(f"aceptó {code!r}")
        except accounts.StepError as exc:
            assert expected in str(exc), exc

def test_live_account():
    # lo que pasó el 20-11-2026: cswap (por ~/.claude.json) decía 1, el token era de 2
    accs = [acc_with(1, 29, 54, active=True), acc_with(2, 99, 94)]
    assert usage.apply_live(accs, "C2@x") is None
    assert [a["active"] for a in accs] == [False, True]  # en uso, la que gasta
    assert [a["cswapActive"] for a in accs] == [True, False]
    assert usage.code_repair(accs, "c1@x")["number"] == 1  # vuelve a la elegida
    assert usage.code_repair(accs, None)["number"] == 1    # sin elegida, a la de cswap
    # el token es de la elegida pero ~/.claude.json no: se arregla cswap (misma cuenta)
    assert usage.code_repair(accs, "c2@x")["number"] == 2
    # cambiada fuera de la app (cswap a mano, /login): token y config de acuerdo, se respeta
    accs = [acc_with(1, 29, 54), acc_with(2, 10, 20, active=True)]
    usage.apply_live(accs, "c2@x")
    assert usage.code_repair(accs, "c1@x") is None
    # sin poder leer el token no se toca nada
    accs = [acc_with(1, 29, 54, active=True), acc_with(2, 10, 20)]
    assert usage.apply_live(accs, None) is None
    assert accs[0]["active"] and usage.code_repair(accs, "c2@x") is None
    # token de una cuenta que no está guardada: ninguna en uso, se vuelve a la elegida
    accs = [acc_with(1, 29, 54, active=True), acc_with(2, 10, 20)]
    assert usage.apply_live(accs, "otra@x") == "otra@x"
    assert not any(a["active"] for a in accs)
    assert usage.code_repair(accs, "c1@x")["number"] == 1
    # a la elegida no se vuelve si su sesión caducó
    accs = [acc_with(1, 29, 54, active=True), acc_with(2, 10, 20)]
    accs[0]["usageStatus"] = "token_expired"
    usage.apply_live(accs, "c2@x")
    assert usage.code_repair(accs, "c1@x") is None


def test_live_email(tmp):
    import accounts
    creds = tmp / ".credentials.json"
    asked = []

    def fetch(token):
        asked.append(token)
        return {"t1": "a@x", "t2": "b@x"}.get(token)

    clock = [1000.0]
    now = lambda: clock[0]  # noqa: E731
    assert accounts.live_email(creds, fetch, now) is None  # sin archivo
    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "t1"}}))
    assert accounts.live_email(creds, fetch, now) == "a@x"
    assert accounts.live_email(creds, fetch, now) == "a@x"
    assert asked == ["t1"]  # una vez por token
    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "t2"}}))
    assert accounts.live_email(creds, fetch, now) == "b@x"
    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "malo"}}))
    assert accounts.live_email(creds, fetch, now) is None
    assert accounts.live_email(creds, fetch, now) is None
    assert asked.count("malo") == 1  # el fallo no se repite cada minuto…
    clock[0] += accounts.PROFILE_RETRY
    accounts.live_email(creds, fetch, now)
    assert asked.count("malo") == 2  # …pero se vuelve a probar


def test_stale_usage():
    acc = acc_with(1, 49, 88)
    acc["usageFetchedAt"] = iso(NOW - timedelta(minutes=54))
    assert usage.stale_minutes(acc, NOW) == 54
    assert "Dato de hace 54 min" in usage.account_view(acc, NOW)["warning"]
    acc["usageFetchedAt"] = iso(NOW - timedelta(minutes=5))
    assert usage.stale_minutes(acc, NOW) is None
    assert usage.account_view(acc, NOW)["warning"] == ""
    acc["usageFetchedAt"] = iso(NOW - timedelta(minutes=75))
    assert "hace 1 h 15 min" in usage.account_view(acc, NOW)["warning"]


# ── actualizaciones, comandos, registro, requisitos y cuentas ──

class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_fetch_newer_release():
    def answer(tag):
        return lambda url, timeout: _Resp(json.dumps({"tag_name": tag, "assets": []}).encode())
    with mock.patch.object(updater, "VERSION", "1.9.0"):
        with mock.patch.object(updater, "github_request", answer("v1.10.0")):
            assert updater.fetch_newer_release()["tag_name"] == "v1.10.0"
        for tag in ("v1.9.0", "v1.2.3", ""):
            with mock.patch.object(updater, "github_request", answer(tag)):
                assert updater.fetch_newer_release() is None, tag


@as_windows
def test_can_self_update():
    release = {"assets": [{"name": "claudeusage.EXE", "digest": "sha256:ab"}]}
    assert updater.exe_asset(release)["digest"] == "sha256:ab"  # el nombre da igual en mayúsculas
    assert not updater.can_self_update(release)  # desde el código fuente nunca
    with mock.patch.object(sys, "frozen", True, create=True):
        assert updater.can_self_update(release)
        assert not updater.can_self_update({"assets": [{"name": "ClaudeUsage.exe"}]})
        assert not updater.can_self_update({})


def test_install_update(tmp):
    current, new = tmp / "ClaudeUsage.exe", tmp / "ClaudeUsage.new.exe"
    current.write_bytes(b"viejo")
    new.write_bytes(b"nuevo")
    (tmp / "ClaudeUsage.old.exe").write_bytes(b"de antes")
    with mock.patch.object(sys, "executable", str(current)):
        assert updater.install_update(new) == current
        assert current.read_bytes() == b"nuevo"
        assert (tmp / "ClaudeUsage.old.exe").read_bytes() == b"viejo"
        # si el nuevo no se puede poner, el de antes vuelve a su sitio
        try:
            updater.install_update(tmp / "no-existe.exe")
            raise AssertionError("instaló un archivo que no existe")
        except OSError:
            pass
        assert current.read_bytes() == b"nuevo"


def test_remove_update_leftovers(tmp):
    current = tmp / "ClaudeUsage.exe"
    for name in ("ClaudeUsage.exe", "ClaudeUsage.old.exe", "ClaudeUsage.new.exe"):
        (tmp / name).write_bytes(b"x")
    with mock.patch.object(sys, "executable", str(current)), \
            mock.patch.object(updater, "sync_installed_version") as sync, \
            mock.patch.object(updater.subprocess, "Popen") as popen:
        updater.remove_update_leftovers()  # desde el código fuente no toca nada
        assert (tmp / "ClaudeUsage.old.exe").exists() and not popen.called
        with mock.patch.object(sys, "frozen", True, create=True):
            updater.remove_update_leftovers()
        assert sync.call_count == 2
        assert sorted(p.name for p in tmp.iterdir()) == ["ClaudeUsage.exe"]
        assert str(popen.call_args[0][0][0]).endswith("ie4uinit.exe")  # refresca el icono
        popen.reset_mock()
        with mock.patch.object(sys, "frozen", True, create=True):
            updater.remove_update_leftovers()
        assert not popen.called  # sin actualización reciente, el icono no se toca


def test_restart(tmp):
    with mock.patch.object(updater.subprocess, "Popen") as popen:
        updater.restart(tmp / "ClaudeUsage.exe")
    args, kwargs = popen.call_args
    assert args[0] == [str(tmp / "ClaudeUsage.exe")]
    assert kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_run_command():
    py, lines = sys.executable, []
    assert system.run([py, "-c", "print('hola')"], lines.append) == "hola\n"
    assert lines == [f"> {py} -c print('hola')", "  hola"]
    out = system.run([py, "-c", "import sys; print(sys.stdin.read().upper())"], answer="sí\n")
    assert out.strip() == "SÍ"  # lo que se le contesta llega en UTF-8
    assert system.run([py, "-c", "raise SystemExit(3)"], ok_codes=(0, 3)) == ""
    lines.clear()
    system.run([py, "-c", "[print(i) for i in range(30)]"], lines.append)
    assert lines[1:] == [f"  {i}" for i in range(18, 30)]  # solo las últimas 12 líneas


def test_run_command_errors():
    py = sys.executable

    def fails(args, expected, **kw):
        try:
            system.run(args, **kw)
        except system.StepError as e:
            assert expected in str(e), (str(e), expected)
            return
        raise AssertionError(f"no falló: {args}")
    fails([py, "-c", "import sys; print('paso 1'); sys.exit('sin permiso')"], "sin permiso")
    fails([py, "-c", "raise SystemExit(4)"], "falló (código 4)")
    fails(["programa-que-no-existe-xyz"], "no encuentro programa-que-no-existe-xyz")
    fails([py, "-c", "import time; time.sleep(5)"], "tardó demasiado", timeout=0.5)
    assert system.find("programa-que-no-existe-xyz") is None
    assert system.find("sh" if os.name == "posix" else Path(py).stem)


def test_applog(tmp):
    log_dir = tmp / "logs"
    saved = applog.log.handlers[:], sys.excepthook, threading.excepthook
    applog.log.handlers.clear()
    try:
        with mock.patch.object(applog, "LOG_DIR", log_dir), \
                mock.patch.object(applog, "LOG_FILE", log_dir / "claude-usage.log"):
            assert applog.setup("prueba") is applog.log
            assert len(applog.log.handlers) == 1
            applog.setup("otra")  # una segunda llamada no duplica el registro
            assert len(applog.log.handlers) == 1
            try:
                raise ValueError("fallo de prueba")
            except ValueError:
                sys.excepthook(*sys.exc_info())
            applog.log.handlers[0].flush()
            text = (log_dir / "claude-usage.log").read_text(encoding="utf-8")
            assert "CRITICAL [prueba:MainThread] error sin recoger" in text
            assert "ValueError: fallo de prueba" in text
            for h in applog.log.handlers:
                h.close()
            applog.log.handlers.clear()
        # si no se puede crear la carpeta, la app sigue sin registro
        blocker = tmp / "archivo"
        blocker.write_text("")
        with mock.patch.object(applog, "LOG_DIR", blocker / "logs"), \
                mock.patch.object(applog, "LOG_FILE", blocker / "logs" / "x.log"):
            applog.setup()
            assert isinstance(applog.log.handlers[0], logging.NullHandler)
    finally:
        for h in applog.log.handlers:
            h.close()
        applog.log.handlers[:] = saved[0]
        sys.excepthook, threading.excepthook = saved[1], saved[2]


def test_requirements():
    state_ = {"installed": False}
    steps = []
    install = mock.Mock(side_effect=lambda log: state_.update(installed=True))
    reqs = {"x": ("Programa X", lambda: state_["installed"], install),
            "manual": ("Manual", lambda: False, None),
            "roto": ("Roto", lambda: False, lambda log: None)}
    with mock.patch.dict(prerequisites.REQUIREMENTS, reqs), \
            mock.patch.object(prerequisites, "refresh_path"):
        prerequisites.ensure("x", steps.append)
        assert steps == ["Falta Programa X: instalándolo…", "✔ Programa X listo"]
        prerequisites.ensure("x", steps.append)
        assert install.call_count == 1  # si ya está, no se instala otra vez
        assert prerequisites.is_ready("x")
        for key, expected in (("manual", "no se puede instalar automáticamente"),
                              ("roto", "se instaló pero no aparece")):
            try:
                prerequisites.ensure(key, steps.append)
                raise AssertionError(key)
            except system.StepError as e:
                assert expected in str(e)


def test_node_version():
    cases = {"v22.11.0\n": True, "v24.0.0": True, "v20.18.1": False, "": False}
    for version, ok in cases.items():
        with mock.patch.object(prerequisites, "find", return_value="node"), \
                mock.patch.object(prerequisites, "run", return_value=version):
            assert prerequisites.node_ok() is ok, version
    with mock.patch.object(prerequisites, "find", return_value=None):
        assert prerequisites.node_ok() is False
    with mock.patch.object(prerequisites, "find", return_value="node"), \
            mock.patch.object(prerequisites, "run", side_effect=system.StepError("roto")):
        assert prerequisites.node_ok() is False


def test_cswap_list():
    def listing(out):
        return mock.patch.object(accounts, "cswap", return_value=out)
    with listing(json.dumps({"schemaVersion": 1, "accounts": [{"number": 1}, "basura", {"number": 2}]})):
        assert accounts.list_accounts() == [{"number": 1}, {"number": 2}]
        assert not accounts.schema_too_new()
    with listing(json.dumps({"schemaVersion": 2, "accounts": []})):
        assert accounts.list_accounts() == []
        assert accounts.schema_too_new()  # se avisa, pero se lee lo que se puede
    for bad in ("no es json", "[]", json.dumps({"accounts": "x"})):
        with listing(bad):
            try:
                accounts.list_accounts()
                raise AssertionError(bad)
            except system.StepError as e:
                assert "prueba a actualizarlo" in str(e)
    with mock.patch.object(accounts, "find", return_value=None):
        try:
            accounts.cswap("list")
            raise AssertionError("sin cswap no debería ejecutarse")
        except system.StepError as e:
            assert "Ajustes" in str(e)


def test_cswap_commands():
    with mock.patch.object(accounts, "cswap", return_value="") as cs:
        accounts.set_alias(2, "Trabajo", print)
        accounts.set_alias(2, "", print)
        accounts.remove_account(3, print)
    assert [c.args for c in cs.call_args_list] == [("alias", "2", "Trabajo"), ("alias", "2", "--unset"), ("remove", "3")]
    assert cs.call_args_list[2].kwargs["answer"] == "y\n"  # el CLI pide confirmar


def test_switch_checks_live_account():
    with mock.patch.object(accounts, "cswap") as cs, \
            mock.patch.object(accounts, "live_email", return_value="otra@x"):
        accounts.switch_account(2)  # sin email no hay nada que comprobar
        try:
            accounts.switch_account(2, "Ana@X")
            raise AssertionError("no avisó de que el token es de otra cuenta")
        except system.StepError as e:
            assert "otra@x" in str(e)
    assert cs.call_args_list[0].args == ("switch", "2")
    with mock.patch.object(accounts, "cswap"), \
            mock.patch.object(accounts, "live_email", side_effect=[None, "ana@x"]):
        accounts.switch_account(2, "ana@x")  # sin saber cuál está viva no se bloquea
        accounts.switch_account(2, "Ana@X")


def test_auto_switch():
    out = "\n".join([
        "texto suelto",
        json.dumps({"event": "check", "pct": 91}),
        json.dumps({"event": "switch", "dryRun": True, "to": {"number": 9}}),
        json.dumps({"event": "switch", "to": {"number": 2, "email": "b@x"}}),
    ])
    with mock.patch.object(accounts, "cswap", return_value=out) as cs:
        assert accounts.auto_switch(90) == {"number": 2, "email": "b@x"}
    assert cs.call_args.args == ("auto", "--once", "--json", "--threshold", "90")
    assert cs.call_args.kwargs["ok_codes"] == (0, 2, 3)
    with mock.patch.object(accounts, "cswap", return_value=json.dumps({"event": "noop"})):
        assert accounts.auto_switch(90) is None


def test_claude_login_status():
    with mock.patch.object(accounts, "find", return_value=None):
        assert accounts.claude_login_status() is None
    with mock.patch.object(accounts, "find", return_value="claude"):
        with mock.patch.object(accounts, "run", return_value='{"loggedIn": true, "email": "a@x"}'):
            assert accounts.claude_login_status() == {"loggedIn": True, "email": "a@x"}
        for effect in (system.StepError("x"), None):
            with mock.patch.object(accounts, "run", side_effect=effect, return_value="no json"):
                assert accounts.claude_login_status() == {"loggedIn": False}


# ── Linux ──

def test_linux_paths():
    assert paths.config_dir({"XDG_CONFIG_HOME": "/x"}, linux=True) == Path("/x")
    assert paths.config_dir({}, linux=True) == Path.home() / ".config"
    assert paths.config_dir({"APPDATA": "/a"}, linux=False) == Path("/a")
    assert not desktop.installed(linux=True)
    with mock.patch.object(windows, "LINUX", True), mock.patch.object(updater, "LINUX", True):
        assert windows.tray_icon_entries() == {}  # sin tocar el registro de Windows
        updater.sync_installed_version()


def test_linux_update():
    body = b"paquete"
    good = {"name": "claude-usage_9.0.0_all.deb", "browser_download_url": "u",
            "digest": "sha256:" + hashlib.sha256(body).hexdigest()}
    release = {"assets": [{"name": "ClaudeUsage.exe", "digest": "sha256:ab"}, good]}
    assert updater.deb_asset(release) is good
    assert updater.deb_asset({"assets": [dict(good, digest=None)]}) is None
    seen = []

    def fake_run(args):
        seen.append((args, Path(args[-1]).read_bytes()))
    with mock.patch.object(updater, "LINUX", True), \
            mock.patch.object(updater, "github_request", lambda url, timeout: _Resp(body)), \
            mock.patch.object(updater, "run", fake_run):
        assert not updater.can_self_update(release)  # desde el código fuente nunca
        with mock.patch.object(updater, "from_deb", return_value=True):
            assert updater.can_self_update(release)
            assert not updater.can_self_update({"assets": release["assets"][:1]})
        new = updater.download_update(release)
        assert updater.install_update(new) == updater.DEB_LAUNCHER
        args, content = seen[0]
        assert args[:4] == ["pkexec", "apt-get", "install", "-y"] and content == body
        assert not Path(args[-1]).parent.exists()  # no deja la descarga
        try:
            updater.download_update({"assets": [dict(good, digest="sha256:00")]})
            raise AssertionError("instaló un paquete cambiado")
        except RuntimeError:
            pass
        assert len(seen) == 1


def test_linux_autostart(tmp):
    file = tmp / "autostart" / "claude-usage.desktop"
    with mock.patch.object(autostart, "LINUX", True), \
            mock.patch.object(autostart, "DESKTOP_FILE", file):
        assert not autostart.autostart_enabled()
        autostart.set_autostart(True)
        assert autostart.autostart_enabled() and "--tray" in file.read_text(encoding="utf-8")
        autostart.set_autostart(False)
        assert not file.exists()


def test_linux_scale():
    for output, dpi in (("Xcursor.size:\t48\nXft.dpi:\t192\n", 192), ("Xft.dpi: 120.5\n", 120.5),
                        ("Xft.dpi: 7\n", 96), ("", 96)):
        with mock.patch.object(escala.subprocess, "run", return_value=mock.Mock(stdout=output)):
            assert escala.dpi_del_escritorio() == dpi
    with mock.patch.object(escala.subprocess, "run", side_effect=FileNotFoundError):
        assert escala.dpi_del_escritorio() == 96
    root = mock.Mock()
    assert escala.ajustar(root, 192.0) == 2
    root.tk.call.assert_called_once_with("tk", "scaling", 192 / 72)


def test_linux_rescale_restarts():
    """Si la escala se publica después de arrancar, la app se relanza; si no cambia o está a medias, no."""
    import app
    window = mock.Mock(dpi=96.0)
    with mock.patch.object(app.os, "execv") as execv, \
            mock.patch.object(app.escala, "dpi_del_escritorio", return_value=192.0):
        window.working.return_value = True
        app.App.restart_if_rescaled(window, "--tray")
        window.working.return_value = False
        window.dpi = 192.0
        app.App.restart_if_rescaled(window, "--tray")
        execv.assert_not_called()
        window.dpi = 96.0
        app.App.restart_if_rescaled(window, "--tray")
    assert execv.call_args[0][1][-1] == "--tray"


def test_linux_tray():
    """En Linux el icono necesita su propio bucle: la ventana es de Tk, no de GTK."""
    class Icon:
        def __init__(self, *_args, **_kwargs):
            self.ran = threading.Event()

        def run(self):
            self.ran.set()

        def run_detached(self):
            raise AssertionError("sin bucle de GTK el icono no sale")

    fake = mock.Mock(Icon=Icon, Menu=lambda *_args: None)
    with mock.patch.object(tray, "pystray", fake), mock.patch.object(tray, "LINUX", True):
        assert tray.Tray(None).icon.ran.wait(2)
    assert tray.tray_label(41.6) == "42%" and tray.tray_label(None) == ""
    for used in (None, 0, 42, 100, 130):
        assert tray.gauge_image(used).size == (64, 64)


def test_linux_sessions():
    with mock.patch.object(claude_session, "LINUX", True), \
            mock.patch.object(claude_session, "run", return_value="  123     60\n  9 5\n"):
        found = claude_session.claude_sessions()
    assert [pid for pid, _ in found] == [123, 9]
    assert abs(found[0][1] - (time.time() - 60)) < 3


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # la consola de Windows no es UTF-8 (✔)
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_")]
    for name, fn in tests:
        if getattr(fn, "takes_tmp", fn.__code__.co_argcount):
            with tempfile.TemporaryDirectory() as tmp:
                fn(Path(tmp))
        else:
            fn()
        print(f"✔ {name}")
    print("ok")


if __name__ == "__main__":
    main()
