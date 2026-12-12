# iSpod

Turn your Spotify playlists into a music library that fits your iPod, and put it on an iPod Classic — no iTunes.

iSpod is a plugin for [Nicotine+](https://github.com/nicotine-plus/nicotine-plus), the Soulseek client, plus a small helper (`ipodtool`, built on libgpod) that writes to the iPod.

## How it works

```mermaid
flowchart LR
    A[Playlist CSVs<br/>~/iPod-CSV] -->|read every 15 s| B[Library index<br/>one entry per song,<br/>duplicates merged]
    I[(iPod)] -->|songs already there| B
    B -->|least popular + not found,<br/>60 at a time| Y[spotDL<br/>YouTube Music]
    Y --> G
    B -->|most popular first,<br/>12 searches at a time| C[Soulseek search<br/>via Nicotine+]
    C --> D{Exact match?<br/>artist + title + length ±3 s<br/>MP3 320 or FLAC}
    D -->|no| E[Not found<br/>retried automatically]
    E -->|every 30 min, 3 times| C
    D -->|yes, fastest user| F[Download]
    F -->|failed or slow queue| D
    F --> G[Import<br/>tags from CSV + cover art<br/>encode to fit the size limit]
    G --> H[~/Music/iSpod/<br/>Artist/Album/NN Title.m4a]
    H --> K[~/Music/iSpod/Playlists/<br/>one folder + .m3u8 per Spotify playlist]
    H -->|/ispod sync or auto on plug-in| J[ipodsync<br/>FLAC to ALAC, backup iTunesDB]
    J -->|add songs + playlists in CSV order| I
```

### Life of one song

```mermaid
stateDiagram-v2
    [*] --> pending: found in a CSV
    pending --> on_ipod: already on the iPod
    pending --> searching
    searching --> queued: exact match found
    searching --> notfound: no exact match
    notfound --> pending: automatic retry or /ispod retry
    queued --> queued: failed or queue over 5 min, try next user
    queued --> downloaded: saved in ~/Music/iSpod
    downloaded --> pending: /ispod upgrade (better quality later)
    downloaded --> on_ipod: /ispod sync
    on_ipod --> [*]
```

### Components

```mermaid
flowchart TB
    subgraph Nicotine+ process
        P[ispod/__init__.py<br/>plugin: CSV scan, searches,<br/>downloads, auto-sync]
        C[ispod/ispod_common.py<br/>CSV reader, match scoring,<br/>import, covers, iPod detection]
        S[ispod/ipodsync.py<br/>playlist builder, ALAC conversion]
    end
    T[ipodtool<br/>C + libgpod]
    P --> C
    P --> S
    S --> C
    S -->|stdin commands| T
    T -->|iTunesDB, ArtworkDB, files| IPOD[(iPod)]
    P -->|library.json| L[(~/.local/share/ispod)]
```

## Features

**Finding the right song, fast**
- **Batch**: 4 Soulseek searches (more gets the account throttled), up to 200 downloads, and a spotDL batch of 60 (more makes YouTube block with a bot check; a blocked batch pauses YouTube for 30 min and the songs go back to the queue). Every result is still checked for the **exact version**: same artist, all words of the title, and the same length as in the CSV (within 3 seconds). Live versions, remixes, instrumentals, karaoke, edits and so on are rejected unless the CSV title asks for them.
- **Two sources at the same time**: Soulseek (best quality, most popular songs first) and [spotDL](https://github.com/spotDL/spotify-downloader) (YouTube Music, ~128-160 kbps AAC, matched by the Spotify link and ISRC) for the least popular songs and the ones Soulseek does not have. Turn spotDL off in the settings to use Soulseek only.
- **Most popular songs first** (Spotify popularity from the CSV), so the songs most likely to be shared come first and rare ones last.
- If a download fails, the user goes offline or the queue takes longer than 5 minutes, the next best result is tried.
- **Automatic retry**: when everything has been searched, songs that were not found are searched again every 30 minutes (up to 3 times), with a log line each time.

**Quality that fits** (choose with `/ispod quality`)

| Quality | Searches for | Stored as | ~16,000 songs |
|---|---|---|---|
| `fit` (default) | MP3 320, else FLAC | AAC at the highest bitrate that fits the size limit and your free disk space | 80 GB at ~192 kbps |
| `320` | MP3 320, else FLAC | MP3 320 | ~120 GB |
| `flac` | FLAC, else MP3 320 | as downloaded | ~380 GB+ |

- `/ispod status` shows the projected size of each quality, the space you have, and suggests the one that fits.
- Songs already downloaded are re-encoded when you change to a smaller quality. `/ispod upgrade` downloads them again in a better quality later, keeping the old file until the new one arrives.
- Downloads pause at the size limit (default 80 GB) or when the disk has less than 5 GB free.

**Library**
- **Each song is downloaded once**, even if it appears in many playlists.
- Albums: `~/Music/iSpod/Artist/Album/NN Title.m4a`, tags (artist, title, album, album artist, year) from the CSV, cover art kept from the file or downloaded from the iTunes Search API, saved as `cover.jpg` and embedded.
- **Your Spotify playlists on the computer**: `~/Music/iSpod/Playlists/<playlist>/` holds the songs of each playlist in CSV order (hard links: no extra space), plus `<playlist>.m3u8` for any music player.
- **Songs already on your iPod are not downloaded.**

**iPod**
- Every CSV becomes an iPod playlist **in the same order as the CSV**, using songs already on the iPod plus the new ones.
- FLAC is converted to ALAC (16-bit/44.1 kHz); MP3/AAC are copied as they are; album art is written.
- **Never deletes or changes anything already on the iPod**, never overwrites your own playlists (a playlist with the same name gets "(iSpod)" added), backs up `iTunesDB` before every write, and keeps 500 MB free.
- Optional automatic sync when the iPod is plugged in.

## Requirements

- Ubuntu / Debian (uses `apt-get download`; no root needed)
- `gcc`, `ffmpeg`, `pipx`: `sudo apt install build-essential ffmpeg pipx`
- A Soulseek account (Nicotine+ creates one on first login)
- An iPod Classic (or another iPod libgpod supports) mounted as a disk

## Install

```bash
git clone https://github.com/silk404/iSpod
cd iSpod
./install.sh
```

The installer:
1. installs Nicotine+ with pipx (if missing),
2. downloads `libgpod` and the glib headers into `~/.local/opt/libgpod` (no root),
3. builds `~/.local/opt/ispod/ipodtool`,
4. copies the plugin to `~/.local/share/nicotine/plugins/ispod`,
5. starts Nicotine+ automatically when you log in,
6. asks a few questions — CSV folder, library folder (an external drive is fine), quality (`fit`, `320` or `flac`), size limit (your iPod size) and automatic iPod sync — and writes them to the plugin settings.

## Usage

1. **Export your playlists** as CSV, for example with [Exportify](https://exportify.net). Any CSV with artist and title columns works; length, album, year and popularity are used when present.
2. **Put the CSV files in `~/iPod-CSV`.** New or changed files are picked up within 15 seconds.
3. **Open Nicotine+** and log in. Downloads start by themselves. Watch them in the Downloads tab or with `/ispod status`.
4. **Plug in the iPod** and run `/ispod sync` (or turn on automatic sync).

### Commands (type them in any Nicotine+ chat box)

| Command | What it does |
|---|---|
| `/ispod status` | Progress, batch activity, library size, time left, and which quality fits your space |
| `/ispod quality fit\|320\|flac` | Choose the quality (no argument: show the options) |
| `/ispod upgrade` | Download the library again in the chosen (better) quality |
| `/ispod sync` | Copy the library and playlists to the iPod now |
| `/ispod retry` | Search again for songs that were not found |
| `/ispod scan` | Re-read the CSV folder now |

### From the terminal

These run in a normal terminal (the `/ispod ...` commands only work inside Nicotine+):

```bash
ispod          # progress
ispod open     # open the music folder
ispod sync     # copy to the iPod (close Nicotine+ first)
ispod turbo    # 1 extra YouTube Music batch next to Nicotine+ (Ctrl+C to stop)
```

### Settings

Nicotine+ → Preferences → Plugins → iSpod:

| Setting | Default |
|---|---|
| Folder with the playlist CSV files | `~/iPod-CSV` |
| Music library folder | `~/Music/iSpod` |
| Pause downloads below (GB free) | 5 |
| Quality | chosen in a window with buttons on first start (fit, 320 or flac); `/ispod quality` opens it again |
| Size limit of the music library (GB) | 80 |
| Copy to the iPod automatically when it is plugged in | on |
| Do not download songs already on the iPod | on |

To download everything to the computer first, turn off automatic copying and run `/ispod sync` when you are ready.

### Sync without Nicotine+

```bash
python3 ~/.local/share/nicotine/plugins/ispod/ipodsync.py
```

## Files

| Path | What |
|---|---|
| `~/.local/share/ispod/library.json` | State: every song, its status and file, every playlist |
| `~/.local/share/ispod/backups/` | `iTunesDB` backups, one per sync |
| `~/Music/iSpod/` | The music library |
| `~/Music/iSpod/Playlists/` | One folder and one `.m3u8` per Spotify playlist |
| `<Nicotine+ downloads>/iSpod-incoming/` | Downloads in progress |

## Repository layout

| File | What |
|---|---|
| `ispod/__init__.py` | Nicotine+ plugin: CSV folder, searches, downloads, auto-sync |
| `ispod/ispod_common.py` | CSV reading, exact-match scoring, library import, cover art, iPod detection |
| `ispod/cli.py` | `ispod` terminal command: status, open, sync, turbo |
| `ispod/youtube.py` | spotDL batches (YouTube Music source, pauses when YouTube blocks) |
| `ispod/ipodsync.py` | Builds the iPod playlists and copies new songs (module and command line) |
| `configure.py` | Writes the setup answers into the Nicotine+ config |
| `ipodtool.c` | libgpod helper: list iPod tracks, add tracks and playlists in one database write |
| `install.sh` | Installer |

## Notes and limits

- **Time**: `/ispod status` estimates the time left from the real speed. Nicotine+ must stay open.
- **Disk space**: lossless is about 30-40 MB per song; `fit` sizes everything to your limit. Point the library folder to an external drive to keep FLAC.
- **Not found**: rare songs are often not shared on Soulseek; they are retried automatically.
- **iPod Classic** databases must be signed; iSpod uses the iPod's USB serial number (its FireWire GUID) and detects the model from USB, so it works even when `SysInfo` is empty.
- Developed with an iPod Classic 6G (80 GB); the iPod write path was tested on a copy of that iPod's database.
