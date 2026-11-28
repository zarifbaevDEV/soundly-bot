# Instagram Video & Music Finder Bot

Professional Telegram bot for downloading Instagram videos and identifying music in them.

## Features

- **Video Download** — Download Instagram Reels, posts, and stories in highest available quality
- **Music Finder** — Identify music in Instagram videos and find all available versions (Original, Slowed, Remix, etc.)
- **Multi-language** — Uzbek and Russian interface
- **Rate Limiting** — Built-in protection against abuse
- **Persistent Storage** — PostgreSQL database for users, requests, and music history

## Architecture

```
bot/
├── main.py                    # Entry point
├── config.py                  # Configuration from .env
├── i18n.py                    # Localization helper
├── middlewares.py              # Rate limiting middleware
├── handlers/                  # Telegram message/callback handlers
│   ├── start.py               # /start command
│   ├── language.py            # /language, /help commands
│   ├── instagram.py           # Instagram URL detection
│   ├── video.py               # Video download flow
│   └── music.py               # Music recognition flow
├── services/                  # Business logic
│   ├── instagram_downloader.py # Video download (yt-dlp + RapidAPI)
│   ├── video_processor.py     # FFmpeg video processing
│   ├── audio_extractor.py     # Audio extraction for recognition
│   ├── music_recognition.py   # ACRCloud / AudD integration
│   ├── music_search.py        # Multi-version music search
│   └── telegram_sender.py     # File sending helpers
├── keyboards/                 # Telegram inline keyboards
│   ├── language.py
│   ├── main.py
│   └── inline.py
├── database/                  # PostgreSQL models & repositories
│   ├── models.py
│   ├── database.py
│   └── repositories.py
├── utils/                     # Utilities
│   ├── validators.py          # URL validation, SSRF protection
│   ├── file_manager.py        # Temp file management
│   └── logger.py              # Logging configuration
├── workers/                   # Background task queue
│   └── tasks.py
├── locales/                   # Translation files
│   ├── uz.json
│   └── ru.json
└── temp/                      # Temporary files (auto-cleaned)
```

## Prerequisites

- **Python 3.12+**
- **PostgreSQL** (running locally or remote)
- **Redis** (optional, for future task queue)
- **FFmpeg** and **FFprobe** installed and on PATH
- **yt-dlp** (installed via pip)

## Setup

### 1. Clone and install dependencies

```bash
cd Botim
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Install system dependencies

**macOS:**
```bash
brew install ffmpeg postgresql redis
```

**Ubuntu/Debian:**
```bash
sudo apt update
sudo apt install ffmpeg postgresql redis-server
```

### 3. Set up PostgreSQL

```bash
# Create database
createdb instagram_bot

# Or via psql
psql -c "CREATE DATABASE instagram_bot;"
```

### 4. Configure environment variables

```bash
cp .env.example .env
```

Edit `.env` and fill in your credentials:

| Variable | Required | Description |
|----------|----------|-------------|
| `BOT_TOKEN` | ✅ Yes | Telegram Bot token from [@BotFather](https://t.me/BotFather) |
| `DATABASE_URL` | ✅ Yes | PostgreSQL connection string |
| `ACRCLOUD_HOST` | 🔵 Optional | ACRCloud API host (fallback; Shazam works free without keys) |
| `ACRCLOUD_ACCESS_KEY` | 🔵 Optional | ACRCloud access key |
| `ACRCLOUD_ACCESS_SECRET` | 🔵 Optional | ACRCloud access secret |
| `AUDD_API_TOKEN` | 🔵 Optional | AudD API token (fallback music recognition) |
| `RAPIDAPI_KEY` | 🔵 Optional | RapidAPI key (fallback video download; `yt-dlp` works free) |

### 5. Get API Keys

#### Telegram Bot Token
1. Open [@BotFather](https://t.me/BotFather) in Telegram
2. Send `/newbot` and follow instructions
3. Copy the token to `BOT_TOKEN` in `.env`

#### ACRCloud (Music Recognition)
1. Register at [acrcloud.com](https://www.acrcloud.com/)
2. Create a project (Audio & Video Recognition)
3. Get Host, Access Key, and Access Secret
4. **Free tier:** 500 requests/day

#### AudD (Backup Music Recognition)
1. Register at [audd.io](https://audd.io/)
2. Get API token
3. **Free tier:** 300 requests/day

#### RapidAPI (Backup Instagram Download)
1. Register at [rapidapi.com](https://rapidapi.com/)
2. Subscribe to an Instagram downloader API
3. Get your RapidAPI key

### 6. Run the bot

```bash
python -m bot.main
```

Or:

```bash
cd Botim
python bot/main.py
```

## How It Works

### Video Download Flow
1. User sends Instagram URL → Bot validates it
2. User clicks "Download Video" → Bot downloads via yt-dlp
3. Video is checked for Telegram compatibility (H.264+AAC in MP4)
4. If needed, FFmpeg re-encodes with minimal quality loss
5. Video is sent to user, temp files are cleaned up

### Music Finder Flow
1. User sends Instagram URL → Bot validates it
2. User clicks "Find Music" → Bot downloads video
3. FFmpeg extracts audio segment (10-20s from middle)
4. ACRCloud/AudD identifies the song via audio fingerprint
5. Bot searches for versions: Original, Slowed, Remix, Nightcore, etc.
6. Results with streaming links (Spotify, YouTube, Apple Music) are shown

## API Costs Summary

| Service | Free Tier | Paid Plans |
|---------|-----------|------------|
| ACRCloud | 500 req/day | From $9/mo |
| AudD | 300 req/day | From $12/mo |
| RapidAPI | Varies by API | Varies |
| yt-dlp | Free (open source) | — |

## Security

- API keys stored in `.env` (never committed)
- Instagram URL validation with SSRF protection
- Rate limiting per user (configurable)
- Temporary files auto-cleaned
- No collection of personal user data beyond Telegram ID

## License

Private project. All rights reserved.
