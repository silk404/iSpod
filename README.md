# iSpod

Playlist CSVs (Spotify exported with Exportify, or any CSV with artist and title) → Soulseek via Nicotine+ → a music library sorted by album → iPod Classic. No iTunes, plug and play.

## What it does

- **One song at a time, the exact version**: same artist, title and length (within 3 seconds of the length in the CSV). Live versions, remixes, instrumentals and karaoke are skipped unless the CSV asks for them.
- **Best quality first**: FLAC (highest resolution available); otherwise MP3 320; never below 192 kbps. If a user is offline or has a long queue, the next user is tried.
- **Each song is downloaded once**, even if it is in several playlists.
- **Library sorted like normal albums**: `~/Music/iSpod/Artist/Album/`, tags fixed from the CSV, with cover art (`cover.jpg` and embedded; looked up on iTunes when the file has none).
- **Songs already on your iPod are not downloaded.**
- **When the iPod is plugged in**, every CSV becomes an iPod playlist in the same order, using the songs already on the iPod plus the new ones (FLAC → ALAC 16-bit/44.1 kHz, MP3 as is, with cover art). **Nothing on the iPod is deleted or changed**, your own playlists with the same name are left alone, `iTunesDB` is backed up before writing, and the iPod is never filled to the last byte.
- **Pauses by itself** when less than 5 GB is left on the disk.

## Install (Ubuntu/Debian, no sudo)

```bash
git clone https://github.com/silk404/iSpod && cd iSpod && ./install.sh
```

Needs `gcc`, `ffmpeg` and `pipx`. The installer installs Nicotine+, downloads `libgpod` into your home folder, builds `ipodtool`, installs the plugin and starts Nicotine+ when you log in.

## Use

1. Open Nicotine+, log in to Soulseek and enable the **iSpod** plugin (Preferences → Plugins).
2. Put your CSV files in `~/iPod-CSV`.
3. Plug in the iPod.

In any Nicotine+ chat:

| Command | What it does |
|---|---|
| `/ispod status` | progress |
| `/ispod sync` | copy to the iPod now |
| `/ispod retry` | search again for songs that were not found |
| `/ispod scan` | re-read the CSV folder |

Folders and options are in Preferences → Plugins → iSpod. To download everything to the computer first and copy to the iPod later, turn off "Copy to the iPod automatically" and use `/ispod sync` when you are ready.

Sync without Nicotine+: `python3 ~/.local/share/nicotine/plugins/ispod/ipodsync.py`

## Notes

- iPod Classic databases must be signed; iSpod uses the iPod's USB serial number for that, and detects the model from USB so album art is written.
- `iTunesDB` backups are kept in `~/.local/share/ispod/backups`.
- Developed with an iPod Classic 6G (80 GB). Writing was tested on a copy of that iPod's database.
