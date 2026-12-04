# Standalone Prediction-Market Monitoring Bot

A standalone, self-contained Python application that monitors open
prediction markets on **Polymarket** and **Kalshi** — discovering markets,
collecting price data, scheduling observation horizons, tracking
resolutions, and delivering alerts via Telegram.

**Monitoring only.** This bot does not trade, place orders, or execute any
financial transactions. It observes and records data for research purposes.

## Project Structure

```
pm_monitor/
├── __init__.py                  # Package root
├── cli.py                       # CLI entry point (monitoring loop)
├── config.py                    # Environment-variable config dataclasses
├── requirements.txt             # Python dependencies
├── .env.example                 # Environment variable template
├── schema_final.sql             # R5.4 FROZEN PostgreSQL schema
├── README.md                    # This file
├── db/
│   ├── __init__.py              # Package exports
│   ├── connection.py            # psycopg2 connection management
│   ├── schema.py                # Schema init/verify/drop
│   └── operations.py            # DatabaseOps: all CRUD operations
├── core/
│   ├── __init__.py              # Package exports
│   ├── price_classifier.py      # R5.4 price classification rules
│   ├── cost_scenarios.py        # Frozen fee formulas, base/stress/wide
│   ├── market_identity.py       # PM outcome/token mapping, Kalshi binary check
│   ├── horizon_scheduler.py     # 30d/7d/24h horizon scheduling
│   ├── close_time.py            # Close-time change detection
│   └── resolution.py            # Resolution tracking and P&L
├── collectors/
│   ├── __init__.py              # Package exports
│   ├── base.py                  # Base collector (HTTP, rate-limit, retry)
│   ├── polymarket.py            # Polymarket Gamma + CLOB collector
│   └── kalshi.py                # Kalshi Trade API collector
├── alerts/
│   ├── __init__.py              # Package exports
│   ├── telegram.py              # Telegram alert sender
│   └── worker.py                # Alert outbox worker with backoff
├── utils/
│   ├── __init__.py              # Package exports
│   ├── logger.py                # Logging setup
│   ├── rate_limit.py            # Thread-safe sliding-window rate limiter
│   └── retry.py                 # Exponential backoff decorator
└── tests/
    ├── __init__.py
    ├── test_price_classifier.py       # R5.4 classification tests
    ├── test_cost_scenarios.py         # Fee formula and scenario tests
    ├── test_market_identity.py        # Token mapping and binary validation
    ├── test_horizon_scheduler.py      # Horizon scheduling tests
    ├── test_close_time.py             # Close-time change detection
    ├── test_resolution.py             # Resolution and P&L tests
    ├── test_alerts.py                 # Alert dedup, retry, backoff
    ├── test_db_operations.py          # Database CRUD tests
    ├── test_config.py                 # Config loading tests
    └── test_collectors.py             # Collector parsing tests
```

## Installation

### Prerequisites

- Python 3.10+
- PostgreSQL 17
- `psql` command-line tool

### Setup

```bash
# 1. Create a virtual environment
python3 -m venv venv
source venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Copy environment template and edit
cp .env.example .env
# Edit .env with your actual database credentials and Telegram settings

# 4. Create the database
createdb pm_bot

# 5. Initialize the schema
python -m pm_monitor.cli --init-db
```

## Configuration

All configuration is via environment variables. See `.env.example` for
the complete list. **No secrets are hardcoded.**

| Variable | Default | Description |
|---|---|---|
| `PM_DB_HOST` | `localhost` | PostgreSQL host |
| `PM_DB_PORT` | `5432` | PostgreSQL port |
| `PM_DB_NAME` | `pm_bot` | Database name |
| `PM_DB_USER` | `pm_bot_user` | Database user |
| `PM_DB_PASSWORD` | `change_me` | Database password |
| `PM_TELEGRAM_BOT_TOKEN` | (empty) | Telegram bot token |
| `PM_TELEGRAM_CHAT_ID` | (empty) | Telegram chat ID |
| `PM_GAMMA_API_URL` | `https://gamma-api.polymarket.com` | Polymarket Gamma API |
| `PM_CLOB_API_URL` | `https://clob.polymarket.com` | Polymarket CLOB API |
| `PM_KALSHI_API_URL` | `https://trade-api.kalshi.com/api/v2` | Kalshi Trade API v2 |
| `PM_PM_RATE_LIMIT` | `30` | PM API requests per minute |
| `PM_KALSHI_RATE_LIMIT` | `30` | Kalshi API requests per minute |
| `PM_REQUEST_TIMEOUT` | `30` | HTTP request timeout (seconds) |
| `PM_POLL_INTERVAL` | `300` | Seconds between monitoring cycles |
| `PM_DISCOVERY_LIMIT` | `100` | Max markets per discovery |
| `PM_ALERT_MAX_ATTEMPTS` | `5` | Max alert delivery attempts |
| `PM_LOG_LEVEL` | `INFO` | Logging level |

## Database Setup

The R5.4 frozen schema is in `schema_final.sql`. It defines:

- **9 tables**: `markets`, `status_events`, `price_series`,
  `horizon_schedule`, `observations`, `resolutions`, `checkpoints`,
  `system_logs`, `alerts`
- **5 indexes**: partial unique indexes per venue
- **4 views**: summary aggregates and P&L views

Initialize with:

```bash
python -m pm_monitor.cli --init-db
```

This is **safe by default**: if the schema already exists, it will skip
initialization and log a warning. To force a destructive drop and
recreate (all data will be lost):

```bash
python -m pm_monitor.cli --init-db --force
```

The `--force` flag logs a prominent warning before dropping the schema.
Use it only on a dedicated monitoring database, never on a database
containing research data.

## Running

### Initialize the database

```bash
python -m pm_monitor.cli --init-db
```

### Run all monitoring stages (default, loops)

```bash
python -m pm_monitor.cli --all
```

### Run individual stages

```bash
python -m pm_monitor.cli --discover    # Market discovery only
python -m pm_monitor.cli --poll       # One price poll cycle
python -m pm_monitor.cli --horizons   # Process due horizons
python -m pm_monitor.cli --resolve    # Check unresolved observations
python -m pm_monitor.cli --alerts     # Process pending alerts
```

### Show status

```bash
python -m pm_monitor.cli --status
```

### Set log level

```bash
python -m pm_monitor.cli --all --log-level DEBUG
```

## Testing

```bash
# Run all tests
pytest tests/ -v

# Run with coverage
pytest tests/ -v --cov=pm_monitor --cov-report=term-missing

# Run specific test file
pytest tests/test_price_classifier.py -v
```

Tests cover:

- **Price classification** (R5.4 CHECK constraints): NULL, 0–1, >1,
  negative, NaN, ±Infinity for all three scenarios
- **Cost scenarios**: PM and Kalshi fee formulas, base/stress/wide
  entry prices, P&L calculation
- **Market identity**: PM outcome/token mapping (2 outcomes, YES+NO,
  normalization, rejection of invalid types), Kalshi binary validation
- **Horizon scheduling**: 30d/7d/24h scheduling, recalculation on
  close-time change, missed horizon detection
- **Close-time detection**: status events, horizon recalculation
- **Resolution**: P&L per scenario, invalid prices excluded from P&L,
  retry state machine
- **Alerts**: dedup at creation time, exponential backoff, max-attempt
  exhaustion
- **Database operations**: all CRUD, partial unique indexes, CHECK
  constraints
- **Config**: environment variable loading, defaults
- **Collectors**: market parsing, price fetch logic

## Troubleshooting

### Database connection fails

- Verify PostgreSQL is running and accessible
- Check `PM_DB_*` variables in your `.env`
- Ensure the database user has created the database

### Schema init fails with permission error

- Run schema recreation as a PostgreSQL superuser:
  ```bash
  psql -U postgres -d pm_bot -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public; GRANT ALL ON SCHEMA public TO pm_bot_user;"
  ```

### Telegram alerts not delivered

- Verify `PM_TELEGRAM_BOT_TOKEN` and `PM_TELEGRAM_CHAT_ID` are set
- Check bot is started and has permission to send messages
- Alerts with exhausted retry attempts are marked failed permanently

### API rate limiting

- Adjust `PM_PM_RATE_LIMIT` and `PM_KALSHI_RATE_LIMIT` if needed
- The rate limiter uses a sliding window and will wait automatically

### Market discovery returns no results

- Verify API endpoints are reachable
- Check network connectivity
- Some venues may have no open markets at certain times

## Key Design Decisions

- **Monitoring only**: No trading, order execution, or financial
  transactions. Pure observation and data recording.
- **No Arena dependence**: Runs independently on any host with Python
  and PostgreSQL.
- **R5.4 frozen schema**: Full CHECK constraints enforce price
  classification rules at the database level. Invalid prices never enter
  P&L.
- **Environment-variable config**: All credentials via env vars. No
  secrets in source code.
- **Restart recovery**: Checkpoints track discovery and polling progress.
  The bot resumes from the last successful state.
- **Alert backoff**: Exponential retry with configurable max attempts.
  Failed alerts are not retried indefinitely.
- **Research/monitoring separation**: Historical backtesting and
  prospective monitoring produce separately identifiable results.
