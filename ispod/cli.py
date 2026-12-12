#!/usr/bin/env python3
"""iSpod from the terminal.

  ispod            progress (same as /ispod status in Nicotine+)
  ispod status     progress
  ispod sync       copy the library and playlists to the iPod now (close Nicotine+ first)
  ispod open       open the music folder
  ispod turbo [N]  extra YouTube Music downloads next to Nicotine+ (N batches at once, default 1; more gets blocked by YouTube);
                   the plugin picks the songs up by itself. Stop with Ctrl+C.
"""
import collections
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import ispod_common as c  # noqa: E402

NAMES = {"pending": "to search", "searching": "searching", "queued": "downloading (Soulseek)",
         "youtube": "downloading (YouTube Music)", "downloaded": "in the library",
         "on_ipod": "already on the iPod", "notfound": "not found (retried later)"}


def library_folder():
    folder = os.path.join(c.HOME, "Music", "iSpod")
    try:
        import ast
        with open(os.path.join(c.HOME, ".config", "nicotine", "config"), encoding="utf-8") as f:
            for line in f:
                if line.startswith("ispod = "):
                    folder = ast.literal_eval(line[len("ispod = "):]).get("library_folder", folder)
    except (OSError, ValueError, SyntaxError):
        pass
    return folder


def status():
    lib = c.load_library()
    counts = collections.Counter(t["status"] for t in lib["tracks"].values())
    print(f"{len(lib['playlists'])} playlists, {len(lib['tracks'])} unique songs\n")
    for key, name in NAMES.items():
        if counts.get(key):
            print(f"  {counts[key]:6}  {name}")
    folder = library_folder()
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(folder) for f in fs
               if not os.path.islink(os.path.join(r, f)) and "Playlists" not in r)
    print(f"\nMusic folder: {folder}  ({size / 1e9:.1f} GB)")
    print(f"Playlists:    {os.path.join(folder, 'Playlists')}")
    try:
        age = time.time() - os.path.getmtime(c.LIBRARY_JSON)
        print(f"Last update:  {int(age)} s ago" + ("" if age < 120 else "  (is Nicotine+ open?)"))
    except OSError:
        pass
    running = subprocess.run(["pgrep", "-f", "bin/nicotine"], capture_output=True).returncode == 0
    print("Nicotine+:    " + ("running" if running else "NOT running - start it with: nicotine"))


def turbo(workers):
    """More spotDL batches in parallel, outside Nicotine+. Never writes library.json: the plugin
    imports whatever lands in the staging folder."""
    import threading
    import youtube

    if not youtube.spotdl_path():
        print("spotDL is not installed: pipx install spotdl")
        return 1
    claimed, lock = set(), threading.Lock()
    totals = {"done": 0, "tried": 0}

    def next_batch():
        lib = c.load_library()
        pending = sorted(((t.get("popularity", 0), t["uri"]) for t in lib["tracks"].values()
                          if t["status"] == "pending" and t.get("uri") and not t.get("yt_tried")), reverse=True)
        with lock:
            batch = [u for _p, u in pending if u not in claimed and not youtube.staged([u])][:youtube.BATCH]
            claimed.update(batch)
        return batch

    def worker(n):
        while True:
            batch = next_batch()
            if not batch:
                return
            found = youtube.download_batch(batch)
            if not found and len(batch) >= 10:
                print(f"[turbo {n}] YouTube is blocking (bot check): waiting {youtube.BLOCKED_PAUSE // 60} min",
                      flush=True)
                with lock:
                    claimed.difference_update(batch)
                time.sleep(youtube.BLOCKED_PAUSE)
                continue
            with lock:
                totals["done"] += len(found)
                totals["tried"] += len(batch)
            print(f"[turbo {n}] {len(found)} of {len(batch)} downloaded  (total {totals['done']} of {totals['tried']})",
                  flush=True)

    print(f"turbo: {workers} extra YouTube Music batches, most popular songs first. Ctrl+C to stop.")
    threads = [threading.Thread(target=worker, args=(i + 1,), daemon=True) for i in range(workers)]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        print("stopped")
    return 0


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        status()
    elif cmd == "turbo":
        return turbo(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    elif cmd == "open":
        subprocess.Popen(["xdg-open", library_folder()])
    elif cmd == "sync":
        import ipodsync
        return ipodsync.main()
    else:
        print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
