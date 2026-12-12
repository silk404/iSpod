# iSpod

Playlists en CSV (por ejemplo exportadas de Spotify con Exportify) → Soulseek (Nicotine+) en FLAC → iPod Classic, sin iTunes.

- Lee cada CSV (columnas `Track Name` / `Artist Name(s)` / `Album Name` / `Duration (ms)`, o `title` / `artist`).
- **Saltea** las canciones que ya están en el iPod y las que ya descargaste.
- Busca en Soulseek **primero FLAC**, y si no hay, la mayor calidad disponible (MP3 320, etc.). Descarta versiones en vivo, remixes y karaoke si el CSV no las pide, y compara la duración para no bajar la canción equivocada.
- Si un usuario se desconecta o tarda demasiado, prueba con el siguiente.
- Convierte FLAC a **ALAC** (Apple Lossless, 16 bits/44,1 kHz, la máxima calidad que reproduce el iPod) y los MP3/AAC los pasa tal cual.
- Al enchufar el iPod agrega las canciones y una playlist con el nombre del CSV. **No toca ni borra lo que ya tenés**, y guarda una copia de `iTunesDB` antes de escribir (en `~/.local/share/ipodsync/backups`).

## Instalar (Ubuntu/Debian, sin sudo)

```bash
git clone https://github.com/silk404/iSpod && cd iSpod && ./install.sh
```

Requiere `gcc`, `ffmpeg` y `pipx`. El instalador baja `libgpod` en tu carpeta de usuario, compila `ipodtool`, instala el plugin en Nicotine+ y hace que Nicotine+ arranque al iniciar sesión.

## Usar

1. Abrí Nicotine+ e iniciá sesión en Soulseek.
2. Poné tus CSV en `~/iPod-CSV` (o escribí `/ipod /ruta/a/playlist.csv` en cualquier chat de Nicotine+).
3. Enchufá el iPod. Cuando una playlist termina de bajar, se pasa sola.

`/ipodstatus` muestra el progreso. Las descargas quedan en la carpeta de descargas de Nicotine+, en `iPod/<playlist>`.

Probado con iPod Classic 6G (80 GB). Los modelos Classic necesitan que la base de datos esté firmada; iSpod usa el número de serie USB del iPod para eso.

### Sincronizar a mano

```bash
python3 ~/.local/opt/ipodsync/ipodsync.py ~/.local/share/ipodsync/jobs/<playlist>.json
```
