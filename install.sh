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

echo "==> spotDL (YouTube Music, second download source)"
command -v spotdl >/dev/null 2>&1 || pipx install spotdl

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
mkdir -p "$PLUGINS/ispod"
install -m 644 "$HERE/ispod/"* "$PLUGINS/ispod/"
chmod +x "$PLUGINS/ispod/cli.py"
mkdir -p "$HOME/.local/bin" && ln -sf "$PLUGINS/ispod/cli.py" "$HOME/.local/bin/ispod"

echo "==> start Nicotine+ automatically on login"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/nicotine-ispod.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Nicotine+ (iSpod)
Exec=$(command -v nicotine || echo "$HOME/.local/bin/nicotine")
X-GNOME-Autostart-enabled=true
EOF

echo
echo "==> setup"
FREE_GB=$(df -BG --output=avail "$HOME" | tail -1 | tr -dc 0-9)
echo "Free space in your home folder: ${FREE_GB} GB"
LIB="$HOME/Music/iSpod"; CSV="$HOME/iPod-CSV"; QUALITY="fit"; LIMIT=80; AUTOSYNC=True
if [ -t 0 ]; then
  read -rp "Folder with your playlist CSV files [$CSV]: " a; CSV=${a:-$CSV}
  read -rp "Music library folder (an external drive is fine) [$LIB]: " a; LIB=${a:-$LIB}
  echo "Quality:"
  echo "  fit  - every song fits your size limit (AAC; ~192 kbps for 16,000 songs in 80 GB)  [recommended]"
  echo "  320  - MP3 320 kbps (~10 MB per song)"
  echo "  flac - lossless FLAC/ALAC (~30-40 MB per song)"
  read -rp "Quality [fit]: " a; QUALITY=${a:-fit}
  read -rp "Maximum library size in GB (your iPod size, e.g. 80) [$LIMIT]: " a; LIMIT=${a:-$LIMIT}
  read -rp "Copy to the iPod automatically when it is plugged in? [Y/n]: " a
  case "$a" in [nN]*) AUTOSYNC=False ;; esac
fi
mkdir -p "$CSV" "$LIB"
case "$QUALITY" in fit|320|flac) ;; *) QUALITY=fit ;; esac

CFG="$HOME/.config/nicotine/config"
if pgrep -f 'bin/nicotine' >/dev/null; then
  echo
  echo "Nicotine+ is running: enable the plugin by typing in any chat:  /plugin toggle ispod"
  echo "(or Preferences -> Plugins -> iSpod), then:  /ispod quality $QUALITY"
  echo "Folders and size limit: Preferences -> Plugins -> iSpod."
elif [ -f "$CFG" ]; then
  python3 "$HERE/configure.py" "$CFG" "$CSV" "$LIB" "$QUALITY" "$LIMIT" "$AUTOSYNC"
  echo "Plugin enabled and configured."
else
  echo "Open Nicotine+ once, set up your Soulseek account and enable the plugin in Preferences -> Plugins."
fi

echo
echo "Done. Put your CSV files in $CSV and plug in the iPod. Type /ispod status in Nicotine+ to see progress."
