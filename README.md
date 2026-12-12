# iSpod

Turn your Spotify playlists into a lossless music library and put it on an iPod Classic — no iTunes.

iSpod is a plugin for [Nicotine+](https://github.com/nicotine-plus/nicotine-plus), the Soulseek client, plus a small helper (`ipodtool`, built on libgpod) that writes to the iPod.

## How it works

```mermaid
flowchart LR
    A[Playlist CSVs<br/>~/iPod-CSV] -->|read every 15 s| B[Library index<br/>one entry per song,<br/>duplicates merged]
    I[(iPod)] -->|songs already there| B
    B -->|most popular first,<br/>4 searches at a time| C[Soulseek search<br/>via Nicotine+]
    C --> D{Exact match?<br/>artist + title + length ±3 s<br/>FLAC or MP3 320}
    D -->|no| E[Not found<br/>/ispod retry]
    D -->|yes, fastest user| F[Download]
    F -->|failed or slow queue| D
    F --> G[Import<br/>tags from CSV + cover art]
    G --> H[~/Music/iSpod/<br/>Artist/Album/NN Title.flac]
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
    notfound --> pending: /ispod retry
    queued --> queued: failed or queue over 20 min, try next user
    queued --> downloaded: saved in ~/Music/iSpod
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

**Finding the right song**
- Searches in batches (8 searches at a time, up to 50 downloads) and checks every result for the **exact version**: same artist, all words of the title, and the same length as in the CSV (within 3 seconds). Live versions, remixes, instrumentals, karaoke, edits and so on are rejected unless the CSV title asks for them.
- **Quality**: FLAC/ALAC or constant MP3 320 only. Among exact matches it picks the fastest user (free upload slot, short queue), preferring lossless when speed is equal.
- **Most popular songs first** (Spotify popularity from the CSV), so the songs most likely to be shared are downloaded early and rare ones are tried last.
- If a download fails, the user goes offline or the queue takes longer than 20 minutes, the next best result is tried.

**Library**
- **Each song is downloaded once**, even if it appears in many playlists.
- Saved as normal albums: `~/Music/iSpod/Artist/Album/NN Title.flac`.
- Tags (artist, title, album, album artist, year) are taken from the CSV; cover art is kept from the file or downloaded from the iTunes Search API, saved as `cover.jpg` and embedded.
- **Songs already on your iPod are not downloaded.**
- Downloads pause automatically when the disk has less than 5 GB free.

**iPod**
- Every CSV becomes an iPod playlist **in the same order as the CSV**, using songs already on the iPod plus the new ones.
- FLAC is converted to ALAC (16-bit/44.1 kHz, the best the iPod plays); MP3/AAC are copied as they are; album art is written.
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
6. enables the plugin (or tells you how, if Nicotine+ is open).

## Usage

1. **Export your playlists** as CSV, for example with [Exportify](https://exportify.net). Any CSV with artist and title columns works; length, album, year and popularity are used when present.
2. **Put the CSV files in `~/iPod-CSV`.** New or changed files are picked up within 15 seconds.
3. **Open Nicotine+** and log in. Downloads start by themselves. Watch them in the Downloads tab or with `/ispod status`.
4. **Plug in the iPod** and run `/ispod sync` (or turn on automatic sync).

### Commands (type them in any Nicotine+ chat box)

| Command | What it does |
|---|---|
| `/ispod status` | Progress: songs to search, downloading, in the library, not found |
| `/ispod sync` | Copy the library and playlists to the iPod now |
| `/ispod retry` | Search again for songs that were not found |
| `/ispod scan` | Re-read the CSV folder now |

### Settings

Nicotine+ → Preferences → Plugins → iSpod:

| Setting | Default |
|---|---|
| Folder with the playlist CSV files | `~/iPod-CSV` |
| Music library folder | `~/Music/iSpod` |
| Pause downloads below (GB free) | 5 |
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
| `<Nicotine+ downloads>/iSpod-incoming/` | Downloads in progress |

## Repository layout

| File | What |
|---|---|
| `ispod/__init__.py` | Nicotine+ plugin: CSV folder, searches, downloads, auto-sync |
| `ispod/ispod_common.py` | CSV reading, exact-match scoring, library import, cover art, iPod detection |
| `ispod/ipodsync.py` | Builds the iPod playlists and copies new songs (module and command line) |
| `ipodtool.c` | libgpod helper: list iPod tracks, add tracks and playlists in one database write |
| `install.sh` | Installer |

## Notes and limits

- **Time**: each search takes about 8 seconds, so large collections take a day or more. Nicotine+ must stay open.
- **Disk space**: lossless is about 30 MB per song. Point the library folder to an external drive for big collections.
- **Not found**: rare songs are often not shared on Soulseek. `/ispod retry` searches again later.
- **iPod Classic** databases must be signed; iSpod uses the iPod's USB serial number (its FireWire GUID) and detects the model from USB, so it works even when `SysInfo` is empty.
- Developed with an iPod Classic 6G (80 GB); the iPod write path was tested on a copy of that iPod's database.
