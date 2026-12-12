"""Second download source: spotDL (YouTube Music), used in parallel with Soulseek.

spotDL looks up each Spotify track link from the CSV, matches it on YouTube Music by ISRC and length,
and downloads the audio (~128-160 kbps AAC). It runs in a thread, a batch of songs at a time.
"""
import os
import shutil
import subprocess

import ispod_common as c

STAGING = os.path.join(c.CACHE_DIR, "spotdl")
BATCH = 60
THREADS = 8
WORKERS = 1     # spotDL batches at the same time (more makes YouTube ask 'are you a bot')
BLOCKED_PAUSE = 30 * 60   # YouTube blocked a whole batch: wait this long


def spotdl_path():
    return shutil.which("spotdl") or (os.path.join(c.HOME, ".local", "bin", "spotdl")
                                      if os.path.isfile(os.path.join(c.HOME, ".local", "bin", "spotdl")) else None)


def track_id(url):
    return url.rstrip("/").rsplit("/", 1)[-1]


def download_batch(urls, log=print):
    """Download Spotify track links with spotDL. Returns {url: downloaded file}."""
    exe = spotdl_path()
    if not exe or not urls:
        return {}
    os.makedirs(STAGING, exist_ok=True)
    # relative output + cwd: spotDL rewrites absolute paths (it drops the dot of hidden folders)
    cmd = [exe, "download", *urls, "--format", "m4a", "--bitrate", "disable", "--threads", str(THREADS),
           "--output", "{track-id}.{output-ext}", "--print-errors"]
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        cmd += ["--ffmpeg", ffmpeg]
    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=60 * 60, cwd=STAGING)
    except (OSError, subprocess.SubprocessError) as err:
        log(f"spotDL failed: {err}")
    return staged(urls)


def complete(path):
    """False for a file still being written or cut off (e.g. by a restart)."""
    import time
    if time.time() - os.path.getmtime(path) < 30:
        return False
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True)
    try:
        return float(out.stdout.strip() or 0) > 5
    except ValueError:
        return False


def staged(urls):
    """{url: file} for the songs of these Spotify links that are already in the staging folder."""
    found = {}
    for url in urls:
        for ext in ("m4a", "opus", "mp3"):
            path = os.path.join(STAGING, f"{track_id(url)}.{ext}")
            if os.path.isfile(path) and os.path.getsize(path) > 10000 and complete(path):
                found[url] = path
                break
    return found
