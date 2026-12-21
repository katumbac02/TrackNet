CREATE TABLE IF NOT EXISTS dispatcher_runs (
    processing_id UUID PRIMARY KEY,
    source_filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    output_path TEXT,
    total_records INTEGER NOT NULL DEFAULT 0,
    sent_records INTEGER NOT NULL DEFAULT 0,
    confirmed_records INTEGER NOT NULL DEFAULT 0,
    attempts_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS dispatcher_api_attempts (
    attempt_id BIGSERIAL PRIMARY KEY,
    processing_id UUID NOT NULL REFERENCES dispatcher_runs(processing_id),
    attempt_number INTEGER NOT NULL,
    position_index INTEGER,
    sent_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    endpoint TEXT NOT NULL,
    payload JSONB NOT NULL,
    http_status INTEGER,
    response_json JSONB,
    response_text TEXT,
    api_ok BOOLEAN,
    status TEXT NOT NULL,
    error_message TEXT,
    UNIQUE (processing_id, attempt_number)
);

ALTER TABLE dispatcher_api_attempts
    ADD COLUMN IF NOT EXISTS position_index INTEGER;

CREATE TABLE IF NOT EXISTS dispatcher_positions (
    processing_id UUID NOT NULL REFERENCES dispatcher_runs(processing_id),
    position_index INTEGER NOT NULL,
    envio_id TEXT NOT NULL,
    registro_id BIGINT,
    consola_serie TEXT,
    placa TEXT,
    fecha_hora_gps TIMESTAMPTZ,
    latitud DOUBLE PRECISION,
    longitud DOUBLE PRECISION,
    rumbo_grados INTEGER,
    velocidad_kmh INTEGER,
    odometro_total_m BIGINT,
    precision_gps_m INTEGER,
    encendido BOOLEAN,
    version_programa TEXT,
    conductor_cedula TEXT,
    viaje_ruta_id TEXT,
    viaje_viaje_id TEXT,
    viaje_fecha TEXT,
    viaje_hora_inicio TEXT,
    pasajeros_a_bordo INTEGER,
    boton_panico BOOLEAN,
    puertas JSONB NOT NULL,
    paneles JSONB NOT NULL,
    pasajeros_suben INTEGER,
    pasajeros_bajan INTEGER,
    PRIMARY KEY (processing_id, position_index)
);

ALTER TABLE dispatcher_positions
    ADD COLUMN IF NOT EXISTS pasajeros_suben INTEGER;
ALTER TABLE dispatcher_positions
    ADD COLUMN IF NOT EXISTS pasajeros_bajan INTEGER;

CREATE INDEX IF NOT EXISTS dispatcher_runs_started_at_idx
    ON dispatcher_runs (started_at DESC);

CREATE TABLE IF NOT EXISTS dispatcher_sftp_cursors (
    remote_path TEXT PRIMARY KEY,
    byte_offset BIGINT NOT NULL,
    line_number BIGINT NOT NULL,
    parser_state JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dispatcher_sftp_events (
    remote_path TEXT NOT NULL,
    byte_offset BIGINT NOT NULL,
    processing_id UUID NOT NULL REFERENCES dispatcher_runs(processing_id),
    PRIMARY KEY (remote_path, byte_offset)
);
