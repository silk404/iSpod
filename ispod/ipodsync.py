#!/usr/bin/env python3
"""Put the iSpod library on the iPod.

Every CSV becomes an iPod playlist in the same order as the CSV. Songs already on the iPod are
reused; downloaded songs are copied (FLAC -> ALAC 16-bit/44.1 kHz, MP3/AAC as they are) with their
cover. Nothing on the iPod is changed or deleted. iTunesDB is backed up before writing, and copying
stops before the iPod gets full.

Usage: python3 ipodsync.py            (uses ~/.local/share/ispod/library.json)
"""
import hashlib
import os
import shutil
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ispod_common as c  # noqa: E402

FREE_MARGIN = 500 * 1024 * 1024
DIRECT = {"mp3": "MPEG audio file", "m4a": "AAC audio file", "aac": "AAC audio file"}


def clean(v):
    return str(v or "").replace("\t", " ").replace("\n", " ").strip()


def ipod_file(path, log):
    """File the iPod can play: (path, filetype, temporary?)."""
    ext = path.rsplit(".", 1)[-1].lower()
    if ext in DIRECT and not (ext == "m4a" and c.probe(path)["bitrate"] >= 600):
        return path, DIRECT[ext], False
    os.makedirs(os.path.join(c.CACHE_DIR, "alac"), exist_ok=True)
    out = os.path.join(c.CACHE_DIR, "alac", hashlib.sha1(path.encode()).hexdigest() + ".m4a")
    if not os.path.isfile(out):
        log(f"ALAC: {os.path.basename(path)}")
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", path, "-map", "0:a:0", "-map_metadata", "0",
                            "-c:a", "alac", "-sample_fmt", "s16p", "-ar", "44100", out + ".m4a"])
        if r.returncode != 0:
            return None, None, False
        os.replace(out + ".m4a", out)
    return out, "Apple Lossless audio file", True


def sync(lib, mount, log=print):
    """Sync playlists to the iPod. Returns ({track key: dbid} copied, {csv name: iPod playlist name})."""
    env = c.ipod_env(mount)
    os.makedirs(os.path.join(mount, "iPod_Control", "Artwork"), exist_ok=True)
    on_ipod = c.ipod_tracks(mount)
    index = c.IpodIndex(on_ipod)
    budget = shutil.disk_usage(mount).free - FREE_MARGIN

    commands, playlists, temp, copying = [], [], [], {}
    for name in sorted(lib["playlists"]):
        items = []
        for key in lib["playlists"][name]["keys"]:
            t = lib["tracks"].get(key)
            if not t:
                continue
            dbid = t.get("ipod_dbid") if t.get("ipod_dbid") in on_ipod else None
            dbid = dbid or index.find(t["artist"], t["title"])
            if dbid:
                items.append("#" + dbid)
                continue
            if key in copying:
                items.append(copying[key])
                continue
            if t.get("status") != "downloaded" or not os.path.isfile(t.get("file", "")):
                continue
            path, ftype, is_temp = ipod_file(t["file"], log)
            if not path:
                continue
            size = os.path.getsize(path)
            if size > budget:
                if is_temp:
                    os.remove(path)
                continue
            budget -= size
            if is_temp:
                temp.append(path)
            info = c.probe(path)
            tn = info["tags"].get("track", "0").split("/")[0]
            commands.append("\t".join(["T", key, path, clean(t["artist"].replace(";", ", ")), clean(t["title"]),
                                       clean(t.get("album")), clean(c.first_artist(t["artist"])),
                                       clean(info["tags"].get("genre")), tn if tn.isdigit() else "0",
                                       str(t.get("year") or 0), str(int(info["duration"] * 1000)),
                                       str(info["bitrate"]), str(info["samplerate"]), ftype,
                                       t.get("cover", "") if os.path.isfile(t.get("cover", "")) else ""]))
            copying[key] = key
            items.append(key)
        if items:
            ours = lib.setdefault("ipod_playlists", {}).get(name)
            playlists.append("\t".join(["P", "R" if ours else "N", clean(ours or name)] + items))

    if not commands and not playlists:
        log("Nada para pasar al iPod.")
        return {}, {}

    os.makedirs(c.BACKUP_DIR, exist_ok=True)
    shutil.copy2(os.path.join(mount, "iPod_Control", "iTunes", "iTunesDB"),
                 os.path.join(c.BACKUP_DIR, "iTunesDB-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
    log(f"Pasando {len(commands)} canciones nuevas y {len(playlists)} playlists al iPod…")
    proc = subprocess.run([c.IPODTOOL, "sync", mount], input="\n".join(commands + playlists) + "\n",
                          capture_output=True, text=True, env=env)
    for path in temp:
        try:
            os.remove(path)
        except OSError:
            pass
    for line in proc.stderr.splitlines()[-5:]:
        log(line)
    if proc.returncode not in (0, 2):
        log("No se escribió nada en el iPod.")
        return {}, {}
    added, names = {}, {}
    by_clean = {clean(n): n for n in lib["playlists"]}
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if parts[0] == "added" and len(parts) == 3:
            added[parts[1]] = parts[2]
        elif parts[0] == "playlist" and len(parts) == 3:
            csv_name = next((n for n, v in lib.get("ipod_playlists", {}).items() if clean(v) == parts[1]), None)
            names[csv_name or by_clean.get(parts[1], parts[1])] = parts[2]
        elif parts[0] == "done":
            log("iPod: " + ", ".join(parts[1:]))
    subprocess.run(["sync"])
    return added, names


def apply_result(lib, added, names):
    for key, dbid in added.items():
        if key in lib["tracks"]:
            lib["tracks"][key]["ipod_dbid"] = dbid
    lib.setdefault("ipod_playlists", {}).update(names)


def main():
    mount = c.find_ipod()
    if not mount:
        print("No encuentro el iPod. Enchufalo y esperá a que aparezca montado.")
        return 3
    lib = c.load_library()
    added, names = sync(lib, mount)
    apply_result(lib, added, names)
    c.save_library(lib)
    return 0


if __name__ == "__main__":
    sys.exit(main())
