import json
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

import psycopg


class Database:
    def __init__(
        self,
        host: str,
        port: int,
        dbname: str,
        user: str,
        password: str,
        sslmode: str,
    ) -> None:
        self.connection_options = {
            "host": host,
            "port": port,
            "dbname": dbname,
            "user": user,
            "password": password,
            "sslmode": sslmode,
        }
        self.create_tables()

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(**self.connection_options)

    def create_tables(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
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
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS dispatcher_api_attempts (
                    attempt_id BIGSERIAL PRIMARY KEY,
                    processing_id UUID NOT NULL
                        REFERENCES dispatcher_runs(processing_id),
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
                )
                """
            )
            connection.execute(
                """
                ALTER TABLE dispatcher_api_attempts
                ADD COLUMN IF NOT EXISTS position_index INTEGER
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS dispatcher_positions (
                    processing_id UUID NOT NULL
                        REFERENCES dispatcher_runs(processing_id),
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
                )
                """
            )
            connection.execute(
                """
                ALTER TABLE dispatcher_positions
                ADD COLUMN IF NOT EXISTS pasajeros_suben INTEGER
                """
            )
            connection.execute(
                """
                ALTER TABLE dispatcher_positions
                ADD COLUMN IF NOT EXISTS pasajeros_bajan INTEGER
                """
            )
            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS dispatcher_runs_started_at_idx
                ON dispatcher_runs (started_at DESC)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS dispatcher_sftp_cursors (
                    remote_path TEXT PRIMARY KEY,
                    byte_offset BIGINT NOT NULL,
                    line_number BIGINT NOT NULL,
                    parser_state JSONB NOT NULL DEFAULT '{}'::jsonb,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS dispatcher_sftp_events (
                    remote_path TEXT NOT NULL,
                    byte_offset BIGINT NOT NULL,
                    processing_id UUID NOT NULL
                        REFERENCES dispatcher_runs(processing_id),
                    PRIMARY KEY (remote_path, byte_offset)
                )
                """
            )

    @staticmethod
    def _upsert_sftp_cursor(
        connection: psycopg.Connection,
        remote_path: str,
        byte_offset: int,
        line_number: int,
        parser_state: dict[str, Any],
    ) -> None:
        connection.execute(
            """
            INSERT INTO dispatcher_sftp_cursors
                (remote_path, byte_offset, line_number, parser_state)
            VALUES (%s, %s, %s, %s::jsonb)
            ON CONFLICT (remote_path) DO UPDATE
            SET byte_offset = EXCLUDED.byte_offset,
                line_number = EXCLUDED.line_number,
                parser_state = EXCLUDED.parser_state,
                updated_at = NOW()
            """,
            (
                remote_path,
                byte_offset,
                line_number,
                json.dumps(parser_state, ensure_ascii=False),
            ),
        )

    def get_sftp_cursor(
        self,
        remote_path: str,
    ) -> tuple[int, int, dict[str, Any]] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT byte_offset, line_number, parser_state
                FROM dispatcher_sftp_cursors
                WHERE remote_path = %s
                """,
                (remote_path,),
            ).fetchone()
        if row is None:
            return None
        parser_state = row[2]
        if isinstance(parser_state, str):
            parser_state = json.loads(parser_state)
        if not isinstance(parser_state, dict):
            raise ValueError(f"El estado SFTP guardado para {remote_path} no es válido.")
        return int(row[0]), int(row[1]), parser_state

    def save_sftp_cursor(
        self,
        remote_path: str,
        byte_offset: int,
        line_number: int,
        parser_state: dict[str, Any],
    ) -> None:
        with self._connect() as connection:
            self._upsert_sftp_cursor(
                connection,
                remote_path,
                byte_offset,
                line_number,
                parser_state,
            )

    def reset_sftp_cursors(self, remote_paths: list[str]) -> int:
        if not remote_paths:
            return 0
        with self._connect() as connection:
            for remote_path in remote_paths:
                connection.execute(
                    "DELETE FROM dispatcher_sftp_events WHERE remote_path = %s",
                    (remote_path,),
                )
                self._upsert_sftp_cursor(
                    connection,
                    remote_path,
                    0,
                    0,
                    {},
                )
        return len(remote_paths)

    def record_sftp_position(
        self,
        processing_id: UUID,
        remote_path: str,
        byte_offset: int,
        line_number: int,
        parser_state: dict[str, Any],
        output_path: str,
    ) -> bool:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO dispatcher_runs
                    (processing_id, source_filename, source_path,
                     output_path, total_records, status)
                VALUES (%s, %s, %s, %s, 1, 'parsed')
                """,
                (
                    processing_id,
                    PurePosixPath(remote_path).name,
                    remote_path,
                    output_path,
                ),
            )
            inserted = connection.execute(
                """
                INSERT INTO dispatcher_sftp_events
                    (remote_path, byte_offset, processing_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (remote_path, byte_offset) DO NOTHING
                RETURNING processing_id
                """,
                (remote_path, byte_offset, processing_id),
            ).fetchone()
            if inserted is None:
                connection.execute(
                    "DELETE FROM dispatcher_runs WHERE processing_id = %s",
                    (processing_id,),
                )
            self._upsert_sftp_cursor(
                connection,
                remote_path,
                byte_offset,
                line_number,
                parser_state,
            )
            return inserted is not None

    @staticmethod
    def _passenger_total(
        position: dict[str, Any],
        position_field: str,
        door_field: str,
    ) -> int | None:
        value = position.get(position_field)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        doors = position.get("puertas", [])
        if not isinstance(doors, list):
            return None
        return sum(
            door[door_field]
            for door in doors
            if isinstance(door, dict)
            and isinstance(door.get(door_field), int)
            and not isinstance(door.get(door_field), bool)
        )

    def store_positions(
        self,
        processing_id: UUID,
        envio_id: str,
        positions: list[dict[str, Any]],
        start_index: int = 0,
    ) -> int:
        if not isinstance(envio_id, str) or not envio_id:
            raise ValueError("El payload debe incluir un envio_id no vacío.")

        rows = []
        for position_index, position in enumerate(positions, start=start_index):
            if not isinstance(position, dict):
                raise ValueError(
                    f"La posición {position_index} no es un objeto JSON."
                )
            viaje = position.get("viaje")
            if not isinstance(viaje, dict):
                raise ValueError(
                    f"La posición {position_index} no contiene un objeto viaje."
                )
            puertas = position.get("puertas", [])
            paneles = position.get("paneles", [])
            if not isinstance(puertas, list) or not isinstance(paneles, (list, dict)):
                raise ValueError(
                    f"Puertas debe ser un arreglo y paneles un objeto o arreglo "
                    f"en la posición {position_index}."
                )
            fecha_hora = position.get("fecha_hora_gps")
            if fecha_hora is not None:
                fecha_hora = datetime.fromisoformat(fecha_hora)

            rows.append(
                (
                    processing_id,
                    position_index,
                    envio_id,
                    position.get("registro_id"),
                    position.get("consola_serie"),
                    position.get("placa"),
                    fecha_hora,
                    position.get("latitud"),
                    position.get("longitud"),
                    position.get("rumbo_grados"),
                    position.get("velocidad_kmh"),
                    position.get("odometro_total_m"),
                    position.get("precision_gps_m"),
                    position.get("encendido"),
                    position.get("version_programa"),
                    position.get("conductor_cedula"),
                    viaje.get("ruta_id"),
                    viaje.get("viaje_id"),
                    viaje.get("fecha"),
                    viaje.get("hora_inicio"),
                    position.get("pasajeros_a_bordo"),
                    position.get("boton_panico"),
                    json.dumps(puertas, ensure_ascii=False),
                    json.dumps(paneles, ensure_ascii=False),
                    self._passenger_total(
                        position,
                        "pasajeros_suben",
                        "subidas",
                    ),
                    self._passenger_total(
                        position,
                        "pasajeros_bajan",
                        "bajadas",
                    ),
                )
            )

        if not rows:
            return 0

        with self._connect() as connection:
            with connection.cursor() as cursor:
                cursor.executemany(
                    """
                    INSERT INTO dispatcher_positions (
                        processing_id, position_index, envio_id, registro_id,
                        consola_serie, placa, fecha_hora_gps, latitud, longitud,
                        rumbo_grados, velocidad_kmh, odometro_total_m,
                        precision_gps_m, encendido, version_programa,
                        conductor_cedula, viaje_ruta_id, viaje_viaje_id,
                        viaje_fecha, viaje_hora_inicio, pasajeros_a_bordo,
                        boton_panico, puertas, paneles, pasajeros_suben,
                        pasajeros_bajan
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s::jsonb, %s::jsonb, %s, %s
                    )
                    ON CONFLICT (processing_id, position_index) DO NOTHING
                    """,
                    rows,
                )
        return len(rows)

    def create_run(
        self,
        processing_id: UUID,
        source_filename: str,
        source_path: str,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO dispatcher_runs
                    (processing_id, source_filename, source_path, status)
                VALUES (%s, %s, %s, 'processing')
                """,
                (processing_id, source_filename, source_path),
            )

    def update_run(
        self,
        processing_id: UUID,
        *,
        status: str,
        total_records: int | None = None,
        sent_records: int | None = None,
        confirmed_records: int | None = None,
        output_path: str | None = None,
        error_message: str | None = None,
        finished: bool = False,
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE dispatcher_runs
                SET status = %s,
                    total_records = COALESCE(%s, total_records),
                    sent_records = COALESCE(%s, sent_records),
                    confirmed_records = COALESCE(%s, confirmed_records),
                    output_path = COALESCE(%s, output_path),
                    error_message = %s,
                    finished_at = CASE WHEN %s THEN NOW() ELSE NULL END
                WHERE processing_id = %s
                """,
                (
                    status,
                    total_records,
                    sent_records,
                    confirmed_records,
                    output_path,
                    error_message,
                    finished,
                    processing_id,
                ),
            )

    def begin_attempt(
        self,
        processing_id: UUID,
        endpoint: str,
        payload: dict[str, Any],
        position_index: int,
    ) -> int:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(MAX(attempt_number), 0) + 1
                FROM dispatcher_api_attempts
                WHERE processing_id = %s
                """,
                (processing_id,),
            ).fetchone()
            attempt_number = int(row[0])
            connection.execute(
                """
                INSERT INTO dispatcher_api_attempts
                    (processing_id, attempt_number, position_index,
                     endpoint, payload, status)
                VALUES (%s, %s, %s, %s, %s::jsonb, 'pending')
                """,
                (
                    processing_id,
                    attempt_number,
                    position_index,
                    endpoint,
                    json.dumps(payload, ensure_ascii=False),
                ),
            )
            connection.execute(
                """
                UPDATE dispatcher_runs
                SET attempts_count = %s, status = 'sending'
                WHERE processing_id = %s
                """,
                (attempt_number, processing_id),
            )
            return attempt_number

    def complete_attempt(
        self,
        processing_id: UUID,
        attempt_number: int,
        *,
        http_status: int | None,
        response_json: Any,
        response_text: str | None,
        api_ok: bool | None,
        status: str,
        error_message: str | None,
    ) -> None:
        response_json_text = (
            json.dumps(response_json, ensure_ascii=False)
            if response_json is not None
            else None
        )
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE dispatcher_api_attempts
                SET http_status = %s,
                    response_json = %s::jsonb,
                    response_text = %s,
                    api_ok = %s,
                    status = %s,
                    error_message = %s
                WHERE processing_id = %s AND attempt_number = %s
                """,
                (
                    http_status,
                    response_json_text,
                    response_text,
                    api_ok,
                    status,
                    error_message,
                    processing_id,
                    attempt_number,
                ),
            )

    def get_run_to_send(self, processing_id: UUID) -> tuple[str, int, str]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT status, total_records, COALESCE(output_path, '')
                FROM dispatcher_runs
                WHERE processing_id = %s
                """,
                (processing_id,),
            ).fetchone()
        if row is None:
            raise ValueError("No existe el procesamiento solicitado.")
        if not row[2]:
            raise ValueError("El procesamiento no tiene un archivo de posiciones.")
        return row[0], int(row[1]), row[2]

    def get_retry_items(
        self, processing_id: UUID
    ) -> tuple[
        str,
        int,
        int,
        int,
        str,
        list[tuple[int, dict[str, Any], str, bool | None, bool]],
    ]:
        with self._connect() as connection:
            run = connection.execute(
                """
                SELECT status, total_records, sent_records, confirmed_records,
                       COALESCE(output_path, '')
                FROM dispatcher_runs
                WHERE processing_id = %s
                """,
                (processing_id,),
            ).fetchone()
            if run is None:
                raise ValueError("No existe el procesamiento solicitado.")
            if run[0] not in {
                "failed",
                "rejected",
                "partial",
                "cancelled",
                "sending",
                "retrying",
                "storage_failed",
            }:
                raise ValueError(
                    f"El procesamiento no está disponible para reintento "
                    f"(estado: {run[0]})."
                )
            latest_attempts = connection.execute(
                """
                WITH latest AS (
                    SELECT DISTINCT ON (position_index)
                           position_index, payload, status, api_ok
                    FROM dispatcher_api_attempts
                    WHERE processing_id = %s AND position_index IS NOT NULL
                    ORDER BY position_index, attempt_number DESC
                )
                SELECT latest.position_index, latest.payload,
                       latest.status, latest.api_ok,
                       position_rows.position_index IS NOT NULL
                FROM latest
                LEFT JOIN dispatcher_positions AS position_rows
                    ON position_rows.processing_id = %s
                   AND position_rows.position_index = latest.position_index
                ORDER BY latest.position_index
                """,
                (processing_id, processing_id),
            ).fetchall()
        retry_items = []
        sent_records = len(latest_attempts)
        confirmed_records = sum(
            1
            for _, _, attempt_status, api_ok, _ in latest_attempts
            if attempt_status == "confirmed" and api_ok is True
        )
        for position_index, payload, attempt_status, api_ok, position_stored in latest_attempts:
            if isinstance(payload, str):
                payload = json.loads(payload)
            if not isinstance(payload, dict) or not isinstance(
                payload.get("posiciones"), list
            ) or len(payload["posiciones"]) != 1:
                raise ValueError(
                    f"El payload pendiente de la posición {position_index} "
                    "no contiene exactamente una posición."
                )
            retry_items.append(
                (
                    int(position_index),
                    payload,
                    attempt_status,
                    api_ok,
                    bool(position_stored),
                )
            )
        return (
            run[0],
            int(run[1]),
            sent_records,
            confirmed_records,
            run[4],
            retry_items,
        )

    def list_runs(self, limit: int = 100) -> list[tuple[Any, ...]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT processing_id, started_at, source_filename, status,
                       total_records, sent_records, confirmed_records,
                       attempts_count, error_message
                FROM dispatcher_runs
                ORDER BY started_at DESC
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        return list(rows)
