"""iSpod: playlist CSVs -> Soulseek (exact song, FLAC first) -> music library -> iPod."""

import copy
import os
import shutil
import threading
import time

from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin
from pynicotine.slskmessages import UserStatus

import ispod_common as c
import ipodsync

SEARCH_WAIT = 12            # seconds collecting results of one search
SEARCH_GAP = 3              # pause between searches
QUEUE_PATIENCE = 20 * 60    # a remote queue longer than this: try the next user
MAX_ACTIVE = 15             # songs downloading at the same time
MAX_CANDIDATES = 10
ACTIVE = {"Queued", "Getting status", "Transferring"}


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.settings = {
            "csv_folder": os.path.join(c.HOME, "iPod-CSV"),
            "library_folder": os.path.join(c.HOME, "Music", "iSpod"),
            "min_free_gb": 5,
            "auto_sync": True,
            "skip_on_ipod": True,
        }
        self.metasettings = {
            "csv_folder": {"description": "Folder with the playlist CSV files", "type": "file", "chooser": "folder"},
            "library_folder": {"description": "Music library folder (Artist/Album)", "type": "file",
                               "chooser": "folder"},
            "min_free_gb": {"description": "Pause downloads when free disk space drops below (GB)", "type": "int",
                            "minimum": 1},
            "auto_sync": {"description": "Copy to the iPod automatically when it is plugged in", "type": "bool"},
            "skip_on_ipod": {"description": "Do not download songs already on the iPod", "type": "bool"},
        }
        self.commands = {
            "ispod": {"callback": self.ispod_command, "description": "iSpod: status | sync | scan | retry",
                      "parameters": ["[status|sync|scan|retry]"]},
        }
        self.lib = None
        self.search = None
        self.last_search = 0
        self.timers = []
        self.dirty = False
        self.busy_sync = False
        self.importing = set()
        self.ipod_mount = None
        self.ipod_index = None
        self.paused_for_space = False
        self.csv_mtimes = {}
        self.new_since_sync = False

    # ---- lifecycle ---------------------------------------------------------

    def loaded_notification(self):
        os.makedirs(self.settings["csv_folder"], exist_ok=True)
        os.makedirs(self.settings["library_folder"], exist_ok=True)
        self.lib = c.load_library()
        for t in self.lib["tracks"].values():
            if t["status"] == "searching":
                t["status"] = "pending"
        events.connect("file-search-response", self.on_search_response)
        self.timers = [events.schedule(delay=1, callback=self.tick_search, repeat=True),
                       events.schedule(delay=15, callback=self.tick_slow, repeat=True)]
        self.log("ready. CSV: %s  Music: %s", (self.settings["csv_folder"], self.settings["library_folder"]))
        self.tick_slow()

    def disable(self):
        events.disconnect("file-search-response", self.on_search_response)
        for t in self.timers:
            events.cancel_scheduled(t)
        if self.search:
            self.core.search.remove_search(self.search["token"])
        self.save(force=True)

    def shutdown_notification(self):
        self.save(force=True)

    def save(self, force=False):
        if self.lib is not None and (self.dirty or force):
            c.save_library(self.lib)
            self.dirty = False

    # ---- command -----------------------------------------------------------

    def ispod_command(self, args, **_unused):
        arg = (args or "status").strip().lower()
        if arg == "sync":
            self.start_sync(force=True)
        elif arg == "scan":
            self.csv_mtimes.clear()
            self.scan_csvs()
        elif arg == "retry":
            n = 0
            for t in self.lib["tracks"].values():
                if t["status"] == "notfound":
                    t["status"] = "pending"
                    n += 1
            self.dirty = True
            self.output(f"{n} songs will be searched again.")
        else:
            self.output(self.summary())

    def summary(self):
        names = {"pending": "to search", "searching": "searching", "queued": "downloading",
                 "downloaded": "in the library", "on_ipod": "already on the iPod", "notfound": "not found"}
        counts = {}
        for t in self.lib["tracks"].values():
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        parts = [f"{counts[k]} {v}" for k, v in names.items() if counts.get(k)]
        return (f"{len(self.lib['playlists'])} playlists, {len(self.lib['tracks'])} unique songs: "
                + ", ".join(parts))

    # ---- CSV -> library ----------------------------------------------------------

    def scan_csvs(self):
        folder = self.settings["csv_folder"]
        try:
            files = sorted(f for f in os.listdir(folder) if f.lower().endswith(".csv"))
        except OSError:
            return
        changed = 0
        for fn in files:
            path = os.path.join(folder, fn)
            mtime = os.path.getmtime(path)
            name = os.path.splitext(fn)[0].replace("_", " ")
            known = self.lib["playlists"].get(name)
            if self.csv_mtimes.get(path) == mtime or (known and known.get("mtime") == mtime):
                self.csv_mtimes[path] = mtime
                continue
            try:
                rows = c.read_csv(path)
            except (OSError, ValueError) as err:
                self.log("could not read %s: %s", (fn, err))
                self.csv_mtimes[path] = mtime
                continue
            keys = []
            for row in rows:
                key = c.track_key(row["artist"], row["title"])
                if key not in self.lib["tracks"]:
                    self.lib["tracks"][key] = dict(row, status="pending")
                if key not in keys:
                    keys.append(key)
            self.lib["playlists"][name] = {"csv": path, "mtime": mtime, "keys": keys}
            self.csv_mtimes[path] = mtime
            changed += 1
        if changed:
            self.dirty = True
            self.mark_on_ipod()
            self.log("%d playlists read. %s", (changed, self.summary()))

    def mark_on_ipod(self):
        if not self.settings["skip_on_ipod"] or self.ipod_index is None:
            return
        n = 0
        for t in self.lib["tracks"].values():
            if t["status"] == "pending":
                dbid = self.ipod_index.find(t["artist"], t["title"])
                if dbid:
                    t.update(status="on_ipod", ipod_dbid=dbid)
                    n += 1
        if n:
            self.dirty = True
            self.log("%d songs are already on the iPod: skipped", (n,))

    # ---- search: one song at a time --------------------------------------------

    def online(self):
        return self.core.users.login_status != UserStatus.OFFLINE

    def tick_search(self):
        now = time.monotonic()
        if self.search:
            if now - self.search["start"] >= SEARCH_WAIT:
                self.finish_search()
            return
        if not self.online() or now - self.last_search < SEARCH_GAP or self.paused_for_space:
            return
        if sum(t["status"] == "queued" for t in self.lib["tracks"].values()) >= MAX_ACTIVE:
            return
        key = next((k for k, t in self.lib["tracks"].items() if t["status"] == "pending"), None)
        if key:
            self.start_search(key, 0)

    def start_search(self, key, attempt):
        t = self.lib["tracks"][key]
        queries = c.search_queries(t)
        t["status"] = "searching"
        self.core.search.do_search(queries[attempt], "global", switch_page=False)
        self.search = {"token": self.core.search.token, "key": key, "attempt": attempt,
                       "start": time.monotonic(), "results": []}
        self.last_search = time.monotonic()

    def on_search_response(self, msg):
        s = self.search
        if not s or msg.token != s["token"] or not msg.list:
            return
        for _code, path, size, _ext, attrs in msg.list:
            s["results"].append((msg.username, path, size, dict(attrs or {}),
                                 bool(msg.freeulslots), msg.inqueue or 0, msg.ulspeed or 0))

    def finish_search(self):
        s, self.search = self.search, None
        self.core.search.remove_search(s["token"])
        t = self.lib["tracks"].get(s["key"])
        if t is None:
            return
        ranked, seen = [], set()
        for user, path, size, attrs, free, queue, speed in s["results"]:
            score = c.score_result(t, path, size, attrs)
            if score and (user, path) not in seen:
                seen.add((user, path))
                ranked.append((score + (free, -queue, speed), user, path, size, attrs))
        ranked.sort(key=lambda r: r[0], reverse=True)
        if not ranked and s["attempt"] + 1 < len(c.search_queries(t)):
            self.start_search(s["key"], s["attempt"] + 1)
            return
        t["candidates"] = [{"user": u, "path": p, "size": z, "attrs": {str(k): v for k, v in a.items()}}
                           for _sc, u, p, z, a in ranked[:MAX_CANDIDATES]]
        self.enqueue(s["key"])

    def enqueue(self, key):
        t = self.lib["tracks"][key]
        self.dirty = True
        if not t.get("candidates"):
            t["status"] = "notfound"
            t.pop("candidates", None)
            self.log("not found: %s - %s", (t["artist"], t["title"]))
            return
        cand = t["candidates"].pop(0)
        folder = os.path.join(self.core.downloads.get_default_download_folder(), "iSpod-incoming")
        t.update(status="queued", user=cand["user"], vpath=cand["path"], folder=folder, queued_at=time.time())
        self.core.downloads.enqueue_download(cand["user"], cand["path"], folder_path=folder, size=cand["size"],
                                             file_attributes={int(k): v for k, v in cand["attrs"].items()})
        kind = cand["path"].rsplit(".", 1)[-1].upper()
        self.log("downloading %s - %s [%s, %s]", (t["artist"], t["title"], kind, cand["user"]))

    # ---- downloads -> library ----------------------------------------------------

    def download_finished_notification(self, user, virtual_path, real_path):
        for key, t in self.lib["tracks"].items():
            if t["status"] == "queued" and t.get("user") == user and t.get("vpath") == virtual_path:
                self.import_file(key, real_path)
                return

    def import_file(self, key, path):
        if key in self.importing:
            return
        self.importing.add(key)
        track = copy.deepcopy(self.lib["tracks"][key])
        library = self.settings["library_folder"]

        def work():
            try:
                result = c.import_download(path, library, track)
            except Exception as err:  # keep the plugin alive whatever ffmpeg does
                result = err
            events.invoke_main_thread(self.import_done, key, result)

        threading.Thread(target=work, daemon=True).start()

    def import_done(self, key, result):
        self.importing.discard(key)
        t = self.lib["tracks"][key]
        if isinstance(result, Exception):
            self.log("error saving %s - %s: %s", (t["artist"], t["title"], result))
            t["status"] = "pending"
        else:
            t.update(status="downloaded", file=result[0], cover=result[1])
            self.new_since_sync = True
            for k in ("candidates", "user", "vpath", "folder", "queued_at"):
                t.pop(k, None)
        self.dirty = True

    def check_downloads(self):
        transfers = self.core.downloads.transfers
        for key, t in self.lib["tracks"].items():
            if t["status"] != "queued" or key in self.importing:
                continue
            tr = transfers.get(t["user"] + t["vpath"])
            status = tr.status if tr else None
            if status == "Finished":
                real = os.path.join(tr.folder_path, t["vpath"].rsplit("\\", 1)[-1])
                if os.path.isfile(real):
                    self.import_file(key, real)
                    continue
            waited = time.time() - t.get("queued_at", time.time())
            stuck = status == "Queued" and waited > QUEUE_PATIENCE and t.get("candidates")
            if status not in ACTIVE or stuck:
                if tr is not None:
                    self.core.downloads.abort_downloads([tr])
                    self.core.downloads.clear_downloads([tr])
                self.enqueue(key)

    # ---- slow loop: CSVs, disk space, iPod -----------------------------------------

    def tick_slow(self):
        self.scan_csvs()
        free_gb = shutil.disk_usage(self.settings["library_folder"]).free / 1e9
        paused = free_gb < self.settings["min_free_gb"]
        if paused != self.paused_for_space:
            self.paused_for_space = paused
            self.log("disk almost full (%.1f GB free): paused" if paused else "disk space OK (%.1f GB free): resuming", (free_gb,))
        if self.online():
            self.check_downloads()
        self.check_ipod()
        idle = not any(t["status"] in ("pending", "searching", "queued") for t in self.lib["tracks"].values())
        if self.ipod_mount and self.settings["auto_sync"] and self.new_since_sync and idle and not self.importing:
            self.start_sync()
        self.save()

    def check_ipod(self, autosync=True):
        mount = c.find_ipod()
        if mount == self.ipod_mount and autosync:
            return
        self.ipod_mount = mount
        if not mount:
            self.ipod_index = None
            return
        try:
            self.ipod_index = c.IpodIndex(c.ipod_tracks(mount))
        except (OSError, ValueError) as err:
            self.log("could not read the iPod: %s", (err,))
            return
        self.log("iPod connected at %s", (mount,))
        self.mark_on_ipod()
        if autosync and self.settings["auto_sync"]:
            self.start_sync()

    def start_sync(self, force=False):
        mount = c.find_ipod()
        if not mount:
            self.log("plug in the iPod to sync")
            return
        if self.busy_sync:
            return
        if not force and not any(t["status"] == "downloaded" and not t.get("ipod_dbid")
                                 for t in self.lib["tracks"].values()):
            return
        self.busy_sync = True
        self.new_since_sync = False
        snapshot = copy.deepcopy(self.lib)

        def work():
            msgs = []
            try:
                result = ipodsync.sync(snapshot, mount, log=msgs.append)
            except Exception as err:
                msgs.append(f"error: {err}")
                result = ({}, {})
            events.invoke_main_thread(self.sync_done, result, msgs)

        threading.Thread(target=work, daemon=True).start()

    def sync_done(self, result, msgs):
        self.busy_sync = False
        for m in msgs:
            self.log("%s", (m,))
        ipodsync.apply_result(self.lib, *result)
        self.dirty = True
        self.check_ipod(autosync=False)   # re-read what is on the iPod now
        self.save()
