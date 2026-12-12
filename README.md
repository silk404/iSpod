# iSpod

Playlists en CSV (Spotify exportado con Exportify, o cualquier CSV con artista y título) → Soulseek con Nicotine+ → biblioteca ordenada por disco → iPod Classic. Sin iTunes, enchufar y listo.

## Qué hace

- **Una canción a la vez, la versión exacta**: mismo artista, título y duración (±3 s). Descarta versiones en vivo, remixes, instrumentales y karaoke que el CSV no pida.
- **Mejor calidad primero**: FLAC (la mayor resolución disponible); si no hay, MP3 320; nunca menos de 192 kbps. Si un usuario no responde o tiene mucha cola, prueba con el siguiente.
- **Cada canción se baja una sola vez**, aunque esté en varias playlists.
- **Biblioteca como discos normales**: `~/Music/iSpod/Artista/Álbum/`, con etiquetas corregidas desde el CSV y portada (`cover.jpg` y embebida; si el archivo no trae, la busca en iTunes).
- **No baja lo que ya está en tu iPod.**
- **Al enchufar el iPod**: cada CSV se vuelve una playlist del iPod en el mismo orden, usando las canciones que ya tenías más las nuevas (FLAC → ALAC 16 bits/44,1 kHz, MP3 tal cual, con portada). **No borra ni cambia nada de lo que ya hay**, no pisa playlists tuyas con el mismo nombre, hace copia de `iTunesDB` antes de escribir y no llena el iPod del todo.
- **Frena solo** si al disco le quedan menos de 5 GB.

## Instalar (Ubuntu/Debian, sin sudo)

```bash
git clone https://github.com/silk404/iSpod && cd iSpod && ./install.sh
```

Necesita `gcc`, `ffmpeg` y `pipx`. Instala Nicotine+, baja `libgpod` en tu carpeta de usuario, compila `ipodtool`, instala el plugin y hace que Nicotine+ arranque al iniciar sesión.

## Usar

1. Abrí Nicotine+, iniciá sesión en Soulseek y activá el plugin **iSpod** (Preferencias → Plugins).
2. Poné tus CSV en `~/iPod-CSV`.
3. Enchufá el iPod.

En cualquier chat de Nicotine+: `/ispod status` (progreso), `/ispod sync` (pasar al iPod ahora), `/ispod retry` (volver a buscar las no encontradas). Las carpetas y opciones se cambian en Preferencias → Plugins → iSpod.

Sincronizar sin Nicotine+: `python3 ~/.local/share/nicotine/plugins/ispod/ipodsync.py`

Probado con iPod Classic 6G (80 GB). Los iPod Classic necesitan la base de datos firmada; iSpod usa el número de serie USB del iPod para eso. Las copias de `iTunesDB` quedan en `~/.local/share/ispod/backups`.
