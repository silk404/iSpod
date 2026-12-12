"""CSV to iPod: Soulseek downloads (FLAC first) straight onto the iPod."""

import csv
import json
import os
import re
import subprocess
import threading
import time
import unicodedata

from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin

HOME = os.path.expanduser("~")
WATCH_DIR = os.path.join(HOME, "iPod-CSV")
DATA = os.path.join(HOME, ".local", "share", "ipodsync")
JOBS = os.path.join(DATA, "jobs")
TOOLS = os.path.join(HOME, ".local", "opt", "ipodsync")
IPODTOOL = os.path.join(TOOLS, "ipodtool")
SYNC = os.path.join(TOOLS, "ipodsync.py")

SEARCH_WAIT = 12        # seconds to collect results for one search
SEARCH_GAP = 4          # pause between searches (avoid flooding the server)
QUEUE_PATIENCE = 15 * 60  # remote queue: try the next user after this long
MAX_CANDIDATES = 8

OK_EXT = {"flac", "alac", "wav", "aif", "aiff", "ape", "wv", "m4a", "mp3", "aac"}
LOSSLESS_EXT = {"flac", "alac", "wav", "aif", "aiff", "ape", "wv"}
BAD_WORDS = {"live", "remix", "instrumental", "karaoke", "cover", "acapella", "edit", "rmx", "demo"}
ACTIVE = {"Queued", "Getting status", "Transferring", "Finished"}

COLS = {
    "title": ["track name", "title", "name", "song", "track", "song name", "nombre"],
    "artist": ["artist name(s)", "artist name", "artists", "artist", "artista"],
    "album": ["album name", "album", "álbum"],
    "duration": ["duration (ms)", "duration_ms", "track duration (ms)", "duration", "duración"],
}


def norm(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def core_title(title):
    """Title without '(feat ...)', '[...]' and ' - 2011 Remaster' style suffixes."""
    title = re.sub(r"[\(\[].*?[\)\]]", " ", title or "")
    title = re.split(r"\s+-\s+", title)[0]
    return norm(title)


def first_artist(artist):
    return re.split(r"\s*(?:,|;|&| feat\.? | ft\.? | x )\s*", artist or "", flags=re.I)[0].strip()


def ipod_mount():
    base = "/media/" + os.environ.get("USER", "j")
    if os.path.isdir(base):
        for d in sorted(os.listdir(base)):
            p = os.path.join(base, d)
            if os.path.isfile(os.path.join(p, "iPod_Control", "iTunes", "iTunesDB")):
                return p
    return None


def read_csv(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.DictReader(f, dialect=dialect))
    if not rows:
        return []
    header = {h.lower().strip(): h for h in rows[0].keys() if h}
    pick = {k: next((header[c] for c in cands if c in header), None) for k, cands in COLS.items()}
    if not pick["title"] or not pick["artist"]:
        raise ValueError(f"no encuentro columnas de artista/título en: {list(rows[0].keys())}")
    tracks = []
    for r in rows:
        title, artist = (r.get(pick["title"]) or "").strip(), (r.get(pick["artist"]) or "").strip()
        if not title or not artist:
            continue
        dur = 0
        raw = (r.get(pick["duration"]) or "").strip() if pick["duration"] else ""
        if raw:
            if ":" in raw:
                parts = [int(p) for p in raw.split(":") if p.isdigit()]
                dur = sum(v * 60 ** i for i, v in enumerate(reversed(parts))) * 1000
            elif raw.replace(".", "").isdigit():
                dur = float(raw)
                dur = int(dur if dur > 10000 else dur * 1000)
        tracks.append({"artist": artist, "title": title,
                       "album": (r.get(pick["album"]) or "").strip() if pick["album"] else "",
                       "duration_ms": dur, "status": "pending"})
    return tracks


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.commands = {
            "ipod": {"callback": self.ipod_command, "description": "Descargar un CSV al iPod",
                     "parameters": ["<archivo.csv>"]},
            "ipodstatus": {"callback": self.status_command, "description": "Progreso CSV → iPod"},
        }
        self.jobs = {}            # name -> job dict
        self.search = None        # {"token", "job", "idx", "start", "results"}
        self.last_search = 0
        self.last_check = 0
        self.last_watch = 0
        self.syncing = False
        self.timer = None
        self.ipod_index = None

    # ---- lifecycle -------------------------------------------------------

    def loaded_notification(self):
        os.makedirs(WATCH_DIR, exist_ok=True)
        os.makedirs(JOBS, exist_ok=True)
        for fn in os.listdir(JOBS):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(JOBS, fn), encoding="utf-8") as f:
                        job = json.load(f)
                    self.jobs[job["name"]] = job
                    for t in job["tracks"]:
                        if t["status"] == "searching":
                            t["status"] = "pending"
                except (OSError, ValueError, KeyError):
                    pass
        events.connect("file-search-response", self.on_search_response)
        self.timer = events.schedule(delay=1, callback=self.tick, repeat=True)
        self.log("listo. Tirá un CSV en %s o usá /ipod <archivo.csv>", (WATCH_DIR,))

    def disable(self):
        events.disconnect("file-search-response", self.on_search_response)
        if self.timer:
            events.cancel_scheduled(self.timer)
        for job in self.jobs.values():
            self.save(job)

    # ---- commands --------------------------------------------------------

    def ipod_command(self, args, **_unused):
        path = os.path.expanduser(args.strip().strip("'\""))
        if not os.path.isfile(path):
            self.output(f"No existe: {path}")
            return
        self.start_job(path)

    def status_command(self, _args, **_unused):
        if not self.jobs:
            self.output("No hay ningún CSV cargado.")
        for job in self.jobs.values():
            self.output(f"{job['name']}: {self.summary(job)}")

    # ---- jobs ------------------------------------------------------------

    def summary(self, job):
        counts = {}
        for t in job["tracks"]:
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        names = {"on_ipod": "ya en el iPod", "downloaded": "descargadas (falta pasar)",
                 "queued": "descargando", "pending": "por buscar", "searching": "buscando",
                 "notfound": "no encontradas"}
        return ", ".join(f"{v} {names.get(k, k)}" for k, v in counts.items())

    def save(self, job):
        path = os.path.join(JOBS, job["name"] + ".json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)

    def load_ipod_index(self):
        mount = ipod_mount()
        if not mount:
            return None
        try:
            out = subprocess.run([IPODTOOL, "list", mount], capture_output=True, text=True, timeout=120).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        index = {}
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2:
                index.setdefault(norm(parts[0]), []).append(core_title(parts[1]) or norm(parts[1]))
        return index

    def on_ipod(self, index, track):
        a = norm(first_artist(track["artist"]))
        title = core_title(track["title"])
        for ia, titles in index.items():
            if not ia or not (a == ia or a in ia or ia in a):
                continue
            for it in titles:
                if len(it) >= 4 and (title.startswith(it) or it.startswith(title)):
                    return True
        return False

    def start_job(self, csv_path):
        name = os.path.splitext(os.path.basename(csv_path))[0]
        try:
            tracks = read_csv(csv_path)
        except (OSError, ValueError) as err:
            self.log("no pude leer %s: %s", (csv_path, err))
            return
        old = self.jobs.get(name)
        if old:  # keep progress of songs we already handled
            done = {(norm(t["artist"]), norm(t["title"])): t for t in old["tracks"]}
            for i, t in enumerate(tracks):
                prev = done.get((norm(t["artist"]), norm(t["title"])))
                if prev and prev["status"] != "notfound":
                    tracks[i] = prev
        job = {"name": name, "csv": csv_path, "mtime": os.path.getmtime(csv_path),
               "folder": os.path.join(self.core.downloads.get_default_download_folder(), "iPod", name),
               "tracks": tracks}

        self.ipod_index = self.load_ipod_index()
        skipped = 0
        if self.ipod_index is not None:
            for t in tracks:
                if t["status"] == "pending" and self.on_ipod(self.ipod_index, t):
                    t["status"] = "on_ipod"
                    skipped += 1
        else:
            self.log("iPod no conectado: no puedo saltear las que ya tenés hasta que lo enchufes")
        for t in tracks:  # already downloaded earlier
            if t["status"] == "downloaded" and not os.path.isfile(t.get("file", "")):
                t["status"] = "pending"

        self.jobs[name] = job
        self.save(job)
        pending = sum(t["status"] == "pending" for t in tracks)
        self.log("%s: %d canciones, %d ya están en el iPod, %d para buscar en FLAC",
                 (name, len(tracks), skipped, pending))

    # ---- main loop -------------------------------------------------------

    def tick(self):
        now = time.monotonic()

        if now - self.last_watch > 20:
            self.last_watch = now
            self.watch_folder()

        if self.syncing:
            return

        from pynicotine.slskmessages import UserStatus
        online = self.core.users.login_status != UserStatus.OFFLINE

        if self.search and now - self.search["start"] > SEARCH_WAIT:
            self.finish_search()
        elif online and not self.search and now - self.last_search > SEARCH_GAP:
            self.next_search()

        if now - self.last_check > 15:
            self.last_check = now
            if online:
                self.check_downloads()
            self.maybe_sync()

    def watch_folder(self):
        try:
            files = [f for f in os.listdir(WATCH_DIR) if f.lower().endswith(".csv")]
        except OSError:
            return
        for fn in files:
            path = os.path.join(WATCH_DIR, fn)
            name = os.path.splitext(fn)[0]
            job = self.jobs.get(name)
            if job is None or os.path.getmtime(path) > job.get("mtime", 0):
                self.start_job(path)

    # ---- searching -------------------------------------------------------

    def next_search(self):
        for job in self.jobs.values():
            for idx, t in enumerate(job["tracks"]):
                if t["status"] == "pending":
                    t["status"] = "searching"
                    query = f"{first_artist(t['artist'])} {core_title(t['title'])}"
                    self.core.search.do_search(query, "global", switch_page=False)
                    self.search = {"token": self.core.search.token, "job": job["name"], "idx": idx,
                                   "start": time.monotonic(), "results": []}
                    self.last_search = time.monotonic()
                    return

    def on_search_response(self, msg):
        if not self.search or msg.token != self.search["token"] or not msg.list:
            return
        for _code, name, size, _ext, attrs in msg.list:
            self.search["results"].append({
                "user": msg.username, "path": name, "size": size, "attrs": dict(attrs or {}),
                "free": bool(msg.freeulslots), "speed": msg.ulspeed or 0, "queue": msg.inqueue or 0})

    def score(self, track, r):
        path = norm(r["path"].replace("\\", " "))
        fname = r["path"].rsplit("\\", 1)[-1]
        ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
        if ext not in OK_EXT:
            return None
        words = set(path.split())
        title_words = core_title(track["title"]).split()
        if not title_words or not all(w in words for w in title_words):
            return None
        artist_words = norm(first_artist(track["artist"])).split()
        if artist_words and not any(w in words for w in artist_words if len(w) > 1):
            return None
        wanted = set(norm(track["title"]).split())
        fwords = set(norm(fname).split())
        if (BAD_WORDS & fwords) - wanted:
            return None
        attrs = r["attrs"]
        dur = attrs.get(1)
        if dur and track.get("duration_ms") and abs(dur - track["duration_ms"] / 1000) > 6:
            return None
        bitrate = attrs.get(0) or 0
        if ext in LOSSLESS_EXT or (ext == "m4a" and bitrate >= 600):
            quality = 3000 + (attrs.get(5) or 16) * 10 + (attrs.get(4) or 44100) / 10000
        else:
            if bitrate and bitrate < 128:
                return None
            quality = bitrate or (r["size"] * 8 / 1000 / dur if dur else 192)
        return (quality, r["free"], -r["queue"], r["speed"])

    def finish_search(self):
        s, self.search = self.search, None
        self.core.search.remove_search(s["token"])
        job = self.jobs.get(s["job"])
        if not job:
            return
        track = job["tracks"][s["idx"]]
        ranked = []
        seen = set()
        for r in s["results"]:
            sc = self.score(track, r)
            if sc and (r["user"], r["path"]) not in seen:
                seen.add((r["user"], r["path"]))
                ranked.append((sc, r))
        ranked.sort(key=lambda x: x[0], reverse=True)
        # Lossy only if there is no lossless at all; under 192 kbps only as last resort.
        cands = [{"user": r["user"], "path": r["path"], "size": r["size"], "attrs": r["attrs"]}
                 for _sc, r in ranked[:MAX_CANDIDATES]]
        if not cands:
            track["status"] = "notfound"
            self.log("no encontrada: %s - %s", (track["artist"], track["title"]))
            self.save(job)
            return
        track["candidates"] = cands
        self.enqueue(job, track)

    def enqueue(self, job, track):
        if not track.get("candidates"):
            track["status"] = "notfound"
            self.log("no encontrada (ningún usuario la pasó): %s - %s", (track["artist"], track["title"]))
            self.save(job)
            return
        c = track["candidates"].pop(0)
        track.update(status="queued", user=c["user"], vpath=c["path"], queued_at=time.time())
        attrs = {int(k): v for k, v in c["attrs"].items()}
        self.core.downloads.enqueue_download(c["user"], c["path"], folder_path=job["folder"],
                                             size=c["size"], file_attributes=attrs)
        kind = c["path"].rsplit(".", 1)[-1].upper()
        self.log("bajando %s - %s (%s de %s)", (track["artist"], track["title"], kind, c["user"]))
        self.save(job)

    # ---- downloads -------------------------------------------------------

    def download_finished_notification(self, user, virtual_path, real_path):
        for job in self.jobs.values():
            for t in job["tracks"]:
                if t["status"] == "queued" and t.get("user") == user and t.get("vpath") == virtual_path:
                    t.update(status="downloaded", file=real_path)
                    self.save(job)
                    return

    def check_downloads(self):
        transfers = self.core.downloads.transfers
        for job in self.jobs.values():
            changed = False
            for t in job["tracks"]:
                if t["status"] != "queued":
                    continue
                tr = transfers.get(t["user"] + t["vpath"])
                status = tr.status if tr else None
                waited = time.time() - t.get("queued_at", time.time())
                stuck = status == "Queued" and waited > QUEUE_PATIENCE and t.get("candidates")
                if status == "Finished":
                    real = os.path.join(tr.folder_path, t["vpath"].rsplit("\\", 1)[-1])
                    if os.path.isfile(real):
                        t.update(status="downloaded", file=real)
                        changed = True
                    continue
                if status not in ACTIVE or stuck:
                    if tr is not None:
                        self.core.downloads.abort_downloads([tr])
                        self.core.downloads.clear_downloads([tr])
                    self.enqueue(job, t)
                    changed = True
            if changed:
                self.save(job)

    # ---- iPod sync -------------------------------------------------------

    def maybe_sync(self):
        mount = ipod_mount()
        if not mount:
            return
        for job in self.jobs.values():
            busy = any(t["status"] in ("pending", "searching", "queued") for t in job["tracks"])
            ready = any(t["status"] == "downloaded" for t in job["tracks"])
            if ready and not busy:
                self.run_sync(job)
                return

    def run_sync(self, job):
        self.syncing = True
        self.save(job)
        self.log("pasando %s al iPod…", (job["name"],))
        path = os.path.join(JOBS, job["name"] + ".json")

        def work():
            try:
                proc = subprocess.run(["python3", SYNC, path], capture_output=True, text=True)
                out = (proc.stdout + proc.stderr).strip().splitlines()
            except OSError as err:
                out = [str(err)]
            events.invoke_main_thread(self.sync_done, job["name"], path, out)

        threading.Thread(target=work, daemon=True).start()

    def sync_done(self, name, path, out):
        try:
            with open(path, encoding="utf-8") as f:
                self.jobs[name] = json.load(f)
        except (OSError, ValueError):
            pass
        for line in out[-3:]:
            if not line.startswith("added\t"):
                self.log("%s", (line,))
        self.log("%s: %s", (name, self.summary(self.jobs[name])))
        self.syncing = False
