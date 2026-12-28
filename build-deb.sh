#!/bin/bash
# Construye dist/claude-usage_<versión>_all.deb. Lleva el código tal cual (lo ejecuta el Python del
# sistema) y, dentro, CustomTkinter, que no está en los repositorios de Debian ni Ubuntu.
set -euo pipefail
cd "$(dirname "$0")"
version=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' version.py)
pkg=$(mktemp -d)
trap 'rm -rf "$pkg"' EXIT
chmod 755 "$pkg"
app=$pkg/usr/share/claude-usage
install -d "$app" "$pkg/DEBIAN" "$pkg/usr/bin" "$pkg/usr/share/applications" "$pkg/dist"
for file in *.py claude_usage.pyw claude_usage.ico; do
    case $file in tests.py|make_*.py) continue ;; esac
    install -m 644 "$file" "$app/"
done
python3 -m pip install --quiet --no-deps --no-compile --target "$app/vendor" \
    "$(grep -i '^customtkinter==' requirements.txt)" darkdetect==0.8.0
rm -rf "$pkg/dist"
install -D -m 644 LICENSE "$pkg/usr/share/doc/claude-usage/copyright"
python3 - "$pkg/usr/share/icons/hicolor/256x256/apps" <<'PY'
import sys
from pathlib import Path
from PIL import Image
out = Path(sys.argv[1])
out.mkdir(parents=True)
Image.open("claude_usage.ico").save(out / "claude-usage.png")
PY
cat > "$pkg/usr/bin/claude-usage" <<'SH'
#!/bin/sh
exec /usr/bin/python3 /usr/share/claude-usage/claude_usage.pyw "$@"
SH
chmod 755 "$pkg/usr/bin/claude-usage"
cat > "$pkg/usr/share/applications/claude-usage.desktop" <<'DESK'
[Desktop Entry]
Type=Application
Name=Claude Usage
Comment=Consumo de tus cuentas de Claude Code
Exec=/usr/bin/claude-usage
Icon=claude-usage
Terminal=false
Categories=Utility;Development;
StartupWMClass=Claudeusage
DESK
cat > "$pkg/DEBIAN/control" <<CTRL
Package: claude-usage
Version: $version
Architecture: all
Maintainer: Sergio Bernabé <Serberar@users.noreply.github.com>
Installed-Size: $(du -sk "$pkg/usr" | cut -f1)
Depends: python3 (>= 3.12), python3-tk, python3-pil, python3-pil.imagetk, python3-packaging, python3-pystray, python3-gi, gir1.2-ayatanaappindicator3-0.1, gir1.2-notify-0.7, x11-xserver-utils, fonts-ubuntu, fonts-dejavu-core, fonts-noto-color-emoji, curl, procps, xdg-utils, pkexec | policykit-1
Section: utils
Priority: optional
Homepage: https://github.com/Serberar/claude-usage
Description: Consumo de tus cuentas de Claude Code
 Muestra el límite de 5 horas y el semanal de cada cuenta y permite cambiar de una a otra.
CTRL
find "$pkg" -type d -exec chmod 755 {} +
find "$app" -type f -exec chmod 644 {} +
mkdir -p dist
dpkg-deb --root-owner-group --build "$pkg" "dist/claude-usage_${version}_all.deb"
