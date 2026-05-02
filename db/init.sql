-- ============================================================
-- QRNE-X Database Initialization
-- PostgreSQL 16 + TimescaleDB
-- ============================================================

-- Enable required extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- TimescaleDB is optional for local development (plain Postgres works too).
DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE;
EXCEPTION
    WHEN OTHERS THEN
        RAISE NOTICE 'TimescaleDB extension not available; skipping TimescaleDB features.';
END $$;

-- ============================================================
-- ENUM TYPES
-- ============================================================

CREATE TYPE user_role AS ENUM ('admin', 'operator', 'viewer');
CREATE TYPE session_status AS ENUM ('active', 'degraded', 'closed', 'suspended');
CREATE TYPE quantum_mode AS ENUM ('mock', 'sim', 'hardware');
CREATE TYPE routing_mode AS ENUM ('hybrid', 'fallback', 'rule_based');
CREATE TYPE alert_type AS ENUM (
    'state_divergence',
    'fallback_streak',
    'inference_timeout',
    'noise_spike',
    'config_asymmetry_violated',
    'stream_lag'
);
CREATE TYPE alert_severity AS ENUM ('info', 'warning', 'critical');

-- ============================================================
-- TABLE: users
-- ============================================================

CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email           VARCHAR(255) UNIQUE NOT NULL,
    hashed_password VARCHAR(255) NOT NULL,
    role            user_role NOT NULL DEFAULT 'viewer',
    is_active       BOOLEAN NOT NULL DEFAULT true,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_users_email ON users (email);

-- Auto-update updated_at on row modification
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================
-- TABLE: sessions
-- ============================================================

CREATE TABLE sessions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    jwt_jti         VARCHAR(255) UNIQUE NOT NULL,
    config_snapshot JSONB NOT NULL,
    status          session_status NOT NULL DEFAULT 'active',
    quantum_mode    quantum_mode NOT NULL,
    fallback_streak INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL,
    closed_at       TIMESTAMPTZ,
    ip_address      INET NOT NULL
);

CREATE INDEX idx_sessions_jti ON sessions (jwt_jti);
CREATE INDEX idx_sessions_user_id ON sessions (user_id);
CREATE INDEX idx_sessions_status ON sessions (status) WHERE status = 'active';

-- ============================================================
-- TABLE: routing_events (TimescaleDB Hypertable)
-- ============================================================

CREATE TABLE routing_events (
    event_id    UUID NOT NULL DEFAULT gen_random_uuid(),
    event_time  TIMESTAMPTZ NOT NULL DEFAULT now(),
    session_id  UUID NOT NULL REFERENCES sessions(id),
    input_port  SMALLINT NOT NULL CHECK (input_port IN (1, 2, 3)),
    output_port SMALLINT NOT NULL CHECK (output_port IN (1, 2, 3)),
    isolation_db NUMERIC(6, 2) NOT NULL,
    loss_db     NUMERIC(6, 2) NOT NULL,
    confidence  NUMERIC(4, 3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    mode        routing_mode NOT NULL,
    latency_ms  NUMERIC(6, 2) NOT NULL,
    sigma_real  FLOAT8[] NOT NULL,
    sigma_imag  FLOAT8[] NOT NULL,
    noise_level FLOAT8 NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Convert to TimescaleDB hypertable (1-hour chunks)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN
        PERFORM create_hypertable('routing_events', 'event_time', chunk_time_interval => INTERVAL '1 hour');
    ELSE
        RAISE NOTICE 'TimescaleDB not installed; routing_events will remain a regular table.';
    END IF;
END $$;

CREATE INDEX idx_events_session_time ON routing_events (session_id, event_time DESC);
CREATE INDEX idx_events_fallback ON routing_events (session_id, event_time) WHERE mode = 'fallback';
CREATE INDEX idx_events_low_confidence ON routing_events (confidence) WHERE confidence < 0.75;

-- Prevent inserts on closed/suspended sessions
CREATE OR REPLACE FUNCTION check_session_active()
RETURNS TRIGGER AS $$
DECLARE
    sess_status session_status;
BEGIN
    SELECT status INTO sess_status FROM sessions WHERE id = NEW.session_id;
    IF sess_status IN ('closed', 'suspended') THEN
        RAISE EXCEPTION 'Cannot insert routing event for session with status: %', sess_status;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_routing_events_session_check
    BEFORE INSERT ON routing_events
    FOR EACH ROW
    EXECUTE FUNCTION check_session_active();

-- ============================================================
-- TABLE: signal_inputs
-- ============================================================

CREATE TABLE signal_inputs (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_id      UUID NOT NULL,
    frequency_hz  FLOAT8 NOT NULL CHECK (frequency_hz BETWEEN 100e6 AND 6e9),
    phase_rad     FLOAT8 NOT NULL CHECK (phase_rad BETWEEN -3.14159265 AND 3.14159265),
    amplitude_dbm FLOAT8 NOT NULL CHECK (amplitude_dbm BETWEEN -100 AND 30),
    snr_db        FLOAT8 NOT NULL CHECK (snr_db > -20),
    raw_payload   JSONB NOT NULL
);

CREATE INDEX idx_inputs_event_id ON signal_inputs (event_id);

-- ============================================================
-- TABLE: system_config
-- ============================================================

CREATE TABLE system_config (
    id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name                  VARCHAR(100) NOT NULL,
    matrix_a              JSONB NOT NULL,
    matrix_b              JSONB NOT NULL,
    confidence_threshold  NUMERIC(4, 3) NOT NULL CHECK (confidence_threshold BETWEEN 0 AND 1),
    fallback_threshold    NUMERIC(4, 3) NOT NULL CHECK (fallback_threshold BETWEEN 0 AND 1),
    is_current            BOOLEAN NOT NULL DEFAULT false,
    created_by            UUID REFERENCES users(id),
    created_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Enforce exactly one active config
CREATE UNIQUE INDEX idx_system_config_current ON system_config (is_current) WHERE is_current = true;

-- Validate A matrix asymmetry: A[0][1] != A[1][0]
-- and spectral radius < 1.0 on INSERT/UPDATE
CREATE OR REPLACE FUNCTION validate_matrix_a()
RETURNS TRIGGER AS $$
DECLARE
    a00 FLOAT8; a01 FLOAT8; a10 FLOAT8; a11 FLOAT8;
    trace_val FLOAT8;
    det_val FLOAT8;
    discriminant FLOAT8;
    eigen_real_1 FLOAT8;
    eigen_real_2 FLOAT8;
    eigen_imag_sq FLOAT8;
    spectral_radius FLOAT8;
BEGIN
    -- Extract matrix elements: matrix_a = [[a00, a01], [a10, a11]]
    a00 := (NEW.matrix_a->0->0)::FLOAT8;
    a01 := (NEW.matrix_a->0->1)::FLOAT8;
    a10 := (NEW.matrix_a->1->0)::FLOAT8;
    a11 := (NEW.matrix_a->1->1)::FLOAT8;

    -- Check asymmetry invariant: |A[0][1] - A[1][0]| > 1e-9
    IF ABS(a01 - a10) <= 1e-9 THEN
        RAISE EXCEPTION 'Asymmetry invariant violated: A[0][1] (%) ≈ A[1][0] (%). Matrix A must be non-symmetric (A ≠ Aᵀ).', a01, a10;
    END IF;

    -- Compute spectral radius for 2x2 matrix via eigenvalue formula
    -- eigenvalues of 2x2 = (trace ± sqrt(trace² - 4·det)) / 2
    trace_val := a00 + a11;
    det_val := a00 * a11 - a01 * a10;
    discriminant := trace_val * trace_val - 4.0 * det_val;

    IF discriminant >= 0 THEN
        -- Two real eigenvalues
        eigen_real_1 := (trace_val + SQRT(discriminant)) / 2.0;
        eigen_real_2 := (trace_val - SQRT(discriminant)) / 2.0;
        spectral_radius := GREATEST(ABS(eigen_real_1), ABS(eigen_real_2));
    ELSE
        -- Complex conjugate eigenvalues: |λ| = sqrt(det) for 2x2
        spectral_radius := SQRT(ABS(det_val));
    END IF;

    IF spectral_radius >= 1.0 THEN
        RAISE EXCEPTION 'Spectral radius constraint violated: ρ(A) = % ≥ 1.0. State evolution will diverge.', spectral_radius;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_validate_matrix_a
    BEFORE INSERT OR UPDATE ON system_config
    FOR EACH ROW
    EXECUTE FUNCTION validate_matrix_a();

-- ============================================================
-- TABLE: model_versions
-- ============================================================

CREATE TABLE model_versions (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    model_hash          VARCHAR(64) NOT NULL,
    s3_path             VARCHAR(500) NOT NULL,
    is_active           BOOLEAN NOT NULL DEFAULT false,
    performance_metrics JSONB,
    deployed_at         TIMESTAMPTZ,
    deployed_by         UUID REFERENCES users(id),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Enforce exactly one active model
CREATE UNIQUE INDEX idx_model_versions_active ON model_versions (is_active) WHERE is_active = true;

-- ============================================================
-- TABLE: alerts
-- ============================================================

CREATE TABLE alerts (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id      UUID REFERENCES sessions(id),
    alert_type      alert_type NOT NULL,
    severity        alert_severity NOT NULL,
    message         TEXT NOT NULL,
    threshold_value NUMERIC(8, 2),
    actual_value    NUMERIC(8, 2),
    resolved        BOOLEAN DEFAULT false,
    triggered_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at     TIMESTAMPTZ
);

CREATE INDEX idx_alerts_session ON alerts (session_id);
CREATE INDEX idx_alerts_unresolved ON alerts (resolved) WHERE resolved = false;

-- ============================================================
-- CONTINUOUS AGGREGATE: 5-min rolling avg isolation per session
-- ============================================================

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN
        EXECUTE $sql$
            CREATE MATERIALIZED VIEW routing_events_5min
            WITH (timescaledb.continuous) AS
            SELECT
                time_bucket('5 minutes', event_time) AS bucket,
                session_id,
                AVG(isolation_db) AS avg_isolation_db,
                AVG(loss_db) AS avg_loss_db,
                AVG(confidence) AS avg_confidence,
                COUNT(*) AS event_count,
                SUM(CASE WHEN mode = 'fallback' THEN 1 ELSE 0 END) AS fallback_count
            FROM routing_events
            GROUP BY bucket, session_id
            WITH NO DATA;
        $sql$;

        -- Refresh policy: refresh data older than 10 minutes every 5 minutes
        PERFORM add_continuous_aggregate_policy('routing_events_5min',
            start_offset       => INTERVAL '1 hour',
            end_offset         => INTERVAL '10 minutes',
            schedule_interval  => INTERVAL '5 minutes'
        );

        -- RETENTION POLICY: drop chunks older than 90 days
        PERFORM add_retention_policy('routing_events', INTERVAL '90 days');
    ELSE
        RAISE NOTICE 'TimescaleDB not installed; skipping continuous aggregates and retention policy.';
    END IF;
END $$;

-- ============================================================
-- SEED: Default admin user (password: admin123 — change in production!)
-- ============================================================

INSERT INTO users (email, hashed_password, role)
VALUES ('admin@qrne-x.io', '$2b$12$n8NWZgs/iPzM6IvYLxrfWOScSE4yiyn9ZPjd4iBeq8m0s8g2JQL/i', 'admin');

-- ============================================================
-- SEED: Default system config (stable, non-symmetric A matrix)
-- ============================================================

INSERT INTO system_config (name, matrix_a, matrix_b, confidence_threshold, fallback_threshold, is_current, created_by)
VALUES (
    'Default Config v1',
    '[[0.9, 0.3], [-0.1, 0.8]]',
    '[[1.0], [0.5]]',
    0.75,
    0.50,
    true,
    (SELECT id FROM users WHERE email = 'admin@qrne-x.io')
);
