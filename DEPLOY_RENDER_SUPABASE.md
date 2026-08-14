# LiSync V0.4 — Render + Supabase deployment

## Render

Build command:
```bash
python -m pip install -r requirements.txt
```

Start command:
```bash
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT
```

Health check:
```text
/health
```

Required environment variables:
- ENVIRONMENT=production
- SECRET_KEY
- DATABASE_URL
- STORAGE_MODE=s3
- S3_ENDPOINT_URL
- S3_REGION
- S3_BUCKET=lisync-media
- S3_ACCESS_KEY_ID
- S3_SECRET_ACCESS_KEY

Optional sync tuning:
- SYNC_LEAD_MS=900
- SYNC_PREPARE_TIMEOUT_MS=5000

## Fresh database

If this Supabase project is dedicated to LiSync, run `SUPABASE_FRESH_RESET.sql` in Supabase SQL Editor, then redeploy/restart LiSync. The application will recreate the six tables defined by `backend/app/models.py`.

## Git deployment

```bash
git add -A
git commit -m "LiSync V0.4 clean production release"
git push origin main
```
