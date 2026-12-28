# Installation

Two ways: Docker, or Python 3.11 and newer. Both need [Ollama](https://ollama.com/download).

## macOS

Run Ollama as an app, not in Docker: containers on a Mac cannot use the GPU.

```bash
brew install ollama ffmpeg pipx
brew services start ollama
pipx install git+https://github.com/hortitron/jellyfin-vision-tagger.git
jvt serve
```

With Docker Desktop the quick start from the README works too. Ollama on the Mac is reached at `host.docker.internal`.

## Linux

```bash
curl -fsSL https://ollama.com/install.sh | sh
sudo apt install ffmpeg pipx
pipx install git+https://github.com/hortitron/jellyfin-vision-tagger.git
jvt serve
```

**Docker on Linux.** Ollama listens only on 127.0.0.1, and a container cannot reach it there. Let it listen on the address of the Docker bridge:

```bash
sudo systemctl edit ollama
# add these two lines:
# [Service]
# Environment="OLLAMA_HOST=172.17.0.1"
sudo systemctl restart ollama
```

Then set `OLLAMA_URL=http://172.17.0.1:11434` in `.env`. Do not use `0.0.0.0` without a firewall: Ollama has no password.

New files belong to user 1000. If your number is different (`id -u`), set `PUID` and `PGID` in `.env`.

## Windows

```powershell
winget install Ollama.Ollama Gyan.FFmpeg Python.Python.3.13
pip install git+https://github.com/hortitron/jellyfin-vision-tagger.git
jvt serve
```

With Docker Desktop write the folder in `.env` with forward slashes: `MEDIA_FOLDER=D:/Videos`.

## Speech recognition

```bash
pipx inject jellyfin-vision-tagger faster-whisper
```

In Docker set `EXTRAS=[speech]` in `.env` and run `docker compose build`. The Whisper model is downloaded at the first use: `small` is about 500 MB.

Only the 15 seconds around every frame are recognised, not the whole sound. The model gets each picture together with the words said over it. More frames mean more speech.

## Access from other devices

The page opens only on the same computer. To open it for your network:

- Docker: change the port line in `compose.yaml` to `"8099:8099"`. The password from `.env` is already required.
- Without Docker: `JVT_PASSWORD="a long password" jvt serve --host 0.0.0.0`. Without a password the program does not start.

The connection is plain HTTP. Do not open the port to the internet: use a VPN or a reverse proxy with HTTPS.

## Update

- Docker: `git pull && docker compose up -d --build`
- pipx: `pipx reinstall jellyfin-vision-tagger`
