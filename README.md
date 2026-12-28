# Karaoke Prep

**New here?** Try the [desktop app](#desktop-app), or follow the steps for [PC](#pc-windows-10-or-11) or
[Mac](#mac-apple-silicon-m1-or-newer).

A sidecar pipeline service that turns any MP3 into a karaoke-ready video — vocal removal, synced lyrics lookup, and video generation — designed to feed into [Karaoke Mugen](https://mugen.karaokes.moe/).

## Web Interface

Pick songs in your browser: search, sing straight away or queue several, and add your own MP3s with
**Add songs** (or drag them onto the page). Only add music you have the right to use, such as MP3s
you bought. When Karaoke Prep is running, open <http://127.0.0.1:8080>.

![A song playing with its lyrics, two songs queued, and the song list](docs/screenshots/singing.png)

![Songs being prepared: one in progress, one waiting and one that failed](docs/screenshots/preparing.png)

<img src="docs/screenshots/phone.png" alt="The song list on a phone" width="300">

The songs in these screenshots are made-up demo tracks.

- **Sing** plays a song now. **Queue** adds it to **Up next**, which plays in order.
- Lyrics files work here too: choose the `.lrc` together with its MP3, giving both the same name.
- The queue is kept in the browser you are using, so each device has its own.
- To use it from a phone or another computer on your network, set `WEB_HOST=0.0.0.0` (with Docker,
  remove `127.0.0.1:` from the port in `docker-compose.yml`), then open
  `http://<this computer's IP address>:8080`. There is no password, so only do this on a network
  you trust.

## Desktop App

Karaoke Prep as an ordinary application, with nothing else to install: Python, FFmpeg and the web
interface are inside it. It runs on Apple Silicon Macs (M1 or newer) and on Windows 10 or 11.

**Get it:** open the repository's **Actions** tab, choose **Desktop app**, open the latest successful
run and download the file for your computer under **Artifacts**. You need to be signed in to GitHub,
and builds are kept for 14 days. Unzip it. On a Mac, drag **Karaoke Prep** to Applications. On
Windows, keep the whole folder together and run **Karaoke Prep.exe** inside it.

**The first time you open it**, your computer warns you, because the app isn't signed. Only carry on
with a copy you downloaded from this repository or built yourself. On a work computer, ask your IT
team first.

- **Mac:** after the warning, open **System Settings > Privacy & Security** and click **Open Anyway**.
- **Windows:** in the "Windows protected your PC" box, click **More info**, then **Run anyway**.

**Using it:** add MP3s with **Add songs**. Close the window to quit, which also stops any song being
made. The first song needs the internet, to download the vocal removal model (about 160 MB).

Your songs, videos and a log (`app.log`) are in a **Karaoke Prep** folder inside your **Music**
folder. To use a different folder, set `KARAOKE_HOME`.

### Building it yourself

With the [setup for your computer](#easy-start) done, run this from the project folder (on Windows,
use `.venv\Scripts\` in place of `.venv/bin/`):

```bash
.venv/bin/python -m pip install -r requirements-app.txt
.venv/bin/pyinstaller packaging/karaoke-prep.spec
.venv/bin/python packaging/check_build.py
```

The app appears in `dist/`. Each system can only build its own version.

The app includes an FFmpeg that is covered by the GPL. If you share a build, check what that license
asks of you first: see [the notices](packaging/licenses/THIRD-PARTY-NOTICES.md).

Docker is still the way to run Karaoke Prep on a server, or on an Intel Mac.

## Architecture

```
MP3 input / URL
       ↓
 metadata detection
       ↓
   lyrics lookup (your .lrc → LRCLIB)
       ↓
  vocal removal (Demucs / Spleeter)
       ↓
 karaoke video generation (FFmpeg)
       ↓
 import into Karaoke Mugen library
```

## How It Works

1. **Add MP3s** from the web interface, or drop them into the `/incoming` directory. Anything already there at startup is picked up too
2. **Lyrics lookup** — uses `song.lrc` if you put one next to `song.mp3` (add it before the MP3), otherwise queries [LRCLIB](https://lrclib.net/) for synced (timed) lyrics. If neither has any, the video is rendered without lyrics
3. **Vocal removal** — runs [Demucs](https://github.com/facebookresearch/demucs) (quality) or [Spleeter](https://github.com/deezer/spleeter) (speed) to isolate the instrumental track
4. **Video rendering** — generates a karaoke `.mp4` with lyrics burned in via FFmpeg
5. **Import** — places the generated video into the Karaoke Mugen media library for playback

## Docker Compose

```yaml
services:
  # Placeholder: set this to a real Karaoke Mugen image, then start it with
  # `docker compose --profile karaoke-mugen up`
  karaoke-mugen:
    image: karaoke-mugen-or-desktop-wrapper
    profiles: ["karaoke-mugen"]
    volumes:
      - ./karaoke-data:/data
      - ./media:/media
    ports:
      - "1337:1337"

  karaoke-prep:
    build: .
    # Demucs depends on sphn, which has no prebuilt Linux ARM wheels
    platform: linux/amd64
    ports:
      - "127.0.0.1:8080:8080"
    volumes:
      - ./incoming:/incoming
      - ./media:/media
      - ./cache:/cache
    environment:
      - LYRICS_PROVIDER=lrclib
      - STEM_ENGINE=demucs
      - GPU=false
      # Keep the downloaded Demucs model when the container is recreated
      - HF_HOME=/cache/huggingface
```

> **Note:** Full Karaoke Mugen playback requires the desktop app connected to a display. The headless/server mode can manage playlists but cannot play karas. Dockerise the prep pipeline; run KM desktop on the TV machine.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `LYRICS_PROVIDER` | `lrclib` | Lyrics source: `lrclib`, or `local` to only use supplied `.lrc` files |
| `STEM_ENGINE` | `demucs` | Vocal separation engine (`demucs`, or `spleeter` if you install it yourself) |
| `WEB_PORT` | `8080` | Port for the web interface |
| `WEB_HOST` | `127.0.0.1` | Who can reach the web interface: `0.0.0.0` for your whole network (the Docker image's default) |
| `GPU` | `false` | Let Demucs use a CUDA GPU if one is available |
| `INCOMING_DIR` | `/incoming` | Watch directory for new MP3s |
| `MEDIA_DIR` | `/media` | Output directory (Karaoke Mugen media mount) |
| `CACHE_DIR` | `/cache` | Cache for intermediate files |

## Output Per Song

```
/media/<Artist> - <Title>.mp4                                    # Final video with burned-in lyrics
/cache/<Artist> - <Title>/lyrics.lrc                             # Synced lyrics (LRC format)
/cache/<Artist> - <Title>/htdemucs/<mp3 name>/no_vocals.wav      # Vocals removed
```

A song whose video already exists is skipped. To render it again, for example after adding a `.lrc`
file, move the old `.mp4` out of `/media` and restart. If LRCLIB can't be reached, the song is
reported as failed instead of being rendered without lyrics, and is retried at the next start.

## Feasibility Notes

| Feature | Status | Notes |
|---------|--------|-------|
| Dynamic MP3 import | ✅ Yes | Via sidecar watch + import workflow |
| Vocal removal | ✅ Yes | Demucs (quality) or Spleeter (speed) |
| Real-time processing | ⚠️ Maybe | GPU needed; pre-processing is much more reliable |
| Free synced lyrics | ⚠️ Sometimes | LRCLIB is best first stop but coverage varies |
| Fully automatic | ⚠️ Mostly | Expect occasional misses, bad syncs, manual fixes |

## Tech Stack

- **Python** — pipeline orchestration
- **Demucs / Spleeter** — AI vocal separation
- **FFmpeg** — video rendering with lyric overlay
- **LRCLIB API** — free synced lyrics
- **Docker** — containerised deployment

## Easy Start

You only need steps 1 to 3 once.

### PC (Windows 10 or 11)

1. Open **PowerShell** and install the tools:

   ```powershell
   winget install -e --id Git.Git
   winget install -e --id Python.Python.3.14
   winget install -e --id Gyan.FFmpeg
   ```

2. Close PowerShell and open it again, so it can find the new tools.

3. Download and set up Karaoke Prep:

   ```powershell
   cd ~
   git clone https://github.com/jayjaybeeuk/karaoke-prep.git
   cd karaoke-prep
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

4. Start it:

   ```powershell
   cd ~\karaoke-prep
   $env:INCOMING_DIR="incoming"; $env:MEDIA_DIR="media"; $env:CACHE_DIR="cache"
   .venv\Scripts\python src\watcher.py
   ```

### Mac (Apple Silicon: M1 or newer)

1. Install [Homebrew](https://brew.sh/), then open **Terminal** and install the tools:

   ```bash
   brew install git python@3.14 ffmpeg-full
   ```

2. Download Karaoke Prep:

   ```bash
   cd ~
   git clone https://github.com/jayjaybeeuk/karaoke-prep.git
   ```

3. Set it up:

   ```bash
   cd ~/karaoke-prep
   python3.14 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

4. Start it:

   ```bash
   cd ~/karaoke-prep
   export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"
   INCOMING_DIR=incoming MEDIA_DIR=media CACHE_DIR=cache .venv/bin/python src/watcher.py
   ```

The Homebrew package has to be `ffmpeg-full`, because plain `ffmpeg` can't draw lyrics. Intel Macs
can't install Demucs directly, so use [Docker](#docker-compose) instead.

### Make your first video

1. Wait for the message `Watching incoming for new MP3s...`
2. Open <http://127.0.0.1:8080> in your browser.
3. Click **Add songs** and choose an MP3. If you have a `.lrc` lyrics file for it, give it the same
   name as the MP3 and choose both.
4. Wait for the song to move from **Getting ready** to **Songs**, then click **Sing**. The first
   song takes longer because the vocal removal model has to download.

The videos are also saved in the `media` folder. Press **Ctrl+C** to stop. To use it again, repeat
step 4 for your computer.

### If something goes wrong

| Message | What to do |
|---------|------------|
| `the web interface can't use 127.0.0.1:8080` | Something else is using the port. Set `WEB_PORT` to another number, such as `8090` |
| `ffmpeg is not installed` | Open a new terminal window. If it still appears, repeat step 1 |
| `ffmpeg was built without libass` | On a Mac, run the `export PATH` line from step 4 first |
| `LRCLIB lookup failed` | Check your internet connection, then stop and start it again to retry |
| `No synced lyrics found` | The video has no lyrics. Add a `.lrc` file, move the video out of `media`, then stop and start it again |

## Development

Needs Python 3.12 or newer. From the project folder, with FFmpeg on your `PATH`:

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

Spleeter is optional. It can't share an environment with the other dependencies because it needs
Python 3.11 or older, so install its command separately and make sure `spleeter` is on your `PATH`.

## License

MIT
