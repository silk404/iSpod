#!/usr/bin/env python3
"""Copy the downloaded tracks of a CSV job onto the iPod.

Usage: ipodsync.py <job.json> [--mount /media/<user>/<IPOD>]

* FLAC (and other lossless) -> ALAC 16-bit/44.1 kHz in .m4a (same quality the iPod can play).
* MP3 / AAC / M4A are copied as they are.
* Only adds tracks; nothing already on the iPod is touched.
* Backs up iTunesDB before writing.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
IPODTOOL = os.path.join(HERE, "ipodtool")
DATA = os.path.expanduser("~/.local/share/ipodsync")
LOSSLESS = {".flac", ".wav", ".aiff", ".aif", ".ape", ".wv", ".alac"}
DIRECT = {".mp3": "MPEG audio file", ".m4a": "AAC audio file", ".aac": "AAC audio file"}


def find_mount(preferred=None):
    cands = [preferred] if preferred else []
    base = "/media/" + os.environ.get("USER", "j")
    if os.path.isdir(base):
        cands += [os.path.join(base, d) for d in sorted(os.listdir(base))]
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "iPod_Control", "iTunes", "iTunesDB")):
            return c
    return None


def firewire_guid(mount):
    """The iPod Classic signs its database with the FireWire GUID (= USB serial)."""
    try:
        dev = subprocess.run(["findmnt", "-no", "SOURCE", mount], capture_output=True, text=True).stdout.strip()
        props = subprocess.run(["udevadm", "info", "-q", "property", "-n", dev],
                               capture_output=True, text=True).stdout
    except OSError:
        return ""
    for line in props.splitlines():
        if line.startswith("ID_SERIAL_SHORT="):
            serial = line.split("=", 1)[1].strip()
            if len(serial) == 16:
                return "0x" + serial
    return ""


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format",
                          "-show_streams", path], capture_output=True, text=True)
    info = json.loads(out.stdout or "{}")
    fmt = info.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    for st in info.get("streams", []):
        if st.get("codec_type") == "audio":
            tags.update({k.lower(): v for k, v in (st.get("tags") or {}).items() if k.lower() not in tags})
            sr = int(st.get("sample_rate") or 44100)
            break
    else:
        sr = 44100
    dur = float(fmt.get("duration") or 0)
    br = int(int(fmt.get("bit_rate") or 0) / 1000)
    return tags, dur, br, sr


def to_alac(src, dst):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-map", "0:a:0", "-map_metadata", "0",
                    "-c:a", "alac", "-sample_fmt", "s16p", "-ar", "44100", dst], check=True)


def clean(v):
    return str(v or "").replace("\t", " ").replace("\n", " ").strip()


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 64
    job_path = args[0]
    mount = find_mount(args[args.index("--mount") + 1] if "--mount" in args else None)
    if not mount:
        print("iPod no conectado: se sincroniza cuando lo enchufes.")
        return 3

    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)

    todo = [t for t in job["tracks"] if t.get("status") == "downloaded" and t.get("file")
            and os.path.isfile(t["file"])]
    if not todo:
        print("Nada nuevo para pasar al iPod.")
        return 0

    conv_dir = os.path.join(DATA, "converted", job["name"])
    os.makedirs(conv_dir, exist_ok=True)

    lines, ready = [], []
    for t in todo:
        src = t["file"]
        ext = os.path.splitext(src)[1].lower()
        try:
            if ext in LOSSLESS:
                dst = os.path.join(conv_dir, os.path.splitext(os.path.basename(src))[0] + ".m4a")
                if not os.path.isfile(dst):
                    print(f"Convirtiendo a ALAC: {os.path.basename(src)}", flush=True)
                    to_alac(src, dst)
                ftype = "Apple Lossless audio file"
            elif ext in DIRECT:
                dst, ftype = src, DIRECT[ext]
            else:
                dst = os.path.join(conv_dir, os.path.splitext(os.path.basename(src))[0] + ".m4a")
                if not os.path.isfile(dst):
                    to_alac(src, dst)
                ftype = "Apple Lossless audio file"
        except subprocess.CalledProcessError:
            print(f"No se pudo convertir: {src}")
            continue
        tags, dur, br, sr = probe(dst)
        artist = clean(tags.get("artist") or t["artist"])
        title = clean(tags.get("title") or t["title"])
        album = clean(tags.get("album") or t.get("album"))
        trk = clean(tags.get("track", "0")).split("/")[0] or "0"
        year = clean(tags.get("date", "0"))[:4] or "0"
        lines.append("\t".join([dst, artist, title, album, clean(tags.get("genre")),
                                trk if trk.isdigit() else "0", year if year.isdigit() else "0",
                                str(int(dur * 1000)), str(br), str(sr), ftype]))
        ready.append((t, dst))

    need = sum(os.path.getsize(d) for _, d in ready)
    free = shutil.disk_usage(mount).free
    if need > free - 200 * 1024 * 1024:
        print(f"No hay espacio en el iPod: hacen falta {need / 1e9:.1f} GB y hay {free / 1e9:.1f} GB libres.")
        return 4

    bdir = os.path.join(DATA, "backups")
    os.makedirs(bdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    shutil.copy2(os.path.join(mount, "iPod_Control", "iTunes", "iTunesDB"),
                 os.path.join(bdir, f"iTunesDB-{stamp}"))

    env = dict(os.environ, IPOD_FWGUID=firewire_guid(mount))
    proc = subprocess.run([IPODTOOL, "add", mount, job["name"]], input="\n".join(lines) + "\n",
                          capture_output=True, text=True, env=env)
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    added = {l.split("\t", 1)[1] for l in proc.stdout.splitlines() if l.startswith("added\t")}
    if proc.returncode not in (0, 2):
        added = set()
    for t, dst in ready:
        if dst in added:
            t["status"] = "on_ipod"
    job["synced_at"] = time.time()
    tmp = job_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(job, f, ensure_ascii=False, indent=1)
    os.replace(tmp, job_path)
    subprocess.run(["sync"])
    print(f"Listo: {len(added)} canciones agregadas a la playlist '{job['name']}'.")
    return 0 if proc.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
