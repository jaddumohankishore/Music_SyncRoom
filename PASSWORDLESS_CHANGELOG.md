# LiSync 0.5 — Passwordless

LiSync no longer has account registration, login, email, username entry, passwords, JWTs, or authentication screens.

Each browser receives a random anonymous guest ID stored in localStorage. The backend uses that ID only to keep a listener's room membership and uploaded-song ownership stable for that browser.

Joining a room is immediate; there is no join approval step. The first listener who creates a room is the room admin and controls playback.

## Database

Because the `users` table schema changed from credential-based users to anonymous guest identities, run `SUPABASE_FRESH_RESET.sql` once on the dedicated LiSync Supabase project before deploying this version. This permanently deletes old application data and lets the backend recreate the new schema.
