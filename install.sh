#!/usr/bin/env bash
# iSpod installer: Nicotine+ plugin + iPod Classic sync helper. No root needed.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
OPT="$HOME/.local/opt/ipodsync"
GPOD="$HOME/.local/opt/libgpod"
PLUGINS="$HOME/.local/share/nicotine/plugins"
ARCH=$(dpkg --print-architecture)
LIBDIR=$(gcc -print-multiarch 2>/dev/null || echo x86_64-linux-gnu)

need() { command -v "$1" >/dev/null 2>&1 || { echo "Falta '$1'. Instalalo con: $2"; exit 1; }; }
need gcc      "sudo apt install build-essential"
need ffmpeg   "sudo apt install ffmpeg"
need ffprobe  "sudo apt install ffmpeg"
need pipx     "sudo apt install pipx"
need apt-get  "(se necesita Debian/Ubuntu)"
need udevadm  "sudo apt install udev"

echo "==> Nicotine+"
command -v nicotine >/dev/null 2>&1 || pipx install --system-site-packages nicotine-plus

echo "==> libgpod (sin root, en $GPOD)"
mkdir -p "$GPOD/debs" "$GPOD/root"
cd "$GPOD/debs"
GLIBV=$(dpkg-query -W -f='${Version}\n' libglib2.0-0t64 2>/dev/null | head -1 || true)
[ -n "$GLIBV" ] || GLIBV=$(dpkg-query -W -f='${Version}\n' libglib2.0-0 | head -1)
ls libgpod4*.deb >/dev/null 2>&1 || apt-get download libgpod4t64 2>/dev/null || apt-get download libgpod4
ls libgpod-dev_*.deb >/dev/null 2>&1 || apt-get download libgpod-dev
ls libglib2.0-dev_*.deb >/dev/null 2>&1 || apt-get download "libglib2.0-dev=$GLIBV"
for d in *.deb; do dpkg-deb -x "$d" "$GPOD/root"; done
R="$GPOD/root"

echo "==> compilando ipodtool"
mkdir -p "$OPT"
gcc -O2 -Wall -o "$OPT/ipodtool" "$HERE/ipodtool.c" \
  -I"$R/usr/include/gpod-1.0" -I"$R/usr/include/glib-2.0" -I"$R/usr/lib/$LIBDIR/glib-2.0/include" \
  -L"$R/usr/lib/$LIBDIR" -Wl,-rpath,"$R/usr/lib/$LIBDIR" \
  -lgpod -l:libglib-2.0.so.0 -l:libgobject-2.0.so.0
install -m 755 "$HERE/ipodsync.py" "$OPT/ipodsync.py"

echo "==> plugin de Nicotine+"
mkdir -p "$PLUGINS/csv_ipod" "$HOME/iPod-CSV"
install -m 644 "$HERE/plugin/csv_ipod/"* "$PLUGINS/csv_ipod/"

echo "==> arranque automático de Nicotine+ al iniciar sesión"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/nicotine-ispod.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Nicotine+ (iSpod)
Exec=$(command -v nicotine || echo "$HOME/.local/bin/nicotine")
X-GNOME-Autostart-enabled=true
EOF

CFG="$HOME/.config/nicotine/config"
if pgrep -f 'bin/nicotine' >/dev/null; then
  echo
  echo "Nicotine+ está abierto: activá el plugin escribiendo en cualquier chat:  /plugin toggle csv_ipod"
  echo "(o Preferencias -> Plugins -> CSV to iPod)."
elif [ -f "$CFG" ]; then
  python3 - "$CFG" <<'EOF'
import ast, re, sys
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
m = re.search(r"^(enabled = )(\[.*\])$", s, re.M)
if m:
    lst = ast.literal_eval(m.group(2))
    if "csv_ipod" not in lst:
        lst.append("csv_ipod")
        s = s[:m.start()] + m.group(1) + repr(lst) + s[m.end():]
        open(p, "w", encoding="utf-8").write(s)
EOF
  echo "Plugin activado."
else
  echo "Abrí Nicotine+ una vez, configurá tu usuario de Soulseek y activá el plugin en Preferencias -> Plugins."
fi

echo
echo "Listo. Poné tus CSV en ~/iPod-CSV y enchufá el iPod."
