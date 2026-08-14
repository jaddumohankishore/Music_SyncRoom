# LiSync V0.4

**LiSync — JMK** is a real-time shared listening room built with FastAPI, WebSockets, PostgreSQL/Supabase and S3-compatible storage.

## Production-focused V0.4

- LiSync/JMK branding and responsive landing experience
- Room-code based shared listening
- WebSocket state propagation
- Server-authoritative playback position
- Clock-offset estimation between browser and server
- Pre-play readiness handshake: connected clients preload the selected song before a shared play timestamp is scheduled
- Automatic drift correction with gradual playback-rate nudging and hard correction for large drift
- Queue, next/previous, repeat, shuffle, A/B loop and playback speed
- Supabase/PostgreSQL database support
- S3-compatible/Supabase Storage support
- No legacy LiSync V1/V2/V3 artifacts in the production package

## Sync architecture

LiSync does not start playback merely when a WebSocket message arrives. For a new play command the server prepares the room, waits for currently connected clients to report the selected audio as playable, then schedules a common future start time. This reduces mobile startup skew. During playback, clients continuously compare their local position with the server-authoritative timeline and correct drift gradually.

The browser uses Web Audio-compatible timing concepts and media readiness; `AudioContext.currentTime`/scheduled audio are the appropriate browser timing primitives for future deeper Web Audio playback work.

## Required Render environment variables

- `ENVIRONMENT=production`
- `SECRET_KEY`
- `DATABASE_URL`
- `STORAGE_MODE=s3`
- `S3_ENDPOINT_URL`
- `S3_REGION`
- `S3_BUCKET`
- `S3_ACCESS_KEY_ID`
- `S3_SECRET_ACCESS_KEY`

Optional synchronization tuning:

- `SYNC_LEAD_MS=900`
- `SYNC_PREPARE_TIMEOUT_MS=5000`

## Fresh Supabase database

Run `SUPABASE_FRESH_RESET.sql` **only if this database is dedicated to LiSync**. It removes tables/views from the `public` schema. On the next LiSync startup, SQLAlchemy recreates only the tables defined in `backend/app/models.py`.

## Render start command

```bash
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT
```

## Passwordless access
LiSync does not use usernames, email addresses, passwords, or account login. Each browser receives a random anonymous guest ID stored locally in the browser.
