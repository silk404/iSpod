"""Shared helpers for iSpod: names, matching, CSV reading, library, covers, iPod."""

import csv
import json
import os
import re
import shutil
import subprocess
import unicodedata
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
DATA_DIR = os.path.join(HOME, ".local", "share", "ispod")
LIBRARY_JSON = os.path.join(DATA_DIR, "library.json")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
CACHE_DIR = os.path.join(HOME, ".cache", "ispod")
IPODTOOL = os.path.join(HOME, ".local", "opt", "ispod", "ipodtool")

AUDIO_EXT = {"flac", "alac", "wav", "aif", "aiff", "ape", "wv", "m4a", "mp3", "aac"}
LOSSLESS_EXT = {"flac", "alac", "wav", "aif", "aiff", "ape", "wv"}
VERSION_WORDS = {"live", "remix", "rmx", "instrumental", "karaoke", "cover", "acapella", "acoustic",
                 "demo", "edit", "mix", "remaster", "remastered", "version", "mono", "session",
                 "reprise", "extended", "radio", "dub", "sped", "slowed", "nightcore", "8d"}
STOP_WORDS = {"the", "a", "an", "and", "of", "in", "on", "to", "de", "la", "el", "los", "las", "y",
              "le", "les", "et", "du", "des", "feat", "ft", "featuring", "with", "con", "no", "op"}

CSV_COLUMNS = {
    "title": ["track name", "title", "name", "song", "track", "song name", "nombre", "titulo", "título"],
    "artist": ["artist name(s)", "artist name", "artists", "artist", "artista", "artistas"],
    "album": ["album name", "album", "álbum"],
    "duration": ["duration (ms)", "duration_ms", "track duration (ms)", "duration", "duración", "duracion"],
    "date": ["release date", "album release date", "year", "date", "año"],
    "isrc": ["isrc"],
    "popularity": ["popularity"],
    "uri": ["track uri", "spotify uri", "uri", "spotify url", "track url"],
}


# ---- names -----------------------------------------------------------------

def norm(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def split_artists(artist):
    parts = re.split(r"\s*(?:;|,|&| feat\.? | ft\.? | featuring | x )\s*", artist or "", flags=re.I)
    return [p.strip() for p in parts if p.strip()]


def first_artist(artist):
    parts = split_artists(artist)
    return parts[0] if parts else (artist or "").strip()


def core_title(title):
    """Title without '(feat. X)', '[...]' and ' - 2011 Remaster' style suffixes."""
    title = re.sub(r"[\(\[].*?[\)\]]", " ", title or "")
    title = re.split(r"\s+-\s+", title)[0]
    return norm(title)


def track_key(artist, title):
    return f"{norm(first_artist(artist))}|{core_title(title) or norm(title)}"


def safe_name(text, fallback="Unknown"):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(text or "")).strip().strip(".")
    return text[:120] or fallback


# ---- CSV -------------------------------------------------------------------

def read_csv(path):
    """Return the playlist rows of a CSV as dicts: artist, title, album, duration_ms, year, isrc."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        header = f.readline()
        f.seek(0)
        # standard CSV quoting; only the delimiter is guessed (csv.Sniffer misreads "" quotes)
        delimiter = max(",;\t", key=header.count)
        rows = list(csv.DictReader(f, delimiter=delimiter))
    if not rows:
        return []
    header = {h.lower().strip(): h for h in rows[0].keys() if h}
    col = {k: next((header[c] for c in names if c in header), None) for k, names in CSV_COLUMNS.items()}
    if not col["title"] or not col["artist"]:
        raise ValueError(f"no artist/title columns: {list(rows[0].keys())}")

    def get(row, name):
        return (row.get(col[name]) or "").strip() if col[name] else ""

    out = []
    for row in rows:
        artist, title = get(row, "artist"), get(row, "title")
        if not artist or not title or "undefined" in (artist.lower(), title.lower()):
            continue
        raw, dur = get(row, "duration"), 0
        if ":" in raw:
            parts = [int(p) for p in raw.split(":") if p.isdigit()]
            dur = sum(v * 60 ** i for i, v in enumerate(reversed(parts))) * 1000
        elif re.fullmatch(r"\d+(\.\d+)?", raw):
            dur = float(raw)
            dur = int(dur if dur > 10000 else dur * 1000)
        year = re.match(r"\d{4}", get(row, "date"))
        pop = get(row, "popularity")
        out.append({"artist": artist, "title": title, "album": get(row, "album"), "duration_ms": dur,
                    "year": int(year.group()) if year else 0, "isrc": get(row, "isrc"),
                    "popularity": int(pop) if pop.isdigit() else 0, "uri": spotify_url(get(row, "uri"))})
    return out


def spotify_url(value):
    """spotify:track:ID or an open.spotify.com link -> https://open.spotify.com/track/ID ('' if none)."""
    m = re.search(r"track[:/]([A-Za-z0-9]{22})", value or "")
    return f"https://open.spotify.com/track/{m.group(1)}" if m else ""


# ---- matching ----------------------------------------------------------------

def search_queries(track):
    artist = norm(first_artist(track["artist"]))
    title = core_title(track["title"]) or norm(track["title"])
    words = [w for w in title.split() if len(w) > 1]
    queries = [" ".join([artist] + words)]
    if len(words) >= 2:
        queries.append(" ".join(words))
    return queries


QUALITIES = {
    "fit": "MP3 320 preferred, stored as AAC sized so the whole collection fits the size limit",
    "320": "MP3 320 preferred, stored as MP3 320",
    "flac": "FLAC preferred, stored as downloaded",
}
FIT_STEPS = (128, 160, 192, 224, 256)


def fit_bitrate(lib, max_gb):
    """Highest AAC bitrate at which every song not on the iPod fits in max_gb."""
    seconds = sum((t.get("duration_ms") or 240000) / 1000 for t in lib["tracks"].values()
                  if t["status"] != "on_ipod")
    if not seconds:
        return FIT_STEPS[-1]
    limit = max_gb * 1e9 * 8 / seconds / 1000 * 0.97
    return max([b for b in FIT_STEPS if b <= limit] or [FIT_STEPS[0]])


def score_result(track, path, size, attrs, quality="fit"):
    """Relevance score of a Soulseek result for this track, or None if it is not the exact song.
    Returns (duration matches, album matches, preferred format)."""
    path = path.replace("/", "\\")
    fname = path.rsplit("\\", 1)[-1]
    ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
    if ext not in AUDIO_EXT:
        return None

    fwords = set(norm(fname.rsplit(".", 1)[0]).split())
    pwords = set(norm(path).split())
    title = core_title(track["title"]) or norm(track["title"])
    need = [w for w in title.split() if w not in STOP_WORDS] or title.split()
    if not need:
        return None
    hits = sum(w in fwords for w in need)
    dur = attrs.get(1) or 0
    want = (track.get("duration_ms") or 0) / 1000
    dur_ok = bool(dur and want and abs(dur - want) <= 3)
    if dur and want and not dur_ok:
        return None                       # different length: not the same recording
    if hits < len(need) and not (dur_ok and hits >= max(1, round(len(need) * 0.8))):
        return None

    artist_words = [w for a in split_artists(track["artist"]) for w in norm(a).split() if len(w) > 2]
    if artist_words and not any(w in pwords for w in artist_words):
        return None

    asked = set(norm(track["title"]).split()) | set(norm(track.get("album")).split())
    if (VERSION_WORDS & fwords) - asked:
        return None                       # live / remix / instrumental ... not requested

    bitrate = attrs.get(0) or 0
    if ext in LOSSLESS_EXT or (ext == "m4a" and bitrate >= 600):
        lossless = 1
    else:
        if not bitrate and dur:
            bitrate = int(size * 8 / 1000 / dur)
        if bitrate < 310 or attrs.get(2):     # only constant MP3/AAC 320
            return None
        lossless = 0

    album_words = [w for w in norm(track.get("album")).split() if w not in STOP_WORDS]
    album_match = bool(album_words) and all(w in pwords for w in album_words)
    preferred = lossless if quality == "flac" else 1 - lossless
    return (dur_ok, album_match, preferred)


# ---- library -----------------------------------------------------------------

def load_library():
    try:
        with open(LIBRARY_JSON, encoding="utf-8") as f:
            lib = json.load(f)
    except (OSError, ValueError):
        lib = {}
    lib.setdefault("tracks", {})
    lib.setdefault("playlists", {})
    return lib


def save_library(lib):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = LIBRARY_JSON + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, LIBRARY_JSON)


def album_folder(library_dir, track):
    return os.path.join(library_dir, safe_name(first_artist(track["artist"])),
                        safe_name(track.get("album") or "Singles"))


# ---- files: tags and covers ------------------------------------------------------

def probe(path):
    out = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams",
                          path], capture_output=True, text=True)
    info = json.loads(out.stdout or "{}")
    fmt = info.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    audio = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
    for k, v in (audio.get("tags") or {}).items():
        tags.setdefault(k.lower(), v)
    has_cover = any(s.get("codec_type") == "video" for s in info.get("streams", []))
    return {"tags": tags, "duration": float(fmt.get("duration") or 0),
            "bitrate": int(int(audio.get("bit_rate") or fmt.get("bit_rate") or 0) / 1000),
            "samplerate": int(audio.get("sample_rate") or 44100), "has_cover": has_cover}


def fetch_cover(artist, album, dest):
    """Album art from the iTunes Search API (1000x1000). Returns True if saved."""
    if not album:
        return False
    query = urllib.parse.urlencode({"term": f"{first_artist(artist)} {album}", "entity": "album", "limit": 5})
    try:
        with urllib.request.urlopen(f"https://itunes.apple.com/search?{query}", timeout=15) as r:
            results = json.load(r).get("results", [])
    except (OSError, ValueError):
        return False
    want = norm(album)
    best = next((x for x in results if norm(x.get("collectionName")).startswith(want[:20])), None)
    best = best or (results[0] if results else None)
    if not best or not best.get("artworkUrl100"):
        return False
    url = best["artworkUrl100"].replace("100x100bb", "1000x1000bb")
    try:
        with urllib.request.urlopen(url, timeout=30) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
        return os.path.getsize(dest) > 1000
    except OSError:
        return False


def needs_encoding(path, quality, bitrate):
    ext = path.rsplit(".", 1)[-1].lower()
    if quality == "flac":
        return False
    if quality == "320":
        return ext != "mp3"
    if ext not in ("m4a", "mp3", "aac"):
        return True
    return probe(path)["bitrate"] > bitrate + 40      # fit: bigger than the target size


def encode(path, quality, bitrate):
    """Re-encode a library file for the chosen quality, keeping tags and cover. Returns the new path."""
    if not needs_encoding(path, quality, bitrate):
        return path
    base = path.rsplit(".", 1)[0]
    if quality == "320":
        dest, codec = base + ".mp3", ["-c:a", "libmp3lame", "-b:a", "320k", "-id3v2_version", "3"]
    else:
        dest, codec = base + ".m4a", ["-c:a", "aac", "-b:a", f"{bitrate}k"]
    tmp = dest + ".part" + dest[-4:]
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", path, "-map", "0:a:0", "-map", "0:v:0?", "-map_metadata", "0",
           *codec, "-c:v", "copy", "-disposition:v", "attached_pic", tmp]
    if subprocess.run(cmd).returncode != 0:
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", path, "-map", "0:a:0", "-map_metadata", "0", *codec, tmp]
        if subprocess.run(cmd).returncode != 0:
            if os.path.exists(tmp):
                os.remove(tmp)
            return path
    os.replace(tmp, dest)
    if dest != path:
        os.remove(path)
    return dest


def write_playlists(lib, library_dir):
    """For every CSV: a folder <library>/Playlists/<name>/ with its songs in CSV order (hard links, so a
    song in several playlists takes its space once) and a <name>.m3u8 playlist file."""
    folder = os.path.join(library_dir, "Playlists")
    os.makedirs(folder, exist_ok=True)
    for name, pl in lib["playlists"].items():
        pdir = os.path.join(folder, safe_name(name))
        want = {}
        lines = ["#EXTM3U", f"#PLAYLIST:{name}"]
        for pos, key in enumerate(pl["keys"], 1):
            t = lib["tracks"].get(key)
            if t and t.get("file") and os.path.isfile(t["file"]):
                ext = t["file"].rsplit(".", 1)[-1]
                want[safe_name(f"{pos:03d} {t['artist'].replace(';', ', ')} - {t['title']}") + "." + ext] = t["file"]
                lines.append(f"#EXTINF:{int((t.get('duration_ms') or 0) / 1000)},{t['artist']} - {t['title']}")
                lines.append(os.path.relpath(t["file"], folder))
        if want or os.path.isdir(pdir):
            os.makedirs(pdir, exist_ok=True)
            for fn in os.listdir(pdir):
                p = os.path.join(pdir, fn)
                if fn not in want or not os.path.samefile(p, want[fn]):
                    os.remove(p)
            for fn, src in want.items():
                p = os.path.join(pdir, fn)
                if not os.path.exists(p):
                    try:
                        os.link(src, p)
                    except OSError:
                        os.symlink(src, p)
        path = os.path.join(folder, safe_name(name) + ".m3u8")
        text = "\n".join(lines) + "\n"
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    continue
        except OSError:
            pass
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


def import_download(src, library_dir, track, quality="flac", bitrate=192):
    """Move a finished download into Artist/Album/, fix its tags from the CSV, embed the cover and
    encode it for the chosen quality. Returns (file, cover)."""
    folder = album_folder(library_dir, track)
    os.makedirs(folder, exist_ok=True)
    info = probe(src)
    ext = src.rsplit(".", 1)[-1].lower()
    tn = re.match(r"\d+", info["tags"].get("track", "") or "")
    prefix = f"{int(tn.group()):02d} " if tn else ""
    dest = os.path.join(folder, safe_name(f"{prefix}{track['title']}") + "." + ext)

    cover = os.path.join(folder, "cover.jpg")
    if not os.path.isfile(cover):
        if info["has_cover"]:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-an", "-frames:v", "1", cover])
        if not os.path.isfile(cover) or os.path.getsize(cover) < 1000:
            if not fetch_cover(track["artist"], track.get("album"), cover) and os.path.isfile(cover):
                os.remove(cover)
    have_cover = os.path.isfile(cover)

    meta = {"artist": ", ".join(split_artists(track["artist"])) or track["artist"], "title": track["title"],
            "album": track.get("album") or "", "album_artist": first_artist(track["artist"])}
    if track.get("year"):
        meta["date"] = str(track["year"])
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src]
    embed = have_cover and not info["has_cover"] and ext in ("flac", "mp3", "m4a")
    if embed:
        cmd += ["-i", cover, "-map", "0:a", "-map", "1:0", "-disposition:v", "attached_pic"]
    else:
        cmd += ["-map", "0"]
    cmd += ["-c", "copy", "-map_metadata", "0"]
    for k, v in meta.items():
        cmd += ["-metadata", f"{k}={v}"]
    tmp = dest + ".part." + ext
    cmd.append(tmp)
    if subprocess.run(cmd).returncode == 0 and os.path.getsize(tmp) > 0:
        os.replace(tmp, dest)
        os.remove(src)
    else:                                  # tagging failed: keep the file as it came
        if os.path.exists(tmp):
            os.remove(tmp)
        shutil.move(src, dest)
    return encode(dest, quality, bitrate), (cover if have_cover else "")


# ---- iPod ------------------------------------------------------------------------

def find_ipod():
    base = os.path.join("/media", os.environ.get("USER") or os.path.basename(HOME))
    for root in (base, "/run/media/" + (os.environ.get("USER") or "")):
        if os.path.isdir(root):
            for d in sorted(os.listdir(root)):
                p = os.path.join(root, d)
                if os.path.isfile(os.path.join(p, "iPod_Control", "iTunes", "iTunesDB")):
                    return p
    return None


# USB product id -> a model number libgpod knows (only used when SysInfo has none)
USB_MODELS = {"1261": "xB029", "1260": "xA978", "1262": "xA978", "1263": "xA978", "1209": "xA003"}


def usb_props(mount):
    try:
        dev = subprocess.run(["findmnt", "-no", "SOURCE", mount], capture_output=True, text=True).stdout.strip()
        out = subprocess.run(["udevadm", "info", "-q", "property", "-n", dev],
                             capture_output=True, text=True).stdout
    except OSError:
        return {}
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def ipod_env(mount):
    """iPod Classic signs its database with the FireWire GUID, which is its USB serial number."""
    props = usb_props(mount)
    serial = props.get("ID_SERIAL_SHORT", "").strip()
    env = dict(os.environ)
    if len(serial) == 16:
        env["IPOD_FWGUID"] = "0x" + serial
    model = USB_MODELS.get(props.get("ID_MODEL_ID", "").lower())
    if model:
        env["IPOD_MODEL"] = model
    return env


def ipod_tracks(mount):
    """{dbid: (artist, title)} for every track on the iPod."""
    out = subprocess.run([IPODTOOL, "list", mount], capture_output=True, text=True, timeout=300)
    tracks = {}
    for line in out.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            tracks[parts[0]] = (parts[1], parts[2])
    return tracks


class IpodIndex:
    """Finds a song already on the iPod. Titles stored on the iPod may be cut at 30 characters."""

    def __init__(self, tracks):
        self.by_artist = {}
        for dbid, (artist, title) in tracks.items():
            t = core_title(title) or norm(title)
            self.by_artist.setdefault(norm(artist), []).append((t, dbid))

    def find(self, artist, title):
        a = norm(first_artist(artist))
        want = core_title(title) or norm(title)
        if not a or not want:
            return None
        for ia, titles in self.by_artist.items():
            if not ia or not (a == ia or ia.startswith(a + " ") or a.startswith(ia + " ")
                              or f" {a} " in f" {ia} "):
                continue
            for t, dbid in titles:
                if t == want or (len(t) >= 20 and want.startswith(t)) or (len(want) >= 20 and t.startswith(want)):
                    return dbid
        return None
