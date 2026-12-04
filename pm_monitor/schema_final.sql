-- ===================================================================
-- Standalone Prediction-Market Monitoring Bot — Final Corrected Schema
-- PostgreSQL 17+ / psycopg2
-- All parameter placeholders use %s (psycopg2 convention).
-- All row access uses dict-cursor (psycopg2.extras.RealDictCursor).
-- ===================================================================

-- ===================================================================
-- markets: one row per market per venue
-- ===================================================================
CREATE TABLE markets (
    id              BIGSERIAL PRIMARY KEY,

    venue           TEXT NOT NULL CHECK (venue IN ('polymarket', 'kalshi')),

    -- Polymarket identifiers (stored separately)
    pm_gamma_market_id   TEXT,
    pm_condition_id      TEXT,
    pm_yes_token_id      TEXT,
    pm_no_token_id       TEXT,
    pm_event_id          TEXT,

    -- Kalshi identifiers
    kalshi_ticker         TEXT,
    kalshi_series_ticker  TEXT,

    -- shared metadata
    title              TEXT,
    category           TEXT,
    question           TEXT,

    -- timing
    close_time_discovered TIMESTAMPTZ NOT NULL,
    close_time_current    TIMESTAMPTZ,
    close_time_changed    BOOLEAN DEFAULT FALSE,

    created_at        TIMESTAMPTZ DEFAULT NOW(),
    updated_at        TIMESTAMPTZ DEFAULT NOW(),

    -- status: 'open' is the default and remains during resolution retries
    -- 'resolved' = definitive yes/no result confirmed
    -- 'cancelled' / 'voided' / 'expired' = venue-reported non-resolution
    status            TEXT NOT NULL DEFAULT 'open'
                       CHECK (status IN ('open', 'resolved', 'cancelled', 'voided', 'expired')),
    outcome           TEXT CHECK (outcome IN ('yes', 'no', NULL)),

    -- settlement: AUTHORITATIVE location for settlement timestamp
    -- settlement_ts = actual settlement time (from venue API, if available)
    -- settlement_ts_is_proxy = TRUE when settlement_ts is actually resolution_observed_at
    settlement_ts           TIMESTAMPTZ,
    settlement_ts_is_proxy  BOOLEAN DEFAULT FALSE,

    -- cancellation/void reason
    cancellation_reason     TEXT,

    -- persistent resolution retry tracking (survives restarts)
    resolution_retry_count    INTEGER NOT NULL DEFAULT 0,
    resolution_last_attempt_at TIMESTAMPTZ,
    resolution_retry_state    TEXT NOT NULL DEFAULT 'normal'
                               CHECK (resolution_retry_state IN ('normal', 'retrying', 'retry_exhausted')),

    -- volume & fees
    volume            DOUBLE PRECISION,
    volume_status     TEXT DEFAULT 'available'
                      CHECK (volume_status IN ('available', 'missing', 'pending_verification')),
    pm_fee_rate       DOUBLE PRECISION,
    kalshi_fee_multiplier DOUBLE PRECISION DEFAULT 1.0,

    -- raw audit
    raw_json          JSONB
);

-- R5.1-5: Separate partial unique indexes per venue (no redundant table constraint)
-- PM: one row per gamma_market_id where venue = 'polymarket'
CREATE UNIQUE INDEX markets_pm_gamma_id_unique
    ON markets (pm_gamma_market_id)
    WHERE venue = 'polymarket';

-- Kalshi: one row per ticker where venue = 'kalshi'
CREATE UNIQUE INDEX markets_kalshi_ticker_unique
    ON markets (kalshi_ticker)
    WHERE venue = 'kalshi';


-- ===================================================================
-- status_events: log of all status/timing changes
-- ===================================================================
CREATE TABLE status_events (
    id              BIGSERIAL PRIMARY KEY,
    market_id       BIGINT NOT NULL REFERENCES markets(id),
    old_status      TEXT,
    new_status      TEXT NOT NULL,
    event_type      TEXT NOT NULL,   -- 'discovery', 'close_time_change', 'horizon_recalc',
                                     -- 'resolution', 'cancellation', 'volume_update', 'retry_state_change'
    reason          TEXT,
    details         JSONB,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX status_events_market_id ON status_events (market_id);


-- ===================================================================
-- price_series: raw price observations (audit + entry price extraction)
-- ===================================================================
CREATE TABLE price_series (
    id              BIGSERIAL PRIMARY KEY,
    market_id       BIGINT NOT NULL REFERENCES markets(id),

    ts              TIMESTAMPTZ NOT NULL,
    fidelity        INTEGER NOT NULL,

    -- Polymarket: trade-derived historical YES price (NOT a midpoint)
    pm_yes_history_price  DOUBLE PRECISION,

    -- Kalshi candle fields (raw, for provenance audit)
    kalshi_price_open   DOUBLE PRECISION,
    kalshi_price_close  DOUBLE PRECISION,
    kalshi_yes_bid_open  DOUBLE PRECISION,
    kalshi_yes_bid_close DOUBLE PRECISION,
    kalshi_yes_ask_open  DOUBLE PRECISION,
    kalshi_yes_ask_close DOUBLE PRECISION,
    kalshi_volume_fp     DOUBLE PRECISION,

    no_price_implied   DOUBLE PRECISION,

    created_at      TIMESTAMPTZ DEFAULT NOW(),

    UNIQUE (market_id, ts, fidelity)
);


-- ===================================================================
-- horizon_schedule: pending/completed/missed horizon tasks
-- ===================================================================
CREATE TABLE horizon_schedule (
    id              BIGSERIAL PRIMARY KEY,
    market_id       BIGINT NOT NULL REFERENCES markets(id),
    horizon         TEXT NOT NULL CHECK (horizon IN ('30d', '7d', '24h')),
    target_ts       TIMESTAMPTZ NOT NULL,
    target_ts_original TIMESTAMPTZ,   -- preserved original target (for close-time change audit)
    window_start    TIMESTAMPTZ NOT NULL,

    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'in_progress', 'completed', 'missed')),
    missed_reason   TEXT,
    attempt_count   INTEGER DEFAULT 0,
    last_attempt_at TIMESTAMPTZ,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW(),

    UNIQUE (market_id, horizon)
);


-- ===================================================================
-- observations: one row per (market, horizon) qualifying observation
-- NOTE: NO row is created for missed horizons.
-- ===================================================================
CREATE TABLE observations (
    id              BIGSERIAL PRIMARY KEY,
    market_id       BIGINT NOT NULL REFERENCES markets(id),
    horizon         TEXT NOT NULL CHECK (horizon IN ('30d', '7d', '24h')),

    -- FROZEN BAND: calculated from YES price at observation timestamp
    band            TEXT NOT NULL
                    CHECK (band IN ('1-5', '5-10', '10-15', '15-20')),

    target_ts       TIMESTAMPTZ NOT NULL,
    entry_ts        TIMESTAMPTZ NOT NULL,
    entry_window_start TIMESTAMPTZ NOT NULL,
    entry_window_end   TIMESTAMPTZ NOT NULL,

    -- price integrity
    -- R5.2: yes_price/no_price are NULLABLE parsed-price fields.
    -- When the raw price is missing or non-numeric, these columns are NULL
    -- and the raw value is preserved in raw_price_audit (JSONB).
    -- Invalid entries are excluded from P&L via scenario_validity columns.
    yes_price       DOUBLE PRECISION,
    no_price        DOUBLE PRECISION,
    raw_price_audit JSONB,
    price_kind      TEXT NOT NULL
                    CHECK (price_kind IN
                           ('reconstructed_implied_ask',
                            'indicative_close',
                            'proxy_estimated')),
    price_source    TEXT,

    -- PM proxy reference
    pm_yes_history_price    DOUBLE PRECISION,
    pm_half_spread_used     DOUBLE PRECISION,
    pm_yes_bid_proxy        DOUBLE PRECISION,

    -- Kalshi volume at entry
    volume_at_entry     DOUBLE PRECISION,
    volume_completeness  TEXT CHECK (volume_completeness IN
                        ('complete', 'partial_lower_bound', NULL)),

    -- cost scenario auditability
    -- R5.2: NULLABLE — when the parsed price is missing/non-numeric,
    -- these are NULL. Raw values preserved in raw_price_audit (JSONB).
    fee_base             DOUBLE PRECISION,
    entry_cost_base      DOUBLE PRECISION,
    no_price_stress      DOUBLE PRECISION,
    fee_stress           DOUBLE PRECISION,
    entry_cost_stress    DOUBLE PRECISION,
    no_price_wide        DOUBLE PRECISION,
    fee_wide             DOUBLE PRECISION,
    entry_cost_wide      DOUBLE PRECISION,

    -- scenario validity: exactly three classifications
    -- 'valid'               = 0 <= entry price <= 1 (finite, in range)
    -- 'uneconomic_invalid'  = finite entry price > 1
    -- 'price_out_of_bounds' = price < 0, OR non-finite (NaN, ±Infinity),
    --                         OR missing/non-numeric (NULL parsed price)
    --   Invalid prices are preserved for audit but never enter P&L.
    -- R5.4: No DEFAULT — application always sets explicitly.
    -- R5.4: Full CHECK constraints enforce the complete classification rules
    --   at the database level. The database rejects any contradictory
    --   price/classification combination.
    --   Rule: NULL → price_out_of_bounds; 0..1 → valid; >1 → uneconomic_invalid;
    --         <0, NaN, ±Infinity → price_out_of_bounds.
    --   PostgreSQL: NaN = NaN is TRUE, so explicit comparisons work.
    --   Finite = NOT NaN AND NOT 'Infinity' AND NOT '-Infinity'.
    scenario_validity_base    TEXT NOT NULL
                              CHECK (scenario_validity_base IN
                                     ('valid', 'uneconomic_invalid', 'price_out_of_bounds'))
                              CHECK (
                                (no_price IS NULL AND scenario_validity_base = 'price_out_of_bounds')
                                OR (no_price IS NOT NULL
                                    AND no_price != 'NaN'::float8
                                    AND no_price != 'Infinity'::float8
                                    AND no_price != '-Infinity'::float8
                                    AND no_price >= 0 AND no_price <= 1
                                    AND scenario_validity_base = 'valid')
                                OR (no_price IS NOT NULL
                                    AND no_price != 'NaN'::float8
                                    AND no_price != 'Infinity'::float8
                                    AND no_price != '-Infinity'::float8
                                    AND no_price > 1
                                    AND scenario_validity_base = 'uneconomic_invalid')
                                OR (no_price IS NOT NULL
                                    AND (no_price = 'NaN'::float8
                                         OR no_price = 'Infinity'::float8
                                         OR no_price = '-Infinity'::float8
                                         OR no_price < 0)
                                    AND scenario_validity_base = 'price_out_of_bounds')
                              ),
    scenario_validity_stress  TEXT NOT NULL
                              CHECK (scenario_validity_stress IN
                                     ('valid', 'uneconomic_invalid', 'price_out_of_bounds'))
                              CHECK (
                                (no_price_stress IS NULL AND scenario_validity_stress = 'price_out_of_bounds')
                                OR (no_price_stress IS NOT NULL
                                    AND no_price_stress != 'NaN'::float8
                                    AND no_price_stress != 'Infinity'::float8
                                    AND no_price_stress != '-Infinity'::float8
                                    AND no_price_stress >= 0 AND no_price_stress <= 1
                                    AND scenario_validity_stress = 'valid')
                                OR (no_price_stress IS NOT NULL
                                    AND no_price_stress != 'NaN'::float8
                                    AND no_price_stress != 'Infinity'::float8
                                    AND no_price_stress != '-Infinity'::float8
                                    AND no_price_stress > 1
                                    AND scenario_validity_stress = 'uneconomic_invalid')
                                OR (no_price_stress IS NOT NULL
                                    AND (no_price_stress = 'NaN'::float8
                                         OR no_price_stress = 'Infinity'::float8
                                         OR no_price_stress = '-Infinity'::float8
                                         OR no_price_stress < 0)
                                    AND scenario_validity_stress = 'price_out_of_bounds')
                              ),
    scenario_validity_wide    TEXT NOT NULL
                              CHECK (scenario_validity_wide IN
                                     ('valid', 'uneconomic_invalid', 'price_out_of_bounds'))
                              CHECK (
                                (no_price_wide IS NULL AND scenario_validity_wide = 'price_out_of_bounds')
                                OR (no_price_wide IS NOT NULL
                                    AND no_price_wide != 'NaN'::float8
                                    AND no_price_wide != 'Infinity'::float8
                                    AND no_price_wide != '-Infinity'::float8
                                    AND no_price_wide >= 0 AND no_price_wide <= 1
                                    AND scenario_validity_wide = 'valid')
                                OR (no_price_wide IS NOT NULL
                                    AND no_price_wide != 'NaN'::float8
                                    AND no_price_wide != 'Infinity'::float8
                                    AND no_price_wide != '-Infinity'::float8
                                    AND no_price_wide > 1
                                    AND scenario_validity_wide = 'uneconomic_invalid')
                                OR (no_price_wide IS NOT NULL
                                    AND (no_price_wide = 'NaN'::float8
                                         OR no_price_wide = 'Infinity'::float8
                                         OR no_price_wide = '-Infinity'::float8
                                         OR no_price_wide < 0)
                                    AND scenario_validity_wide = 'price_out_of_bounds')
                              ),

    -- status
    status          TEXT NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'resolved', 'skipped')),

    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW(),

    CHECK (entry_ts <= target_ts),
    CHECK (entry_ts >= entry_window_start AND entry_ts <= entry_window_end),

    UNIQUE (market_id, horizon)
);


-- ===================================================================
-- resolutions: one row per resolved observation
-- ===================================================================
CREATE TABLE resolutions (
    observation_id  BIGINT PRIMARY KEY REFERENCES observations(id),

    outcome         TEXT NOT NULL CHECK (outcome IN ('yes', 'no')),
    payoff          DOUBLE PRECISION NOT NULL,

    gross_pnl       DOUBLE PRECISION NOT NULL,
    net_pnl_base    DOUBLE PRECISION NOT NULL,
    net_pnl_stress  DOUBLE PRECISION NOT NULL,
    net_pnl_wide    DOUBLE PRECISION NOT NULL,

    hold_days       DOUBLE PRECISION NOT NULL,

    -- timing: settlement_ts is AUTHORITATIVE (from markets table)
    -- cached here for query convenience; NOT a separate authoritative source
    contractual_close_ts TIMESTAMPTZ NOT NULL,
    settlement_ts        TIMESTAMPTZ,
    settlement_ts_is_proxy BOOLEAN DEFAULT FALSE,
    resolution_observed_at TIMESTAMPTZ NOT NULL,
    resolved_at         TIMESTAMPTZ DEFAULT NOW(),

    resolution_source TEXT,
    raw_resolution    JSONB
);


-- ===================================================================
-- checkpoints
-- ===================================================================
CREATE TABLE checkpoints (
    venue           TEXT NOT NULL,
    task            TEXT NOT NULL,
    cursor_value    TEXT,
    last_run_at     TIMESTAMPTZ DEFAULT NOW(),
    last_success_at TIMESTAMPTZ,
    last_error      TEXT,
    item_count      INTEGER,
    UNIQUE (venue, task)
);


-- ===================================================================
-- system_logs
-- ===================================================================
CREATE TABLE system_logs (
    id              BIGSERIAL PRIMARY KEY,
    level           TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error', 'critical')),
    venue           TEXT,
    task            TEXT,
    message         TEXT NOT NULL,
    detail          JSONB,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);


-- ===================================================================
-- alerts: DB-backed outbox with delivery policy (R5-5)
-- Delivery is AT-LEAST-ONCE: a database transaction and an external
-- Telegram send cannot guarantee atomic exactly-once delivery.
-- Flow: insert pending (transactional) → worker claims → send → update status
-- ===================================================================
CREATE TABLE alerts (
    id              BIGSERIAL PRIMARY KEY,
    alert_type      TEXT NOT NULL,
    venue           TEXT,
    message         TEXT NOT NULL,
    -- delivery state machine: pending → in_progress → sent | failed → resolved
    -- failed alerts return to pending for retry when attempt_count < max_attempts
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'in_progress', 'sent', 'failed', 'resolved')),
    -- worker claim tracking
    attempt_count   INTEGER NOT NULL DEFAULT 0,
    max_attempts    INTEGER NOT NULL DEFAULT 3,
    last_attempt_at TIMESTAMPTZ,
    -- R5.3: persistent retry backoff — failed alerts cannot be retried
    -- until next_retry_at. Set on failure to NOW() + backoff_seconds.
    -- Backoff grows exponentially: min(60 * 2^attempt_count, 3600) seconds.
    next_retry_at   TIMESTAMPTZ,
    sent_at         TIMESTAMPTZ,
    error           TEXT,
    resolved        BOOLEAN DEFAULT FALSE,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

-- Index for dedup queries and worker polling
CREATE INDEX alerts_dedup_idx ON alerts (alert_type, venue, created_at);
CREATE INDEX alerts_status_idx ON alerts (status, created_at);


-- ===================================================================
-- Views
-- ===================================================================

-- Qualifying observations by venue × band × horizon
CREATE VIEW v_qualifying_observations AS
SELECT
    m.venue,
    o.horizon,
    o.band,
    o.price_kind,
    o.status,
    COUNT(*) AS observation_count,
    AVG(o.no_price) AS avg_no_price,
    AVG(o.yes_price) AS avg_yes_price
FROM observations o
JOIN markets m ON o.market_id = m.id
WHERE o.status IN ('open', 'resolved')
GROUP BY m.venue, o.horizon, o.band, o.price_kind, o.status;


-- Scenario-specific resolved performance: each scenario filters independently
CREATE VIEW v_resolved_performance_scenarios AS
SELECT
    m.venue,
    o.horizon,
    o.band,
    -- BASE scenario (filtered on base validity)
    COUNT(*) FILTER (WHERE o.scenario_validity_base = 'valid') AS n_base_valid,
    AVG(r.net_pnl_base) FILTER (WHERE o.scenario_validity_base = 'valid') AS avg_net_base,
    SUM(r.net_pnl_base) FILTER (WHERE o.scenario_validity_base = 'valid') AS total_net_base,
    -- STRESS scenario (filtered on stress validity)
    COUNT(*) FILTER (WHERE o.scenario_validity_stress = 'valid') AS n_stress_valid,
    AVG(r.net_pnl_stress) FILTER (WHERE o.scenario_validity_stress = 'valid') AS avg_net_stress,
    SUM(r.net_pnl_stress) FILTER (WHERE o.scenario_validity_stress = 'valid') AS total_net_stress,
    -- WIDE scenario (filtered on wide validity)
    COUNT(*) FILTER (WHERE o.scenario_validity_wide = 'valid') AS n_wide_valid,
    AVG(r.net_pnl_wide) FILTER (WHERE o.scenario_validity_wide = 'valid') AS avg_net_wide,
    SUM(r.net_pnl_wide) FILTER (WHERE o.scenario_validity_wide = 'valid') AS total_net_wide,
    -- Common fields
    COUNT(*) AS n_total,
    AVG(r.hold_days) AS avg_hold_days
FROM resolutions r
JOIN observations o ON r.observation_id = o.id
JOIN markets m ON o.market_id = m.id
GROUP BY m.venue, o.horizon, o.band;


-- Missed horizons
CREATE VIEW v_missed_horizons AS
SELECT
    m.venue,
    h.horizon,
    h.missed_reason,
    COUNT(*) AS missed_count
FROM horizon_schedule h
JOIN markets m ON h.market_id = m.id
WHERE h.status = 'missed'
GROUP BY m.venue, h.horizon, h.missed_reason;


-- Invalid/out-of-bounds entries (audit only — never enter P&L)
CREATE VIEW v_invalid_entries AS
SELECT
    m.venue,
    o.horizon,
    o.band,
    o.scenario_validity_base,
    o.scenario_validity_stress,
    o.scenario_validity_wide,
    o.no_price,
    o.no_price_stress,
    o.no_price_wide
FROM observations o
JOIN markets m ON o.market_id = m.id
WHERE o.scenario_validity_base IN ('uneconomic_invalid', 'price_out_of_bounds')
   OR o.scenario_validity_stress IN ('uneconomic_invalid', 'price_out_of_bounds')
   OR o.scenario_validity_wide IN ('uneconomic_invalid', 'price_out_of_bounds');
