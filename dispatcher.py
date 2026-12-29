import hashlib
import json
import logging
import subprocess
import sys
import threading
from _thread import LockType
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from uuid import UUID, uuid4

from api_client import ApiClient, ApiResult
from config import AppConfig
from database import Database
from parse_gestor_trackme import (
    ECUADOR,
    is_speed_alert_active,
    build_positions_output,
    event_file_name,
    int_or_none,
    parse_store_values,
)
from sftp_source import HostKeyConfirmation, SftpLogSource
from sqlserver import SqlServerTurnoLookup


UpdateCallback = Callable[[dict[str, Any]], None]
RemotePathsProvider = Callable[[], list[str]]


class ProcessingCancelled(Exception):
    pass


class Dispatcher:
    OUTPUT_FILENAME = "GestorTrackMe_Sistema_1_Terminal_100000104_posiciones.json"
    LOCAL_POSITION_FIELDS = frozenset(
        {"pasajeros_suben", "pasajeros_bajan"}
    )
    DAILY_FILE_WORKERS = 4

    def __init__(
        self,
        config: AppConfig,
        database: Database,
        api_client: ApiClient,
        logger: logging.Logger,
    ) -> None:
        config.validate()
        if not config.parser_path.is_file():
            raise FileNotFoundError(
                f"No se encontró el parser configurado: {config.parser_path}"
            )
        self.config = config
        self.database = database
        self.api_client = api_client
        self.logger = logger
        self.sqlserver_turno_lookup = SqlServerTurnoLookup(config)

    def list_sftp_logs(
        self,
        confirm_host_key: HostKeyConfirmation | None = None,
    ) -> list[str]:
        return SftpLogSource(self.config, confirm_host_key).list_logs()

    def reset_sftp_cursors_from_line(
        self,
        remote_paths: list[str],
        start_line: int,
        stop_event: threading.Event,
        confirm_host_key: HostKeyConfirmation | None = None,
    ) -> int:
        if start_line < 1:
            raise ValueError("El número de línea debe ser mayor que cero.")
        if start_line == 1:
            return self.database.reset_sftp_cursors(remote_paths)

        source = SftpLogSource(self.config, confirm_host_key)
        cursors: dict[str, tuple[int, int, dict[str, Any]]] = {}
        with source.connected() as sftp:
            for remote_path in remote_paths:
                if stop_event.is_set():
                    return 0
                size = source.file_size(sftp, remote_path)
                cursor = self._cursor_before_sftp_line(
                    source,
                    sftp,
                    remote_path,
                    start_line,
                    size,
                    stop_event,
                )
                if cursor is None:
                    return 0
                cursors[remote_path] = cursor

        if stop_event.is_set():
            return 0
        reset_count = self.database.reset_sftp_cursors(remote_paths)
        for remote_path, cursor in cursors.items():
            self.database.save_sftp_cursor(remote_path, *cursor)
        return reset_count

    @staticmethod
    def _cursor_before_sftp_line(
        source: SftpLogSource,
        sftp,
        remote_path: str,
        start_line: int,
        size: int,
        stop_event: threading.Event,
    ) -> tuple[int, int, dict[str, Any]] | None:
        parser_state: dict[str, Any] = {}
        lines = source.iter_complete_lines(
            sftp, remote_path, 0, end_offset=size
        )
        for line_number, (line_start, _, line) in enumerate(lines, start=1):
            if stop_event.is_set():
                return None
            if line_number == start_line:
                return line_start, line_number - 1, parser_state
            parser_state = Dispatcher._advance_sftp_state(
                line,
                parser_state,
                consume_panic_on_gps=True,
            )
        raise ValueError(
            f"{remote_path}: no existe una línea completa número {start_line}."
        )

    def monitor_sftp_logs(
        self,
        get_remote_paths: RemotePathsProvider,
        stop_event: threading.Event,
        emit: UpdateCallback,
        confirm_host_key: HostKeyConfirmation | None = None,
    ) -> None:
        if not get_remote_paths():
            raise ValueError("Selecciona al menos un log SFTP para monitorear.")
        source = SftpLogSource(self.config, confirm_host_key)
        reported_paths: set[str] = set()
        waiting_paths: set[str] = set()
        try:
            while not stop_event.is_set():
                remote_paths = get_remote_paths()
                if not remote_paths:
                    stop_event.wait(self.config.sftp_poll_interval_seconds)
                    continue
                current_paths = set(remote_paths)
                if current_paths != reported_paths:
                    emit(
                        {
                            "type": "sftp_status",
                            "message": (
                                f"Monitoreando {len(remote_paths)} log(s) SFTP..."
                            ),
                        }
                    )
                    reported_paths = current_paths
                try:
                    with source.connected() as sftp:
                        for remote_path in remote_paths:
                            if stop_event.is_set():
                                break
                            try:
                                cursor = self.database.get_sftp_cursor(remote_path)
                                size = source.file_size(sftp, remote_path)
                                if cursor is None:
                                    emit(
                                        {
                                            "type": "sftp_status",
                                            "message": (
                                                f"{remote_path}: saltando el "
                                                "historial existente y siguiendo "
                                                "desde la última línea completa..."
                                            ),
                                        }
                                    )
                                    offset, line_number, parser_state = (
                                        self._initial_sftp_cursor(
                                            source,
                                            sftp,
                                            remote_path,
                                            size,
                                            stop_event,
                                        )
                                    )
                                    if stop_event.is_set():
                                        break
                                    self.database.save_sftp_cursor(
                                        remote_path,
                                        offset,
                                        line_number,
                                        parser_state,
                                    )
                                    emit(
                                        {
                                            "type": "sftp_status",
                                            "message": (
                                                f"{remote_path}: historial omitido "
                                                f"hasta la línea {line_number}; "
                                                "siguiendo líneas nuevas."
                                            ),
                                        }
                                    )
                                    cursor = (offset, line_number, parser_state)

                                offset, line_number, parser_state = cursor
                                if size < offset:
                                    self.logger.warning(
                                        "El log SFTP se truncó: %s (%s < %s)",
                                        remote_path,
                                        size,
                                        offset,
                                    )
                                    offset = 0
                                    line_number = 0
                                    parser_state = {}
                                    self.database.save_sftp_cursor(
                                        remote_path,
                                        offset,
                                        line_number,
                                        parser_state,
                                    )
                                    emit(
                                        {
                                            "type": "sftp_status",
                                            "message": (
                                                f"{remote_path}: el archivo se "
                                                "reinició; se retomará desde el inicio."
                                            ),
                                        }
                                    )

                                if offset >= size:
                                    if remote_path not in waiting_paths:
                                        emit(
                                            {
                                                "type": "sftp_status",
                                                "message": (
                                                    f"{remote_path}: sin líneas "
                                                    f"nuevas; cursor en línea "
                                                    f"{line_number}."
                                                ),
                                            }
                                        )
                                    waiting_paths.add(remote_path)
                                else:
                                    waiting_paths.discard(remote_path)

                                for _, line_end, line in source.iter_complete_lines(
                                    sftp,
                                    remote_path,
                                    offset,
                                ):
                                    if stop_event.is_set():
                                        break
                                    line_number += 1
                                    parser_state = self._advance_sftp_state(
                                        line,
                                        parser_state,
                                    )
                                    event = parse_store_values(line)
                                    position = self._position_from_sftp_event(
                                        event,
                                        parser_state,
                                        remote_path,
                                    )
                                    if position is not None:
                                        self._enrich_positions(
                                            position["posiciones"]
                                        )
                                    line_status = "Leída"
                                    if position is None:
                                        self.database.save_sftp_cursor(
                                            remote_path,
                                            line_end,
                                            line_number,
                                            parser_state,
                                        )
                                    else:
                                        processing_id = uuid4()
                                        output_path = self._write_sftp_position(
                                            remote_path,
                                            line_end,
                                            position,
                                        )
                                        created = self.database.record_sftp_position(
                                            processing_id,
                                            remote_path,
                                            line_end,
                                            line_number,
                                            parser_state,
                                            str(output_path),
                                        )
                                        line_status = (
                                            "Posición lista"
                                            if created
                                            else "Ya registrada"
                                        )
                                        if created:
                                            emit(
                                                {
                                                    "type": "sftp_position",
                                                    "processing_id": str(processing_id),
                                                    "output_path": str(output_path),
                                                    "position": position,
                                                    "remote_path": remote_path,
                                                    "line_number": line_number,
                                                    "total_records": 1,
                                                }
                                            )
                                    emit(
                                        {
                                            "type": "sftp_line",
                                            "remote_path": remote_path,
                                            "line_number": line_number,
                                            "status": line_status,
                                            "line": line.rstrip("\r\n"),
                                        }
                                    )
                            except OSError as exc:
                                self.logger.exception(
                                    "No se pudo leer el log SFTP %s",
                                    remote_path,
                                )
                                emit(
                                    {
                                        "type": "sftp_error",
                                        "message": f"{remote_path}: {exc}",
                                    }
                                )
                except Exception as exc:
                    self.logger.exception("Error durante el seguimiento SFTP")
                    emit(
                        {
                            "type": "sftp_error",
                            "message": f"Error durante el seguimiento SFTP: {exc}",
                        }
                    )
                stop_event.wait(self.config.sftp_poll_interval_seconds)
        finally:
            emit(
                {
                    "type": "sftp_finished",
                    "message": "Seguimiento SFTP detenido.",
                }
            )

    def monitor_sftp_daily_logs(
        self,
        start_date: str,
        stop_event: threading.Event,
        emit: UpdateCallback,
        confirm_host_key: HostKeyConfirmation | None = None,
    ) -> None:
        source = SftpLogSource(self.config, confirm_host_key)
        reported_paths: set[str] = set()
        waiting_paths: set[str] = set()
        initialized_paths: set[str] = set()
        waiting_lock = threading.Lock()
        emit(
            {
                "type": "sftp_status",
                "message": (
                    f"Seguimiento diario activo desde {start_date}; "
                    "se buscarán también las carpetas de los días siguientes."
                ),
            }
        )
        try:
            with ThreadPoolExecutor(
                max_workers=self.DAILY_FILE_WORKERS,
                thread_name_prefix="sftp-daily",
            ) as executor:
                while not stop_event.is_set():
                    try:
                        current_date = datetime.now(ECUADOR).strftime("%Y%m%d")
                        remote_paths = source.list_daily_system_logs(
                            start_date,
                            current_date,
                        )
                    except Exception as exc:
                        self.logger.exception(
                            "No se pudieron descubrir logs diarios en SFTP"
                        )
                        emit(
                            {
                                "type": "sftp_error",
                                "message": (
                                    "No se pudieron actualizar los logs diarios: "
                                    f"{exc}"
                                ),
                            }
                        )
                        stop_event.wait(self.config.sftp_poll_interval_seconds)
                        continue

                    current_paths = set(remote_paths)
                    if current_paths != reported_paths:
                        emit(
                            {
                                "type": "sftp_status",
                                "message": (
                                    f"Vigilando {len(remote_paths)} log(s) diarios "
                                    f"desde {start_date}; se actualizará la lista "
                                    "automáticamente. Hasta "
                                    f"{self.DAILY_FILE_WORKERS} archivos se "
                                    "procesan en paralelo."
                                ),
                            }
                        )
                        reported_paths = current_paths
                    if not remote_paths:
                        stop_event.wait(self.config.sftp_poll_interval_seconds)
                        continue

                    worker_count = min(
                        self.DAILY_FILE_WORKERS,
                        len(remote_paths),
                    )
                    file_groups = [
                        remote_paths[index::worker_count]
                        for index in range(worker_count)
                    ]
                    futures = [
                        executor.submit(
                            self._process_daily_sftp_file_group,
                            file_group,
                            stop_event,
                            emit,
                            confirm_host_key,
                            waiting_paths,
                            initialized_paths,
                            waiting_lock,
                        )
                        for file_group in file_groups
                    ]
                    for future in futures:
                        try:
                            future.result()
                        except Exception as exc:
                            self.logger.exception(
                                "Error durante el seguimiento SFTP diario"
                            )
                            emit(
                                {
                                    "type": "sftp_error",
                                    "message": (
                                        "Error durante el seguimiento diario: "
                                        f"{exc}"
                                    ),
                                }
                            )
                    stop_event.wait(self.config.sftp_poll_interval_seconds)
        finally:
            emit(
                {
                    "type": "sftp_finished",
                    "message": "Seguimiento diario SFTP detenido.",
                }
            )

    def _process_daily_sftp_file_group(
        self,
        remote_paths: list[str],
        stop_event: threading.Event,
        emit: UpdateCallback,
        confirm_host_key: HostKeyConfirmation | None,
        waiting_paths: set[str],
        initialized_paths: set[str],
        waiting_lock: LockType,
    ) -> None:
        source = SftpLogSource(self.config, confirm_host_key)
        with source.connected() as sftp:
            for remote_path in remote_paths:
                if stop_event.is_set():
                    return
                try:
                    self._process_daily_sftp_file(
                        source,
                        sftp,
                        remote_path,
                        stop_event,
                        emit,
                        waiting_paths,
                        initialized_paths,
                        waiting_lock,
                    )
                except Exception as exc:
                    self.logger.exception(
                        "No se pudo procesar el log diario %s",
                        remote_path,
                    )
                    emit(
                        {
                            "type": "sftp_error",
                            "message": f"{remote_path}: {exc}",
                        }
                    )

    def _process_daily_sftp_file(
        self,
        source: SftpLogSource,
        sftp,
        remote_path: str,
        stop_event: threading.Event,
        emit: UpdateCallback,
        waiting_paths: set[str],
        initialized_paths: set[str],
        waiting_lock: LockType,
    ) -> None:
        size = source.file_size(sftp, remote_path)
        with waiting_lock:
            initialize_at_tail = remote_path not in initialized_paths
        cursor = (
            None
            if initialize_at_tail
            else self.database.get_sftp_cursor(remote_path)
        )
        if cursor is None:
            offset, line_number, parser_state = self._initial_sftp_cursor(
                source,
                sftp,
                remote_path,
                size,
                stop_event,
            )
            if stop_event.is_set():
                return
            self.database.save_sftp_cursor(
                remote_path,
                offset,
                line_number,
                parser_state,
            )
            with waiting_lock:
                initialized_paths.add(remote_path)
            emit(
                {
                    "type": "sftp_status",
                    "message": (
                        f"{remote_path}: iniciando en la última línea completa "
                        "al comenzar este seguimiento; se omite el historial previo."
                    ),
                }
            )
        else:
            offset, line_number, parser_state = cursor

        if size < offset:
            self.logger.warning(
                "El log SFTP se truncó: %s (%s < %s)",
                remote_path,
                size,
                offset,
            )
            offset, line_number, parser_state = 0, 0, {}
            self.database.save_sftp_cursor(
                remote_path,
                offset,
                line_number,
                parser_state,
            )
            emit(
                {
                    "type": "sftp_status",
                    "message": (
                        f"{remote_path}: el archivo se reinició; "
                        "se retomará desde el inicio."
                    ),
                }
            )

        if offset >= size:
            with waiting_lock:
                report_waiting = remote_path not in waiting_paths
                waiting_paths.add(remote_path)
            if report_waiting:
                emit(
                    {
                        "type": "sftp_status",
                        "message": (
                            f"{remote_path}: esperando nuevas líneas "
                            f"(línea {line_number})."
                        ),
                    }
                )
            return
        with waiting_lock:
            waiting_paths.discard(remote_path)

        for _, line_end, line in source.iter_complete_lines(
            sftp,
            remote_path,
            offset,
            end_offset=size,
        ):
            if stop_event.is_set():
                break
            line_number += 1
            parser_state = self._advance_sftp_state(line, parser_state)
            event = parse_store_values(line)
            position_payload = self._position_from_sftp_event(
                event,
                parser_state,
                remote_path,
            )
            line_status = "Leída"
            if position_payload is None:
                self.database.save_sftp_cursor(
                    remote_path,
                    line_end,
                    line_number,
                    parser_state,
                )
            else:
                self._enrich_positions(position_payload["posiciones"])
                processing_id = uuid4()
                output_path = self._write_sftp_position(
                    remote_path,
                    line_end,
                    position_payload,
                )
                created = self.database.record_sftp_position(
                    processing_id,
                    remote_path,
                    line_end,
                    line_number,
                    parser_state,
                    str(output_path),
                )
                line_status = "Posición lista" if created else "Ya registrada"
                if created:
                    emit(
                        {
                            "type": "sftp_position",
                            "processing_id": str(processing_id),
                            "output_path": str(output_path),
                            "position": position_payload,
                            "remote_path": remote_path,
                            "line_number": line_number,
                            "total_records": 1,
                            "auto_send": True,
                        }
                    )
                    status = self.send_selected_positions(
                        [(processing_id, 0)],
                        stop_event,
                        emit,
                    )
                    emit({"type": "auto_send_refresh"})
                    if status == "cancelled":
                        line_status = "Envío detenido"
                    elif status == "confirmed":
                        line_status = "Confirmada"
                    else:
                        line_status = "Fallida; disponible en Historial"
                        emit(
                            {
                                "type": "sftp_status",
                                "message": (
                                    f"{remote_path}, línea {line_number}: envío "
                                    f"{status}; queda para reintento en Historial. "
                                    "Continúa el seguimiento."
                                ),
                            }
                        )

            if position_payload is not None:
                emit(
                    {
                        "type": "sftp_line",
                        "remote_path": remote_path,
                        "line_number": line_number,
                        "status": line_status,
                        "line": line.rstrip("\r\n"),
                    }
                )

    def _initial_sftp_cursor(
        self,
        source: SftpLogSource,
        sftp,
        remote_path: str,
        size: int,
        stop_event: threading.Event,
    ) -> tuple[int, int, dict[str, Any]]:
        if stop_event.is_set():
            return 0, 0, {}
        offset = source.last_complete_line_start(sftp, remote_path, size)
        return offset, 0, {}

    @staticmethod
    def _advance_sftp_state(
        line: str,
        parser_state: dict[str, Any],
        consume_panic_on_gps: bool = False,
    ) -> dict[str, Any]:
        state = dict(parser_state)
        event = parse_store_values(line)
        if not event:
            return state
        event_id = int_or_none(event.get("IdEvento"))
        for field, state_key in (
            ("LegajoConductor", "legajo"),
            ("TurnoTeoricoId", "turno"),
            ("CantidadPasajeros", "pasajeros"),
            ("PasajerosSuben", "suben"),
            ("PasajerosBajan", "bajan"),
        ):
            value = int_or_none(event.get(field))
            if value is not None and (
                field not in {"LegajoConductor", "TurnoTeoricoId"} or value > 0
            ):
                state[state_key] = value
        if event_id == 54:
            state["passenger_event"] = True
        if event_id == 57:
            file_name = event_file_name(event)
            if file_name is None:
                state.pop("file_name", None)
            else:
                state["file_name"] = file_name
        if event_id == 0:
            state["panic_pending"] = True
        elif event_id == 1 and consume_panic_on_gps:
            state["panic_pending"] = False
            state.pop("file_name", None)
        return state

    @staticmethod
    def _position_from_sftp_event(
        event: dict[str, str] | None,
        parser_state: dict[str, Any],
        remote_path: str,
    ) -> dict[str, Any] | None:
        if not event or int_or_none(event.get("IdEvento")) != 1:
            return None
        event = dict(event)
        if (
            event_file_name(event) is None
            and parser_state.get("file_name") is not None
        ):
            event["FileName"] = parser_state["file_name"]
        parser_state.pop("file_name", None)
        if not int_or_none(event.get("LegajoConductor")):
            if parser_state.get("legajo") is not None:
                event["LegajoConductor"] = str(parser_state["legajo"])
        if not int_or_none(event.get("TurnoTeoricoId")):
            if parser_state.get("turno") is not None:
                event["TurnoTeoricoId"] = str(parser_state["turno"])

        file_stem = PurePosixPath(remote_path).stem
        envio_id = (
            file_stem[: -len("_index_0")]
            if file_stem.endswith("_index_0")
            else file_stem
        )
        initial_passenger_counts = None
        if parser_state.get("passenger_event"):
            initial_passenger_counts = {
                "suben": parser_state.get("suben", 0),
                "bajan": parser_state.get("bajan", 0),
            }
        result = build_positions_output(
            [event],
            envio_id,
            previous_speed_alert_active=parser_state.get(
                "speed_alert_active",
                False,
            ),
            initial_panic_pending=parser_state.get("panic_pending", False),
            initial_passenger_counts=initial_passenger_counts,
        )
        if not result["posiciones"]:
            return None
        position = result["posiciones"][0]
        parser_state["speed_alert_active"] = is_speed_alert_active(event)
        if parser_state.get("panic_pending"):
            position["boton_panico"] = True
            parser_state["panic_pending"] = False
        if "CantidadPasajeros" not in event and parser_state.get("pasajeros") is not None:
            position["pasajeros_a_bordo"] = parser_state["pasajeros"]
        if parser_state.get("passenger_event"):
            doors = position["puertas"]
            doors[0]["subidas"] = parser_state.get("suben", 0)
            doors[1]["bajadas"] = parser_state.get("bajan", 0)
            parser_state["passenger_event"] = False
        return result

    def _write_sftp_position(
        self,
        remote_path: str,
        byte_offset: int,
        payload: dict[str, Any],
    ) -> Path:
        path_hash = hashlib.sha256(remote_path.encode("utf-8")).hexdigest()[:16]
        output_path = (
            self.config.output_dir
            / "sftp"
            / path_hash
            / f"{byte_offset}.json"
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        return output_path

    def process_file(
        self,
        source_path: Path,
        stop_event: threading.Event,
        emit: UpdateCallback,
    ) -> UUID:
        source_path = source_path.resolve()
        if not source_path.is_file():
            raise FileNotFoundError(f"No se encontró el archivo: {source_path}")

        processing_id = uuid4()
        self.database.create_run(
            processing_id,
            source_path.name,
            str(source_path),
        )
        self.logger.info(
            "Iniciando procesamiento %s para %s",
            processing_id,
            source_path,
        )
        try:
            emit(
                {
                    "type": "stage",
                    "processing_id": str(processing_id),
                    "message": "Procesando el log con el parser...",
                }
            )
            output_path = self._run_parser(
                source_path,
                processing_id,
                stop_event,
            )
            payload = self._read_payload(output_path)
            self._enrich_positions(payload["posiciones"])
            self._write_payload(output_path, payload)
            total_records = len(payload["posiciones"])
            if not total_records:
                raise ValueError(
                    "El parser no encontró posiciones para enviar; "
                    "no se realizó ninguna solicitud."
                )
            self.database.update_run(
                processing_id,
                status="parsed",
                total_records=total_records,
                output_path=str(output_path),
            )
            emit(
                {
                    "type": "parsed",
                    "processing_id": str(processing_id),
                    "output_path": str(output_path),
                    "total_records": total_records,
                }
            )
            emit(
                {
                    "type": "finished",
                    "processing_id": str(processing_id),
                    "status": "parsed",
                    "message": (
                        f"Procesamiento listo: {total_records:,} posiciones. "
                        "Presiona «Enviar posiciones» cuando quieras enviarlas."
                    ),
                }
            )
            return processing_id
        except ProcessingCancelled as exc:
            self.database.update_run(
                processing_id,
                status="cancelled",
                error_message=str(exc),
                finished=True,
            )
            self.logger.info("Procesamiento %s cancelado: %s", processing_id, exc)
            emit(
                {
                    "type": "finished",
                    "processing_id": str(processing_id),
                    "status": "cancelled",
                    "message": str(exc),
                }
            )
            return processing_id
        except Exception as exc:
            self.database.update_run(
                processing_id,
                status="failed",
                error_message=str(exc),
                finished=True,
            )
            self.logger.exception("Falló el procesamiento %s", processing_id)
            emit(
                {
                    "type": "error",
                    "processing_id": str(processing_id),
                    "message": str(exc),
                }
            )
            raise

    def send_run(
        self,
        processing_id: UUID,
        stop_event: threading.Event,
        emit: UpdateCallback,
    ) -> None:
        run_status, total_records, output_path = self.database.get_run_to_send(
            processing_id
        )
        if run_status != "parsed":
            raise ValueError(
                f"El procesamiento no está listo para envío (estado: {run_status})."
            )
        try:
            payload = self._read_payload(Path(output_path))
            if len(payload["posiciones"]) != total_records:
                raise ValueError(
                    "El archivo de posiciones no coincide con los registros "
                    "guardados para este procesamiento."
                )
            emit(
                {
                    "type": "parsed",
                    "processing_id": str(processing_id),
                    "output_path": output_path,
                    "total_records": total_records,
                    "sent_records": 0,
                    "confirmed_records": 0,
                }
            )
            self._deliver_payload(
                processing_id,
                payload,
                total_records,
                stop_event,
                emit,
            )
        except ProcessingCancelled as exc:
            self.database.update_run(
                processing_id,
                status="cancelled",
                error_message=str(exc),
                finished=True,
            )
            emit(
                {
                    "type": "finished",
                    "processing_id": str(processing_id),
                    "status": "cancelled",
                    "message": str(exc),
                }
            )
        except Exception as exc:
            self.database.update_run(
                processing_id,
                status="failed",
                error_message=str(exc),
                finished=True,
            )
            self.logger.exception("Falló el envío del procesamiento %s", processing_id)
            emit(
                {
                    "type": "error",
                    "processing_id": str(processing_id),
                    "message": str(exc),
                }
            )
            raise

    def send_selected_positions(
        self,
        selected_positions: list[tuple[UUID, int]],
        stop_event: threading.Event,
        emit: UpdateCallback,
    ) -> str:
        grouped_indexes: dict[UUID, set[int]] = {}
        for processing_id, position_index in selected_positions:
            if position_index < 0:
                raise ValueError("El índice de posición no puede ser negativo.")
            grouped_indexes.setdefault(processing_id, set()).add(position_index)
        if not grouped_indexes:
            raise ValueError("Selecciona al menos una posición para enviar.")

        prepared_runs: dict[
            UUID,
            tuple[int, list[tuple[int, dict[str, Any]]]],
        ] = {}
        for processing_id, indexes in grouped_indexes.items():
            run_status, total_records, output_path = self.database.get_run_to_send(
                processing_id
            )
            if run_status != "parsed":
                raise ValueError(
                    f"La ejecución {processing_id} no está lista para envío "
                    f"(estado: {run_status})."
                )
            payload = self._read_payload(Path(output_path))
            if len(payload["posiciones"]) != total_records:
                raise ValueError(
                    f"El archivo de posiciones de {processing_id} no coincide "
                    "con los registros guardados."
                )
            if any(index >= total_records for index in indexes):
                raise ValueError(
                    f"La ejecución {processing_id} no contiene una posición "
                    "seleccionada."
                )
            prepared_runs[processing_id] = (
                total_records,
                [
                    (
                        index,
                        self._api_position_payload(
                            payload["envio_id"],
                            payload["posiciones"][index],
                        ),
                    )
                    for index in sorted(indexes)
                ],
            )

        for processing_id, (total_records, positions) in prepared_runs.items():
            emit(
                {
                    "type": "stage",
                    "processing_id": str(processing_id),
                    "message": (
                        f"Enviando {len(positions)} posición(es) seleccionada(s) "
                        f"de la ejecución {processing_id}..."
                    ),
                }
            )
            try:
                status = self._deliver_positions(
                    processing_id,
                    positions,
                    total_records,
                    0,
                    0,
                    stop_event,
                    emit,
                    count_attempted_positions=True,
                )
                if status != "confirmed":
                    return status
            except ProcessingCancelled as exc:
                self.database.update_run(
                    processing_id,
                    status="cancelled",
                    error_message=str(exc),
                    finished=True,
                )
                emit(
                    {
                        "type": "finished",
                        "processing_id": str(processing_id),
                        "status": "cancelled",
                        "message": str(exc),
                    }
                )
                return "cancelled"
            except Exception as exc:
                self.database.update_run(
                    processing_id,
                    status="failed",
                    error_message=str(exc),
                    finished=True,
                )
                self.logger.exception(
                    "Falló el envío de posiciones seleccionadas de %s",
                    processing_id,
                )
                raise
        return "confirmed"

    def retry_run(
        self,
        processing_id: UUID,
        stop_event: threading.Event,
        emit: UpdateCallback,
    ) -> None:
        (
            _,
            total_records,
            sent_records,
            confirmed_records,
            output_path,
            retry_items,
        ) = self.database.get_retry_items(processing_id)
        positions_to_send: list[tuple[int, dict[str, Any]]] = []
        storage_errors: list[tuple[int, str]] = []
        try:
            self.database.update_run(
                processing_id,
                status="retrying",
                error_message=None,
            )
            emit(
                {
                    "type": "parsed",
                    "processing_id": str(processing_id),
                    "output_path": output_path,
                    "total_records": total_records,
                    "sent_records": sent_records,
                    "confirmed_records": confirmed_records,
                }
            )
            attempted_indexes = set()
            sent_position_indexes = set()
            confirmed_position_indexes = set()
            for (
                position_index,
                payload,
                attempt_status,
                api_ok,
                position_stored,
            ) in retry_items:
                attempted_indexes.add(position_index)
                sent_position_indexes.add(position_index)
                if attempt_status == "confirmed" and api_ok is True:
                    confirmed_position_indexes.add(position_index)
                if (
                    attempt_status == "confirmed"
                    and api_ok is True
                    and position_stored
                ):
                    continue
                if attempt_status == "confirmed" and api_ok is True:
                    try:
                        self.database.store_positions(
                            processing_id,
                            payload["envio_id"],
                            payload["posiciones"],
                            start_index=position_index,
                        )
                    except Exception as exc:
                        storage_errors.append((position_index, str(exc)))
                        self.logger.exception(
                            "Falló el reintento de almacenamiento de la posición %s "
                            "del procesamiento %s",
                            position_index,
                            processing_id,
                        )
                else:
                    positions_to_send.append((position_index, payload))

            if len(attempted_indexes) < total_records:
                parsed_payload = self._read_payload(Path(output_path))
                if len(parsed_payload["posiciones"]) != total_records:
                    raise ValueError(
                        "El archivo de posiciones no coincide con los registros "
                        "guardados para este procesamiento."
                    )
                for position_index, position in enumerate(
                    parsed_payload["posiciones"]
                ):
                    if position_index not in attempted_indexes:
                        positions_to_send.append(
                            (
                                position_index,
                                self._api_position_payload(
                                    parsed_payload["envio_id"],
                                    position,
                                ),
                            )
                        )
            positions_to_send.sort(key=lambda item: item[0])

            self._deliver_positions(
                processing_id,
                positions_to_send,
                total_records,
                sent_records,
                confirmed_records,
                stop_event,
                emit,
                storage_errors,
                sent_position_indexes=sent_position_indexes,
                confirmed_position_indexes=confirmed_position_indexes,
            )
        except ProcessingCancelled as exc:
            self.database.update_run(
                processing_id,
                status="cancelled",
                total_records=total_records,
                sent_records=sent_records,
                confirmed_records=confirmed_records,
                error_message=str(exc),
                finished=True,
            )
            emit(
                {
                    "type": "finished",
                    "processing_id": str(processing_id),
                    "status": "cancelled",
                    "message": str(exc),
                }
            )
        except Exception as exc:
            self.database.update_run(
                processing_id,
                status="failed",
                total_records=total_records,
                sent_records=sent_records,
                confirmed_records=confirmed_records,
                error_message=str(exc),
                finished=True,
            )
            self.logger.exception("Falló el reintento de %s", processing_id)
            emit(
                {
                    "type": "error",
                    "processing_id": str(processing_id),
                    "message": str(exc),
                }
            )
            raise

    def _run_parser(
        self,
        source_path: Path,
        processing_id: UUID,
        stop_event: threading.Event,
    ) -> Path:
        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        output_path = self.config.output_dir / self.OUTPUT_FILENAME
        envio_id = source_path.stem
        if envio_id.endswith("_index_0"):
            envio_id = envio_id[: -len("_index_0")]

        command = [
            sys.executable,
            str(self.config.parser_path),
            str(source_path),
            "--output",
            str(output_path),
            "--esquema",
            "posiciones",
            "--envio-id",
            envio_id,
        ]
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        while process.poll() is None:
            if stop_event.wait(0.1):
                process.terminate()
                output, _ = process.communicate()
                self.logger.info(
                    "Salida del parser al cancelar %s: %s",
                    processing_id,
                    output.strip(),
                )
                raise ProcessingCancelled("Procesamiento detenido por el usuario.")

        output, _ = process.communicate()
        if process.returncode != 0:
            raise RuntimeError(
                f"El parser terminó con código {process.returncode}: {output.strip()}"
            )
        if stop_event.is_set():
            raise ProcessingCancelled("Procesamiento detenido por el usuario.")
        return output_path

    @staticmethod
    def _read_payload(output_path: Path) -> dict[str, Any]:
        with output_path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict) or not isinstance(
            payload.get("posiciones"), list
        ):
            raise ValueError(
                "El archivo generado por el parser no tiene el objeto "
                "esperado {envio_id, posiciones}."
            )
        if not isinstance(payload.get("envio_id"), str) or not payload["envio_id"]:
            raise ValueError("El archivo del parser debe incluir un envio_id.")
        return payload

    def _enrich_positions(self, positions: list[Any]) -> None:
        for index, position in enumerate(positions):
            if not isinstance(position, dict):
                raise ValueError(
                    f"La posición {index + 1} debe ser un objeto JSON."
                )
            viaje = position.get("viaje")
            if not isinstance(viaje, dict):
                raise ValueError(
                    f"La posición {index + 1} no contiene un objeto viaje válido."
                )
            turno_id = int_or_none(viaje.get("viaje_id"))
            if turno_id is None or turno_id <= 0:
                viaje["viaje_id"] = ""
                viaje["ruta_id"] = ""
                viaje["ruta_nombre"] = ""
            else:
                turno_metadata = self.sqlserver_turno_lookup.lookup(turno_id)
                if turno_metadata is None:
                    raise LookupError(
                        f"No existe TurnoTeorico con id {turno_id} en SQL Server."
                    )
                diagrama_servicio_id, linea_id, linea_nombre = turno_metadata
                if (
                    diagrama_servicio_id is None
                    or linea_id is None
                    or linea_nombre is None
                ):
                    raise LookupError(
                        f"TurnoTeorico {turno_id} no tiene DiagramaServicioId, "
                        "idLinea o descripción de línea asociado."
                    )
                viaje["viaje_id"] = str(diagrama_servicio_id)
                viaje["ruta_id"] = str(linea_id)
                viaje["ruta_nombre"] = str(linea_nombre)

            legajo = int_or_none(position.get("conductor_cedula"))
            if legajo is None or legajo <= 0:
                position["conductor_nombre"] = ""
            else:
                conductor = self.sqlserver_turno_lookup.lookup_conductor(legajo)
                if conductor is None:
                    raise LookupError(
                        f"No existe Conductor con legajo {legajo} en SQL Server."
                    )
                apellido, nombre = conductor
                conductor_nombre = " ".join(
                    str(value).strip()
                    for value in (apellido, nombre)
                    if value is not None and str(value).strip()
                )
                if not conductor_nombre:
                    raise LookupError(
                        f"Conductor con legajo {legajo} no tiene nombre completo."
                    )
                position["conductor_nombre"] = conductor_nombre
            position["conductor_cedula"] = "0000000000"

    @staticmethod
    def _write_payload(output_path: Path, payload: dict[str, Any]) -> None:
        with output_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)

    def _deliver_payload(
        self,
        processing_id: UUID,
        payload: dict[str, Any],
        total_records: int,
        stop_event: threading.Event,
        emit: UpdateCallback,
    ) -> None:
        if any(not isinstance(position, dict) for position in payload["posiciones"]):
            raise ValueError("Cada posición del parser debe ser un objeto JSON.")
        positions = [
            (
                position_index,
                self._api_position_payload(payload["envio_id"], position),
            )
            for position_index, position in enumerate(payload["posiciones"])
        ]
        self._deliver_positions(
            processing_id,
            positions,
            total_records,
            0,
            0,
            stop_event,
            emit,
        )

    @classmethod
    def _api_position_payload(
        cls,
        envio_id: str,
        position: dict[str, Any],
    ) -> dict[str, Any]:
        api_position = {
            key: value
            for key, value in position.items()
            if key not in cls.LOCAL_POSITION_FIELDS
        }
        alertas = position.get("alertas")
        if alertas is None:
            alertas = []
        if not isinstance(alertas, list) or any(
            not isinstance(alert, dict) for alert in alertas
        ):
            raise ValueError("El campo alertas debe ser una lista de objetos.")
        paneles = api_position.get("paneles")
        if isinstance(paneles, dict):
            api_position["paneles"] = [paneles]
        elif not isinstance(paneles, list):
            raise ValueError("El campo paneles debe ser una lista.")
        api_position["alertas"] = alertas
        return {"envio_id": envio_id, "posiciones": [api_position]}

    def _deliver_positions(
        self,
        processing_id: UUID,
        positions: list[tuple[int, dict[str, Any]]],
        total_records: int,
        sent_records: int,
        confirmed_records: int,
        stop_event: threading.Event,
        emit: UpdateCallback,
        storage_errors: list[tuple[int, str]] | None = None,
        count_attempted_positions: bool = False,
        sent_position_indexes: set[int] | None = None,
        confirmed_position_indexes: set[int] | None = None,
    ) -> str:
        api_errors: list[tuple[int, str, bool]] = []
        storage_errors = storage_errors or []
        sent_indexes = set(sent_position_indexes or ())
        confirmed_indexes = set(confirmed_position_indexes or ())

        for position_index, payload in positions:
            if stop_event.is_set():
                raise ProcessingCancelled(
                    "Procesamiento detenido antes de completar el envío."
                )
            final_status, api_confirmed, error = self._send_position(
                processing_id,
                position_index,
                payload,
                total_records,
                stop_event,
                emit,
            )
            sent_indexes.add(position_index)
            sent_records = len(sent_indexes)
            if api_confirmed:
                confirmed_indexes.add(position_index)
                confirmed_records = len(confirmed_indexes)
            elif error:
                api_errors.append(
                    (position_index, error, final_status == "rejected")
                )
            if final_status == "storage_failed" and error:
                storage_errors.append((position_index, error))

            self.database.update_run(
                processing_id,
                status="sending",
                total_records=total_records,
                sent_records=sent_records,
                confirmed_records=confirmed_records,
            )
            emit(
                {
                    "type": "position_result",
                    "processing_id": str(processing_id),
                    "position_index": position_index,
                    "status": final_status,
                    "sent_records": sent_records,
                    "confirmed_records": confirmed_records,
                    "total_records": total_records,
                    "message": error or f"Posición {position_index + 1}: {final_status}.",
                }
            )

        errors = [
            f"Posición {index + 1}: {message}"
            for index, message, _ in api_errors
        ] + [
            f"Posición {index + 1}: error de almacenamiento: {message}"
            for index, message in storage_errors
        ]
        if confirmed_records == total_records and storage_errors:
            final_run_status = "storage_failed"
        elif confirmed_records == total_records:
            final_run_status = "confirmed"
        elif confirmed_records:
            final_run_status = "partial"
        elif api_errors and all(rejected for _, _, rejected in api_errors):
            final_run_status = "rejected"
        else:
            final_run_status = "failed"
        error_message = "; ".join(errors[:5]) if errors else None
        self.database.update_run(
            processing_id,
            status=final_run_status,
            total_records=total_records,
            sent_records=sent_records,
            confirmed_records=confirmed_records,
            error_message=error_message,
            finished=True,
        )
        emit(
            {
                "type": "finished",
                "processing_id": str(processing_id),
                "status": final_run_status,
                "sent_records": sent_records,
                "confirmed_records": confirmed_records,
                "total_records": total_records,
                "message": error_message
                or (
                    "Todas las posiciones confirmadas por la API (ok=true)."
                    if final_run_status == "confirmed"
                    else f"Procesamiento finalizado: {final_run_status}."
                ),
            }
        )
        return final_run_status

    def _send_position(
        self,
        processing_id: UUID,
        position_index: int,
        payload: dict[str, Any],
        total_records: int,
        stop_event: threading.Event,
        emit: UpdateCallback,
    ) -> tuple[str, bool, str | None]:
        total_attempts = self.config.api_retries + 1
        last_result: ApiResult | None = None

        for retry_index in range(total_attempts):
            if stop_event.is_set():
                raise ProcessingCancelled(
                    "Procesamiento detenido antes de completar el envío."
                )
            attempt_number = self.database.begin_attempt(
                processing_id,
                self.api_client.endpoint,
                payload,
                position_index,
            )
            emit(
                {
                    "type": "attempt_started",
                    "processing_id": str(processing_id),
                    "attempt_number": attempt_number,
                    "position_index": position_index,
                    "total_records": total_records,
                    "message": (
                        f"Enviando posición {position_index + 1}/{total_records} "
                        f"(intento {attempt_number})..."
                    ),
                }
            )
            last_result = self.api_client.send(payload)
            api_rejected = (
                last_result.http_status is not None
                and 200 <= last_result.http_status < 300
                and last_result.ok is False
            )
            attempt_status = (
                "confirmed"
                if last_result.success
                else "rejected"
                if api_rejected
                else "failed"
            )
            self.database.complete_attempt(
                processing_id,
                attempt_number,
                http_status=last_result.http_status,
                response_json=last_result.response_json,
                response_text=last_result.response_text,
                api_ok=last_result.ok,
                status=attempt_status,
                error_message=last_result.error,
            )
            emit(
                {
                    "type": "attempt_result",
                    "processing_id": str(processing_id),
                    "attempt_number": attempt_number,
                    "position_index": position_index,
                    "http_status": last_result.http_status,
                    "ok": last_result.ok,
                    "success": last_result.success,
                    "error": last_result.error,
                    "response": last_result.response_text,
                }
            )

            if last_result.success:
                try:
                    self.database.store_positions(
                        processing_id,
                        payload["envio_id"],
                        payload["posiciones"],
                        start_index=position_index,
                    )
                except Exception as exc:
                    self.logger.exception(
                        "La API confirmó la posición %s de %s, pero falló "
                        "el almacenamiento",
                        position_index,
                        processing_id,
                    )
                    return "storage_failed", True, str(exc)
                return "confirmed", True, None

            if not last_result.retryable or retry_index + 1 >= total_attempts:
                break
            emit(
                {
                    "type": "retry_wait",
                    "position_index": position_index,
                    "message": (
                        f"Error temporal en posición {position_index + 1}; "
                        f"reintento en "
                        f"{self.config.api_retry_delay_seconds:g} s."
                    ),
                }
            )
            if stop_event.wait(self.config.api_retry_delay_seconds):
                raise ProcessingCancelled(
                    "Procesamiento detenido durante la espera de reintento."
                )

        if last_result is None:
            raise RuntimeError("No se pudo iniciar ningún intento de envío.")
        api_rejected = (
            last_result.http_status is not None
            and 200 <= last_result.http_status < 300
            and last_result.ok is False
        )
        return (
            "rejected" if api_rejected else "failed",
            False,
            last_result.error or "La API no confirmó esta posición.",
        )