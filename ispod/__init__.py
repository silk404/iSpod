"""iSpod: playlist CSVs -> Soulseek (exact song) -> music library sized to fit -> iPod."""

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
import youtube

PARALLEL_SEARCHES = 4       # searches at the same time (more gets the account throttled by the server)
SEARCH_WAIT = 8             # seconds collecting results of one search
SEARCH_GAP = 3              # minimum pause between starting two searches
MAX_ACTIVE = 200            # songs downloading at the same time
QUEUE_PATIENCE = 5 * 60     # waiting in a user's queue longer than this: try the next user
MAX_CANDIDATES = 10
ACTIVE = {"Queued", "Getting status", "Transferring"}
RETRY_EVERY = 30 * 60       # when everything was searched, retry "not found" songs this often
MAX_RETRIES = 3
STATUS_NAMES = {"pending": "to search", "searching": "searching", "queued": "downloading",
                "youtube": "downloading from YouTube Music",
                "downloaded": "in the library", "on_ipod": "already on the iPod", "notfound": "not found"}


class Plugin(BasePlugin):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.settings = {
            "csv_folder": os.path.join(c.HOME, "iPod-CSV"),
            "library_folder": os.path.join(c.HOME, "Music", "iSpod"),
            "min_free_gb": 5,
            "quality": "",             # empty: ask the user on start
            "max_library_gb": 80,
            "auto_sync": True,
            "skip_on_ipod": True,
            "youtube": True,
        }
        self.metasettings = {
            "csv_folder": {"description": "Folder with the playlist CSV files", "type": "file", "chooser": "folder"},
            "library_folder": {"description": "Music library folder (Artist/Album)", "type": "file",
                               "chooser": "folder"},
            "min_free_gb": {"description": "Pause downloads when free disk space drops below (GB)", "type": "int",
                            "minimum": 1},
            "quality": {"description": "Quality: fit = everything fits the size limit (AAC), 320 = MP3 320, "
                                       "flac = lossless", "type": "dropdown", "options": ("fit", "320", "flac")},
            "max_library_gb": {"description": "Size limit of the music library (GB)", "type": "int", "minimum": 1},
            "auto_sync": {"description": "Copy to the iPod automatically when it is plugged in", "type": "bool"},
            "skip_on_ipod": {"description": "Do not download songs already on the iPod", "type": "bool"},
            "youtube": {"description": "Also download with spotDL (YouTube Music) at the same time: least popular "
                                       "songs and songs not found on Soulseek", "type": "bool"},
        }
        self.commands = {
            "ispod": {"callback": self.ispod_command,
                      "description": "iSpod: status | quality fit|320|flac | upgrade | sync | scan | retry",
                      "parameters": ["[status|quality|upgrade|sync|scan|retry]", "[fit|320|flac]"]},
        }
        self.lib = None
        self.searches = {}          # search token -> {"key", "attempt", "start", "results"}
        self.last_search = 0
        self.timers = []
        self.dirty = False
        self.importing = set()
        self.busy_sync = False
        self.new_since_sync = False
        self.ipod_mount = None
        self.ipod_index = None
        self.paused_for_space = False
        self.csv_mtimes = {}
        self.done_times = []        # monotonic times of finished songs, for the time estimate
        self.last_retry = 0
        self.library_gb = 0.0
        self.last_size_check = 0
        self.paused_for_limit = False
        self.converting = False
        self.playlists_dirty = True
        self.yt_running = 0
        self.yt_paused_until = 0

    # ---- lifecycle -----------------------------------------------------------------

    def loaded_notification(self):
        os.makedirs(self.settings["csv_folder"], exist_ok=True)
        os.makedirs(self.settings["library_folder"], exist_ok=True)
        self.lib = c.load_library()
        for t in self.lib["tracks"].values():
            if t["status"] == "searching":
                t["status"] = "pending"
            elif t["status"] == "youtube":
                t["status"] = t.pop("yt_from", "pending")
            if t["status"] in ("pending", "notfound") and t.get("yt_tried") and not t.get("yt_tried_ok"):
                t.pop("yt_tried", None)
        if any("uri" not in t for t in self.lib["tracks"].values()):
            for pl in self.lib["playlists"].values():   # re-read the CSVs once to learn the Spotify links
                pl["mtime"] = 0
        events.connect("file-search-response", self.on_search_response)
        self.timers = [events.schedule(delay=1, callback=self.tick_search, repeat=True),
                       events.schedule(delay=15, callback=self.tick_slow, repeat=True)]
        self.log("ready. CSV: %s  Music: %s", (self.settings["csv_folder"], self.settings["library_folder"]))
        self.tick_slow()
        self.ask_quality()

    def ask_quality(self, force=False):
        """Ask the user for the quality: a window with one button per quality (and the same in the log)."""
        q = self.settings["quality"]
        advice = self.space_advice()
        self.log("%s", (advice,))
        if q in c.QUALITIES and not force:
            self.log("quality: %s (%s). Change it with /ispod quality", (q, c.QUALITIES[q]))
            return
        if not self.quality_dialog(advice):
            self.log("choose the quality: /ispod quality fit | 320 | flac")

    def quality_dialog(self, advice):
        try:
            import gc
            from pynicotine.gtkgui.widgets.dialogs import MessageDialog
            window = next(o for o in gc.get_objects() if type(o).__name__ == "MainWindow")
        except Exception:  # headless or another UI: the log line is enough
            return False
        current = self.settings["quality"]
        message = "\n".join(f"• {name}: {text}" for name, text in c.QUALITIES.items())
        message += f"\n\n{advice}" + (f"\n\nNow: {current}" if current else "")
        buttons = [(name, ("✓ " if name == current else "") + name) for name in c.QUALITIES]

        def chosen(_dialog, response, _data):
            if response in c.QUALITIES:
                self.set_quality(response)

        MessageDialog(parent=window, title="iSpod: choose the quality", message=message,
                      callback=chosen, buttons=buttons).present()
        return True

    def set_quality(self, quality):
        self.settings["quality"] = quality
        self.last_size_check = 0
        self.log("quality set to %s: %s", (quality, c.QUALITIES[quality]))

    def disable(self):
        events.disconnect("file-search-response", self.on_search_response)
        for timer in self.timers:
            events.cancel_scheduled(timer)
        for token, s in self.searches.items():
            self.core.search.remove_search(token)
            self.lib["tracks"][s["key"]]["status"] = "pending"
        self.searches.clear()
        self.save(force=True)

    def shutdown_notification(self):
        for s in self.searches.values():
            self.lib["tracks"][s["key"]]["status"] = "pending"
        self.save(force=True)

    def save(self, force=False):
        if self.lib is not None and (self.dirty or force):
            c.save_library(self.lib)
            self.dirty = False

    # ---- command -------------------------------------------------------------------

    def ispod_command(self, args, **_unused):
        parts = (args or "status").strip().lower().split()
        arg = parts[0] if parts else "status"
        if arg == "quality":
            if len(parts) < 2 or parts[1] not in c.QUALITIES:
                self.ask_quality(force=True)
                return
            self.set_quality(parts[1])
            self.output(self.summary())
            return
        if arg == "upgrade":
            n = 0
            want = f"{self.settings['quality']}:{self.bitrate()}"
            for t in self.lib["tracks"].values():
                if t["status"] == "downloaded" and t.get("encoded", "").split(":")[0] != self.settings["quality"]:
                    t["status"], t["upgrade_from"] = "pending", t.get("file")
                    n += 1
            self.dirty = True
            self.output(f"{n} songs will be downloaded again as {want.split(':')[0]}; "
                        "the old file stays until the new one arrives.")
            return
        if arg == "sync":
            self.start_sync(force=True)
        elif arg == "scan":
            self.csv_mtimes.clear()
            self.scan_csvs()
            self.output(self.summary())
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
        counts = {}
        for t in self.lib["tracks"].values():
            counts[t["status"]] = counts.get(t["status"], 0) + 1
        parts = [f"{counts[k]} {name}" for k, name in STATUS_NAMES.items() if counts.get(k)]
        lines = [f"{len(self.lib['playlists'])} playlists, {len(self.lib['tracks'])} unique songs: " + ", ".join(parts)]
        lines.append("Soulseek: " + ("connected" if self.online() else "NOT connected (server refusing login; YouTube Music continues)"))
        lines.append(f"batch: {len(self.searches)} Soulseek searches, {counts.get('queued', 0)} Soulseek downloads, "
                     f"{counts.get('youtube', 0)} YouTube Music downloads running now")
        q = self.settings["quality"]
        quality = f"fit (AAC {self.bitrate()} kbps)" if q == "fit" else (q or "NOT CHOSEN (/ispod quality)")
        lines.append(f"quality {quality}, library {self.library_gb:.1f} of {self.settings['max_library_gb']} GB")
        lines.append(self.space_advice())
        left = sum(counts.get(k, 0) for k in ("pending", "searching", "queued", "youtube"))
        now = time.monotonic()
        recent = [x for x in self.done_times if now - x < 1800]
        if left and len(recent) >= 5:
            per_min = len(recent) / (min(1800, now - recent[0]) / 60 or 1)
            minutes = left / per_min
            lines.append(f"speed {per_min:.1f} songs/min, about {int(minutes // 60)} h {int(minutes % 60)} min left")
        elif left:
            lines.append("time left: measuring, ask again in a few minutes")
        return "\n".join(lines)

    def space_advice(self):
        """Projected size of the whole collection per quality, and which one fits."""
        seconds = sum((t.get("duration_ms") or 240000) / 1000 for t in self.lib["tracks"].values()
                      if t["status"] != "on_ipod")
        room = self.room_gb()
        sizes = {"fit": room * 0.97, "320": seconds * 320 / 8 / 1e6, "flac": seconds * 1000 / 8 / 1e6}
        fits = [q for q in ("flac", "320") if sizes[q] <= room]
        best = fits[0] if fits else "fit"
        text = ", ".join(f"{q} ~{sizes[q]:.0f} GB" for q in ("flac", "320"))
        return (f"all songs: {text}; room {room:.0f} GB -> suggested: /ispod quality {best}"
                + (f" (AAC {c.fit_bitrate(self.lib, room)} kbps)" if best == "fit" else ""))

    def room_gb(self):
        """Space the library may use: the size limit, or what the disk really has, whichever is smaller."""
        free = shutil.disk_usage(self.settings["library_folder"]).free / 1e9
        return max(1, min(self.settings["max_library_gb"], self.library_gb + free - self.settings["min_free_gb"]))

    def bitrate(self):
        return c.fit_bitrate(self.lib, self.room_gb())

    # ---- CSV files -> library ----------------------------------------------------------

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
            self.csv_mtimes[path] = mtime
            try:
                rows = c.read_csv(path)
            except (OSError, ValueError) as err:
                self.log("could not read %s: %s", (fn, err))
                continue
            keys = []
            for row in rows:
                key = c.track_key(row["artist"], row["title"])
                track = self.lib["tracks"].get(key)
                if track is None:
                    self.lib["tracks"][key] = dict(row, status="pending")
                else:
                    track["popularity"] = max(track.get("popularity", 0), row["popularity"])
                    if row.get("uri"):
                        track["uri"] = row["uri"]
                if key not in keys:
                    keys.append(key)
            self.lib["playlists"][name] = {"csv": path, "mtime": mtime, "keys": keys}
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

    # ---- searching: several songs at a time, each checked for the exact version ----------

    def online(self):
        return self.core.users.login_status != UserStatus.OFFLINE

    def tick_search(self):
        now = time.monotonic()
        for token, s in list(self.searches.items()):
            if now - s["start"] >= SEARCH_WAIT:
                self.finish_search(token)

        if self.settings["quality"] not in c.QUALITIES:
            if now - getattr(self, "last_ask", 0) > 300:
                self.last_ask = now
                self.ask_quality()
            return
        if (not self.online() or self.paused_for_space or self.paused_for_limit
                or len(self.searches) >= PARALLEL_SEARCHES
                or now - self.last_search < SEARCH_GAP):
            return
        if sum(t["status"] == "queued" for t in self.lib["tracks"].values()) >= MAX_ACTIVE:
            return
        # most popular songs first: they are the ones most likely shared on Soulseek
        pending = [(t.get("popularity", 0), k) for k, t in self.lib["tracks"].items() if t["status"] == "pending"]
        if pending:
            self.start_search(max(pending)[1], 0)

    def start_search(self, key, attempt):
        t = self.lib["tracks"][key]
        t["status"] = "searching"
        self.core.search.do_search(c.search_queries(t)[attempt], "global", switch_page=False)
        token = self.core.search.token
        self.searches[token] = {"key": key, "attempt": attempt, "start": time.monotonic(), "results": []}
        self.last_search = time.monotonic()

    def on_search_response(self, msg):
        s = self.searches.get(msg.token)
        if s is None or not msg.list:
            return
        for _code, path, size, _ext, attrs in msg.list:
            s["results"].append((msg.username, path, size, dict(attrs or {}),
                                 bool(msg.freeulslots), msg.inqueue or 0, msg.ulspeed or 0))

    def finish_search(self, token):
        s = self.searches.pop(token)
        self.core.search.remove_search(token)
        t = self.lib["tracks"].get(s["key"])
        if t is None:
            return
        ranked, seen = [], set()
        for user, path, size, attrs, free, queue, speed in s["results"]:
            score = c.score_result(t, path, size, attrs, self.settings["quality"])
            if score is None or (user, path) in seen:
                continue
            seen.add((user, path))
            # exact version first, then the preferred format, then the fastest user
            dur_ok, album_match, preferred = score
            rank = (dur_ok, preferred, free, album_match, -(min(queue, 50) // 10), speed)
            ranked.append((rank, user, path, size, attrs))
        ranked.sort(key=lambda r: r[0], reverse=True)

        if not ranked and s["attempt"] + 1 < len(c.search_queries(t)):
            self.start_search(s["key"], s["attempt"] + 1)
            return
        t["candidates"] = [{"user": u, "path": p, "size": z, "attrs": {str(k): v for k, v in a.items()}}
                           for _rank, u, p, z, a in ranked[:MAX_CANDIDATES]]
        self.enqueue(s["key"])

    def enqueue(self, key):
        t = self.lib["tracks"][key]
        self.dirty = True
        if not t.get("candidates"):
            for k in ("candidates", "user", "vpath", "folder", "queued_at"):
                t.pop(k, None)
            old = t.pop("upgrade_from", None)
            if old and os.path.isfile(old):       # upgrade not found: keep the song we already have
                t.update(status="downloaded", file=old)
                return
            t["status"] = "notfound"
            self.done_times.append(time.monotonic())
            self.log("not found: %s - %s", (t["artist"], t["title"]))
            return
        cand = t["candidates"].pop(0)
        folder = os.path.join(self.core.downloads.get_default_download_folder(), "iSpod-incoming")
        t.update(status="queued", user=cand["user"], vpath=cand["path"], folder=folder, queued_at=time.time())
        self.core.downloads.enqueue_download(cand["user"], cand["path"], folder_path=folder, size=cand["size"],
                                             file_attributes={int(k): v for k, v in cand["attrs"].items()})
        kind = cand["path"].rsplit(".", 1)[-1].upper()
        self.log("downloading %s - %s [%s, %s]", (t["artist"], t["title"], kind, cand["user"]))

    # ---- finished downloads -> library ---------------------------------------------------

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
        quality, bitrate = self.settings["quality"], self.bitrate()

        def work():
            try:
                result = c.import_download(path, library, track, quality, bitrate)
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
            old = t.pop("upgrade_from", None)
            if old and old != result[0] and os.path.isfile(old):
                os.remove(old)
            t.update(status="downloaded", file=result[0], cover=result[1],
                     encoded=f"{self.settings['quality']}:{self.bitrate()}")
            for k in ("candidates", "user", "vpath", "folder", "queued_at"):
                t.pop(k, None)
            self.new_since_sync = True
            self.done_times.append(time.monotonic())
            self.playlists_dirty = True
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

    # ---- every 15 s: CSV folder, disk space, downloads, iPod ---------------------------

    def tick_slow(self):
        self.scan_csvs()
        free_gb = shutil.disk_usage(self.settings["library_folder"]).free / 1e9
        paused = free_gb < self.settings["min_free_gb"]
        if paused != self.paused_for_space:
            self.paused_for_space = paused
            self.log("disk almost full (%.1f GB free): paused" if paused
                     else "disk space OK (%.1f GB free): resuming", (free_gb,))
        self.check_library_size()
        if self.online():
            self.check_downloads()
            self.auto_retry()
        self.convert_existing()
        for _ in range(youtube.WORKERS):
            self.youtube_batch()
        if self.playlists_dirty:
            self.playlists_dirty = False
            c.write_playlists(self.lib, self.settings["library_folder"])
        self.done_times = [x for x in self.done_times if time.monotonic() - x < 3600]
        self.check_ipod()
        idle = not any(t["status"] in ("pending", "searching", "queued", "youtube")
                       for t in self.lib["tracks"].values())
        if self.ipod_mount and self.settings["auto_sync"] and self.new_since_sync and idle and not self.importing:
            self.start_sync()
        self.save()

    def youtube_batch(self):
        """spotDL batch in a thread: songs not found on Soulseek first, then the least popular ones."""
        if time.monotonic() < self.yt_paused_until:
            return
        if (self.yt_running >= youtube.WORKERS or not self.settings.get("youtube") or self.settings["quality"] not in c.QUALITIES
                or self.paused_for_space or self.paused_for_limit or not youtube.spotdl_path()):
            return
        tracks = self.lib["tracks"]
        # songs spotDL already downloaded (an earlier batch, or before a restart)
        waiting = {t["uri"]: k for k, t in tracks.items() if t.get("uri") and t["status"] in ("pending", "notfound")}
        for url, path in youtube.staged(list(waiting)).items():
            key = waiting[url]
            tracks[key].update(status="queued", source="youtube", yt_tried=True)
            self.import_file(key, path)
        lost = [k for k, t in tracks.items() if t["status"] == "notfound" and t.get("uri") and not t.get("yt_tried")]
        rare = sorted((t.get("popularity", 0), k) for k, t in tracks.items()
                      if t["status"] == "pending" and t.get("uri") and not t.get("yt_tried"))
        keys = (lost + [k for _p, k in rare])[:youtube.BATCH]
        if not keys:
            return
        for k in keys:
            tracks[k]["yt_from"] = tracks[k]["status"]
            tracks[k]["status"] = "youtube"
        self.yt_running += 1
        self.dirty = True
        urls = {tracks[k]["uri"]: k for k in keys}

        def work():
            found = youtube.download_batch(list(urls))
            events.invoke_main_thread(self.youtube_done, urls, found)

        threading.Thread(target=work, daemon=True).start()

    def youtube_done(self, urls, found):
        self.yt_running -= 1
        blocked = not found and len(urls) >= 10
        if blocked:   # YouTube refused the whole batch (bot check): songs go back, try later
            self.yt_paused_until = time.monotonic() + youtube.BLOCKED_PAUSE
            self.log("YouTube Music is blocking downloads right now: pausing it for %d min", (youtube.BLOCKED_PAUSE // 60,))
        for url, key in urls.items():
            t = self.lib["tracks"][key]
            if not blocked:
                t["yt_tried"] = True
            previous = t.pop("yt_from", "pending")
            if url in found:
                t["yt_tried_ok"] = True
                t["status"] = "queued"          # importing
                t["source"] = "youtube"
                self.import_file(key, found[url])
            else:
                t["status"] = previous
        self.log("YouTube Music: %d of %d songs downloaded", (len(found), len(urls)))
        self.dirty = True

    def check_library_size(self):
        now = time.monotonic()
        if now - self.last_size_check < 120:
            return
        self.last_size_check = now
        total = 0
        for root, _dirs, files in os.walk(self.settings["library_folder"]):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        self.library_gb = total / 1e9
        over = self.library_gb >= self.settings["max_library_gb"]
        if over != self.paused_for_limit:
            self.paused_for_limit = over
            self.log("library reached %.1f GB (limit %d GB): paused" if over
                     else "library %.1f GB, under the %d GB limit: resuming",
                     (self.library_gb, self.settings["max_library_gb"]))

    def auto_retry(self):
        """When there is nothing left to search, search again for songs that were not found."""
        if any(t["status"] in ("pending", "searching") for t in self.lib["tracks"].values()):
            return
        if time.monotonic() - self.last_retry < RETRY_EVERY and self.last_retry:
            return
        self.last_retry = time.monotonic()
        n = 0
        for t in self.lib["tracks"].values():
            if t["status"] == "notfound" and t.get("retries", 0) < MAX_RETRIES:
                t["retries"] = t.get("retries", 0) + 1
                t["status"] = "pending"
                n += 1
        if n:
            self.dirty = True
            self.log("everything searched: retrying %d songs that were not found", (n,))

    def convert_existing(self):
        """Re-encode library files that do not match the chosen quality, one at a time in a thread."""
        if self.converting:
            return
        quality, bitrate = self.settings["quality"], self.bitrate()
        if quality not in c.QUALITIES:
            return
        todo = [(k, t["file"]) for k, t in self.lib["tracks"].items()
                if t["status"] == "downloaded" and t.get("file") and os.path.isfile(t["file"])
                and t.get("encoded") != f"{quality}:{bitrate}"]
        if not todo:
            return
        self.converting = True

        def work():
            done = []
            for key, path in todo[:20]:
                try:
                    new = c.encode(path, quality, bitrate)
                except Exception:  # leave the file as it is
                    new = path
                done.append((key, path, new))
            events.invoke_main_thread(self.convert_done, done, f"{quality}:{bitrate}")

        threading.Thread(target=work, daemon=True).start()

    def convert_done(self, done, tag):
        self.converting = False
        changed = 0
        for key, old, new in done:
            t = self.lib["tracks"].get(key)
            if t and t.get("file") == old:
                t["file"], t["encoded"] = new, tag
                changed += new != old
        if changed:
            self.log("compressed %d songs to the chosen quality", (changed,))
            self.playlists_dirty = True
            self.last_size_check = 0
        self.dirty = True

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
        if autosync:
            self.log("iPod connected at %s", (mount,))
        self.mark_on_ipod()
        if autosync and self.settings["auto_sync"]:
            self.start_sync()

    # ---- iPod sync (runs in a thread) ------------------------------------------------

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
