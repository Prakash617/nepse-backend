# AGENTS.md — NEPSE Backend Deployment & Operations

## Production VPS (`nepse-vps` / `meguro.com.np`)
- **Host:** `84.8.159.138` (`ubuntu@nepse-vps`), 1 GB RAM VPS
- **Project path:** `/home/ubuntu/nepse-backend`
- **Virtualenv:** `/home/ubuntu/nepse-backend/.venv`
- **Settings module:** `config.settings.production` (automatically loads `.env` via `decouple.RepositoryEnv` in `config/settings/base.py`)

## Process Management (Supervisord — NOT Docker)
Because the VPS has 1 GB RAM, **always run all backend services via `supervisord`** (lightweight, single config file, no Docker overhead):

- **Config file (in repo):** `deploy/supervisor/nepse.conf`
- **Server symlink:** `/etc/supervisor/conf.d/nepse.conf -> /home/ubuntu/nepse-backend/deploy/supervisor/nepse.conf`
- **Log directory:** `/var/log/nepse/` (10 MB × 3 rotation)
- **Process group (`nepse`):**
  1. `nepse-backend` — Daphne ASGI on `127.0.0.1:8000` (`config.asgi:application`)
  2. `nepse-celery-worker` — Celery worker (`--concurrency=1 --max-tasks-per-child=100`)
  3. `nepse-celery-beat` — Celery Beat scheduler (Sun–Thu NEPSE market hours)
  4. `nepse-telegram-bot` — Telegram alert bot (`manage.py run_telegram_bot`)

### Common Operations
```bash
# Check all 4 processes
sudo supervisorctl status

# Restart all 4 processes together after deploying code
sudo supervisorctl restart nepse:*

# Reload config after editing deploy/supervisor/nepse.conf
sudo supervisorctl reread && sudo supervisorctl update

# Tail logs
sudo supervisorctl tail -f nepse:nepse-celery-worker stderr

# Sync fundamental metrics (EPS, P/E, BVPS, PBV, ROE) for all or a single stock
.venv/bin/python manage.py sync_fundamental_metrics
.venv/bin/python manage.py sync_fundamental_metrics --symbol HATHY
```

### Fresh VPS Migration (One-Time Setup)
```bash
sudo apt update && sudo apt install -y supervisor
sudo mkdir -p /var/log/nepse && sudo chown ubuntu:ubuntu /var/log/nepse
sudo ln -sf /home/ubuntu/nepse-backend/deploy/supervisor/nepse.conf /etc/supervisor/conf.d/nepse.conf
sudo supervisorctl reread && sudo supervisorctl update
sudo supervisorctl status
```

> **Note:** Do not re-enable legacy `nepse-*.service` systemd units on servers managed by Supervisor, or processes will conflict on port 8000 and duplicate Celery/Telegram workers.
