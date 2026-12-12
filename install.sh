#!/usr/bin/env bash
# iSpod installer: Nicotine+ plugin + iPod Classic sync helper. No root needed.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
OPT="$HOME/.local/opt/ispod"
GPOD="$HOME/.local/opt/libgpod"
PLUGINS="$HOME/.local/share/nicotine/plugins"
ARCH=$(dpkg --print-architecture)
LIBDIR=$(gcc -print-multiarch 2>/dev/null || echo x86_64-linux-gnu)

need() { command -v "$1" >/dev/null 2>&1 || { echo "Missing '$1'. Install it with: $2"; exit 1; }; }
need gcc      "sudo apt install build-essential"
need ffmpeg   "sudo apt install ffmpeg"
need ffprobe  "sudo apt install ffmpeg"
need pipx     "sudo apt install pipx"
need apt-get  "(Debian/Ubuntu required)"
need udevadm  "sudo apt install udev"

echo "==> Nicotine+"
command -v nicotine >/dev/null 2>&1 || pipx install --system-site-packages nicotine-plus

echo "==> libgpod (no root, in $GPOD)"
mkdir -p "$GPOD/debs" "$GPOD/root"
cd "$GPOD/debs"
GLIBV=$(dpkg-query -W -f='${Version}\n' libglib2.0-0t64 2>/dev/null | head -1 || true)
[ -n "$GLIBV" ] || GLIBV=$(dpkg-query -W -f='${Version}\n' libglib2.0-0 | head -1)
ls libgpod4*.deb >/dev/null 2>&1 || apt-get download libgpod4t64 2>/dev/null || apt-get download libgpod4
ls libgpod-dev_*.deb >/dev/null 2>&1 || apt-get download libgpod-dev
ls libglib2.0-dev_*.deb >/dev/null 2>&1 || apt-get download "libglib2.0-dev=$GLIBV"
for d in *.deb; do dpkg-deb -x "$d" "$GPOD/root"; done
R="$GPOD/root"

echo "==> building ipodtool"
mkdir -p "$OPT"
gcc -O2 -Wall -o "$OPT/ipodtool" "$HERE/ipodtool.c" \
  -I"$R/usr/include/gpod-1.0" -I"$R/usr/include/glib-2.0" -I"$R/usr/lib/$LIBDIR/glib-2.0/include" \
  -L"$R/usr/lib/$LIBDIR" -Wl,-rpath,"$R/usr/lib/$LIBDIR" \
  -lgpod -l:libglib-2.0.so.0 -l:libgobject-2.0.so.0

echo "==> Nicotine+ plugin"
mkdir -p "$PLUGINS/ispod" "$HOME/iPod-CSV" "$HOME/Music/iSpod"
install -m 644 "$HERE/ispod/"* "$PLUGINS/ispod/"

echo "==> start Nicotine+ automatically on login"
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
  echo "Nicotine+ is running: enable the plugin by typing in any chat:  /plugin toggle ispod"
  echo "(or Preferences -> Plugins -> iSpod)."
elif [ -f "$CFG" ]; then
  python3 - "$CFG" <<'EOF'
import ast, re, sys
p = sys.argv[1]; s = open(p, encoding="utf-8").read()
m = re.search(r"^(enabled = )(\[.*\])$", s, re.M)
if m:
    lst = ast.literal_eval(m.group(2))
    if "ispod" not in lst:
        lst.append("ispod")
        s = s[:m.start()] + m.group(1) + repr(lst) + s[m.end():]
        open(p, "w", encoding="utf-8").write(s)
EOF
  echo "Plugin enabled."
else
  echo "Open Nicotine+ once, set up your Soulseek account and enable the plugin in Preferences -> Plugins."
fi

echo
echo "Done. Put your CSV files in ~/iPod-CSV and plug in the iPod."
