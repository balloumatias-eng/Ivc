# Telegram Music Bot (Railway)

## Files
- `app.py`: Telegram bot source. It reads `cookies.txt` beside the app by default.
- `Dockerfile`: installs FFmpeg and starts `app.py`.
- `requirements.txt`: Python dependencies.

## Railway variables
Required:
- `BOT_TOKEN`: token from BotFather.

Optional:
- `MAX_DURATION_SECONDS=900`
- `MAX_UPLOAD_MB=49`
- `LOG_LEVEL=INFO`
- `YOUTUBE_COOKIES_FILE=/data/cookies.txt`: path to a privately mounted cookies file (recommended for Railway).
- `YOUTUBE_COOKIES_BASE64`: alternative secret variable containing Base64-encoded Netscape cookies; takes priority over the file path.

## Add cookies safely
Do not put real `cookies.txt` in GitHub or in this ZIP. The `.gitignore` excludes it. For Railway, attach a private Volume, upload/place a fresh `cookies.txt` at `/data/cookies.txt`, then set `YOUTUBE_COOKIES_FILE=/data/cookies.txt` in Variables. If you run locally, put `cookies.txt` beside `app.py`.

Cookies grant access to your signed-in account. Use only a session you control, never share the file, and revoke/rotate the session if it was exposed. Cookies can expire and do not guarantee YouTube will allow every request.
