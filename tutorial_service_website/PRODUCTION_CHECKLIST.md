# Production Checklist

## Security
- Set `APP_ENV=production`.
- Set a strong `SECRET_KEY`.
- Set `SESSION_COOKIE_SECURE=true` via production HTTPS.
- Set `SUPER_ADMIN_USERNAME`, `SUPER_ADMIN_EMAIL`, and `SUPER_ADMIN_PASSWORD`.
- Set `DATABASE_URL` to a managed PostgreSQL instance.

## Runtime
- Run with a production WSGI server (`waitress` on Windows or `gunicorn` on Linux).
- Put the app behind Nginx/Caddy for TLS termination.
- Enable request logging and error monitoring.
- Install `ffprobe` (from FFmpeg) and set `FFPROBE_PATH` so uploaded videos are verified server-side.

## Data
- Run migrations before deploy.
- Back up PostgreSQL daily.
- Test restore from backup at least once per month.

## App Config
- Set `APP_LOGO` to your final logo path under `static/`.
- Set `PASSWORD_RESET_MAX_AGE_SECONDS` to your desired reset token lifetime.
- Set `STATIC_VERSION` on each release to bust browser cache.

## Verification
- Confirm login, register, forgot password, and reset password flows.
- Confirm tutorial lock order works for new learners.
- Confirm super admin dashboard analytics loads.
