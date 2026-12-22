# AGENTS.md — NEPSE Backend Deployment & Operations

## Local Development Services (Full Stack)
To run the full NEPSE platform locally, all of the following services must be running:

| # | Service | Directory | Command | Endpoint / Notes |
|---|---------|-----------|---------|------------------|
| 1 | PostgreSQL & Redis | `backend/` | `docker compose up -d` | Postgres `localhost:5433`, Redis `localhost:6380` |
| 2 | Django ASGI / API Server | `backend/` | `.venv/bin/python manage.py runserver 0.0.0.0:8000` | `http://localhost:8000/api/v1/` & `ws://localhost:8000/ws/notifications/` |
| 3 | Celery Worker | `backend/` | `.venv/bin/python -m celery -A config worker -l info` | Runs async data sync, alerts, paper trading & technical analysis tasks |
| 4 | Celery Beat Scheduler | `backend/` | `.venv/bin/python -m celery -A config beat -l info` | Schedules periodic market/price/index/floorsheet/TA tasks (Sun–Thu 11:00–15:30 NPT) |
| 5 | Telegram Bot Daemon *(optional)* | `backend/` | `.venv/bin/python manage.py run_telegram_bot` | Only run locally with a separate dev bot token — running the production token locally conflicts (`409 Conflict`) with `nepse-vps` |
| 6 | Next.js Frontend | `frontend/` | `npm run dev` | `http://localhost:3000` (Turbopack) |

> **Tip:** Always invoke Celery via `.venv/bin/python -m celery` rather than `.venv/bin/celery` so it remains resilient if the project directory path changes.

### Local Data Fetch / Sync Commands
Run from `backend/` using `.venv/bin/python manage.py <command>`:
```bash
# Core market, sectors, securities, indices, and prices
.venv/bin/python manage.py sync_sectors
.venv/bin/python manage.py sync_securities
.venv/bin/python manage.py sync_market
.venv/bin/python manage.py sync_indices
.venv/bin/python manage.py sync_prices

# Historical backfill, floorsheet, and fundamentals
.venv/bin/python manage.py bootstrap_yonepse_data
.venv/bin/python manage.py sync_floorsheet
.venv/bin/python manage.py sync_fundamental_metrics

# Verify local database coverage & integrity
.venv/bin/python manage.py check_market_data
.venv/bin/python manage.py check_price_data
```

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
