import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path


ECUADOR = timezone(timedelta(hours=-5))


def parse_store_values(line):
    start = line.find("@pIdEvento=")
    if start < 0:
        return None

    values = {}
    pattern = re.compile(r"@?([A-Za-z][A-Za-z0-9_]*)=(?:'([^']*)'|([^,@\r\n]+))")
    for match in pattern.finditer(line[start:]):
        key, quoted, plain = match.groups()
        value = quoted if quoted is not None else (plain.strip() if plain else "")
        if key.startswith("p") and len(key) > 1 and key[1].isupper():
            key = key[1:]
        values[key] = value
    return values


def parse_mdy(value):
    if not value:
        return None
    try:
        dt = datetime.strptime(value, "%m-%d-%Y %H:%M:%S").replace(tzinfo=ECUADOR)
        return dt.isoformat(timespec="seconds")
    except ValueError:
        return value


def parse_epoch(value):
    try:
        dt = datetime.fromtimestamp(int(value), tz=ECUADOR)
        return dt.isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        return None


def int_or_none(value):
    if value is None or value.lower() in ("", "null"):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def float_or_none(value):
    if value is None or value.lower() in ("", "null"):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_log(path):
    events = []
    header_events = []
    current_header = {}
    pending_rx = None
    pending_event_id = None

    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            rx_match = re.search(r"\bRX:\s*((?:[0-9A-Fa-f]{2}\s*)+)", line)
            if rx_match:
                timestamp_match = re.match(r"\[([^\]]+)\]", line)
                pending_rx = {
                    "fecha_hora_log": timestamp_match.group(1) if timestamp_match else None,
                    "hex": " ".join(rx_match.group(1).split())
                }

            event_id_match = re.search(
                r"-\[(Evento[^\]]*)\]-\s*Id de evento\s*:\s*(.*?)\s*$",
                line
            )
            if event_id_match:
                pending_event_id = event_id_match.group(2).strip()
                continue

            store = parse_store_values(line)
            if store:
                events.append(store)

            match = re.search(r"IdEvento\s*:\s*(\d+)\(([^)]*)\)", line)
            if match:
                current_header = {
                    "id": int(match.group(1)),
                    "name": match.group(2),
                    "details": {},
                    "rx": pending_rx,
                    "received_fields": {
                        "EventoGeo": {
                            "IdEvento": f"{match.group(1)}({match.group(2)})",
                            "Id de evento": pending_event_id
                        }
                    }
                }
                pending_rx = None
                pending_event_id = None
                header_events.append(current_header)
                continue

            if current_header:
                received_field_match = re.search(
                    r"-\[(Evento[^\]]*)\]-\s*([^:]+?)\s*:\s*(.*?)\s*$",
                    line
                )
                if received_field_match:
                    component, field, value = received_field_match.groups()
                    component = component.strip()
                    field = field.strip()
                    value = value.strip()
                    current_header["received_fields"].setdefault(
                        component, {}
                    )[field] = value
                    if component.startswith("EventoDetalle"):
                        current_header["details"].setdefault(
                            component, {}
                        )[field] = value
                        continue

                match = re.search(r"-Version\s*:\s*(\d+)", line)
                if match:
                    current_header["version"] = int(match.group(1))
                match = re.search(r"-Secuencia\s*:\s*(\d+)", line)
                if match:
                    current_header["sequence"] = int(match.group(1))
                match = re.search(r"-Sn Equipo\s*: (\d+)", line)
                if match:
                    current_header["serial"] = int(match.group(1))
                match = re.search(r"-Nro Interno\s*: (\d+)", line)
                if match:
                    current_header["internal"] = int(match.group(1))
                match = re.search(r"-Grupo Emp\s*: (\d+)", line)
                if match:
                    current_header["group"] = int(match.group(1))
                match = re.search(r"-Estado GpS\s*: (\d+)", line)
                if match:
                    current_header["gps_state"] = int(match.group(1))
                match = re.search(r"-Satelites\s*: (\d+)", line)
                if match:
                    current_header["satellites"] = int(match.group(1))
                match = re.search(r"-Hdop\s*: (-?\d+)", line)
                if match:
                    current_header["hdop"] = int(match.group(1))
                match = re.search(r"-Desvio\s*: (-?\d+)", line)
                if match:
                    current_header["deviation"] = int(match.group(1))
                match = re.search(r"-SnrProm\s*: (-?\d+)", line)
                if match:
                    current_header["snr_average"] = int(match.group(1))
                match = re.search(r"-Fecha Hora\s*: (\d+)", line)
                if match:
                    current_header["timestamp"] = int(match.group(1))
                match = re.search(r"-Latitud\s*: (-?\d+)", line)
                if match:
                    current_header["lat_raw"] = int(match.group(1))
                match = re.search(r"-Longitud\s*: (-?\d+)", line)
                if match:
                    current_header["lon_raw"] = int(match.group(1))
                match = re.search(r"-Sentido\s*: (\d+)", line)
                if match:
                    current_header["direction"] = int(match.group(1))
                match = re.search(r"-Velocidad\s*: (\d+)", line)
                if match:
                    current_header["speed"] = int(match.group(1))
                match = re.search(r"-Ver firmw\s*: (\d+)", line)
                if match:
                    current_header["firmware"] = int(match.group(1))
                match = re.search(r"-Dis Evento\s*: (-?\d+)", line)
                if match:
                    current_header["event_distance"] = int(match.group(1))
                match = re.search(r"-Legajo\s*: (\d+)", line)
                if match:
                    current_header["legajo"] = int(match.group(1))
                match = re.search(r"-Pto Ref\s*: (\d+)", line)
                if match:
                    current_header["stop"] = int(match.group(1))
                match = re.search(r"-Turno Teorico\s*: (\d+)", line)
                if match:
                    current_header["turn"] = int(match.group(1))
                match = re.search(r"-Estado\s*:\s*(\d+)(?:\s*\(([^)]*)\))?", line)
                if match:
                    current_header["state"] = int(match.group(1))
                    if match.group(2) is not None:
                        current_header["state_name"] = match.group(2).strip()
                match = re.search(r"-Id Zona\s*: (\d+)", line)
                if match:
                    current_header["zone"] = int(match.group(1))
                match = re.search(r"-Len Datos\s*: (\d+)", line)
                if match:
                    current_header["data_length"] = int(match.group(1))
                match = re.search(r"-Crc\s*: (\d+)", line)
                if match:
                    current_header["crc"] = int(match.group(1))

    return events, header_events


def bool_value(value):
    try:
        return int(value) != 0
    except (TypeError, ValueError):
        return False


def build_output(events, headers):
    latest = events[-1] if events else {}
    latest_header = headers[-1] if headers else {}

    event_history = []
    for index, event in enumerate(events):
        header = headers[index] if index < len(headers) else {}
        event_id = int_or_none(event.get("IdEvento"))
        speed = int_or_none(event.get("Velocidad"))
        direction = int_or_none(event.get("Sentido"))
        event_record = dict(header.get("received_fields", {}).get("EventoGeo", {}))
        event_record.update({
            "fecha_hora": parse_mdy(event.get("FechaHoraEquipo")),
            "secuencia": int_or_none(event.get("Secuencia")),
            "evento": {
                "id": event_id if event_id is not None else header.get("id"),
                "nombre": header.get("name")
            },
            "velocidad_kmh": speed if speed is not None else header.get("speed"),
            "sentido": direction if direction is not None else header.get("direction"),
            "estado": {
                "id": header.get("state"),
                "nombre": header.get("state_name")
            },
        })
        event_history.append(event_record)

    serial = int_or_none(latest.get("NumeroSerieEquipo"))
    if serial is None and latest_header:
        serial = latest_header.get("serial")
    internal = int_or_none(latest.get("NumeroInterno"))
    if internal is None and latest_header:
        internal = latest_header.get("internal")

    lat = float_or_none(latest.get("Latitud"))
    lon = float_or_none(latest.get("Longitud"))
    gps_fix = bool_value(latest.get("EstadoGps")) or bool_value(latest_header.get("gps_state"))
    speed = int_or_none(latest.get("Velocidad"))
    direction = int_or_none(latest.get("Sentido"))
    legajo = None
    for event in reversed(events):
        candidate = int_or_none(event.get("LegajoConductor"))
        if candidate and candidate > 0:
            legajo = candidate
            break
    if legajo is None:
        for header in reversed(headers):
            candidate = header.get("legajo")
            if candidate and candidate > 0:
                legajo = candidate
                break

    turn = None
    for event in reversed(events):
        candidate = int_or_none(event.get("TurnoTeoricoId"))
        if candidate and candidate > 0:
            turn = candidate
            break
    if turn is None:
        for header in reversed(headers):
            candidate = header.get("turn")
            if candidate and candidate > 0:
                turn = candidate
                break
    firmware = int_or_none(latest.get("VersionFirmware"))
    odometer = float_or_none(latest.get("DistTotal"))
    stop = int_or_none(latest.get("PuntoReferenciaId"))
    timestamp = latest.get("FechaHoraEquipo")
    if legajo is not None and legajo <= 0:
        legajo = None
    if turn is not None and turn <= 0:
        turn = None

    if firmware is None:
        firmware = latest_header.get("firmware")

    passenger_events = []
    for event in events:
        if int_or_none(event.get("IdEvento")) == 54:
            passenger_events.append({
                "fecha_hora": parse_mdy(event.get("TimestampPasajeros") or event.get("FechaHoraEquipo")),
                "cantidad_a_bordo": int_or_none(event.get("CantidadPasajeros")),
                "suben": int_or_none(event.get("PasajerosSuben")),
                "bajan": int_or_none(event.get("PasajerosBajan")),
                "id_punto_referencia": int_or_none(event.get("PuntoReferenciaPasajeros"))
            })

    stop_events = []
    for event in events:
        if int_or_none(event.get("IdEvento")) == 56:
            stop_events.append({
                "fecha_hora": parse_mdy(event.get("FechaHoraEquipo")),
                "latitud": float_or_none(event.get("Latitud")),
                "longitud": float_or_none(event.get("Longitud")),
                "id_punto_referencia": int_or_none(event.get("PuntoReferenciaId")),
                "estado_parada": int_or_none(event.get("EstadoParada")),
                "tiempo_en_parada": int_or_none(event.get("TiempoEnParada"))
            })

    multimedia = []
    for event in events:
        if int_or_none(event.get("IdEvento")) == 57:
            file_name = event.get("FileName")
            if not file_name or not file_name.lower().endswith(".wav"):
                continue
            multimedia.append({
                "fecha_hora": parse_mdy(event.get("TimestampGenerado") or event.get("FechaHoraEquipo")),
                "tipo": int_or_none(event.get("TipoMultimedia")),
                "archivo_wav": file_name if file_name not in (None, "", "null") else None,
                "latitud": float_or_none(event.get("Latitud")),
                "longitud": float_or_none(event.get("Longitud")),
                "velocidad_kmh": int_or_none(event.get("Velocidad"))
            })

    turn_starts = [e for e in events if int_or_none(e.get("IdEvento")) == 2]
    turn_ends = [e for e in events if int_or_none(e.get("IdEvento")) == 3]
    trip_starts = [e for e in events if int_or_none(e.get("IdEvento")) == 15]
    trip_ends = [e for e in events if int_or_none(e.get("IdEvento")) == 16]

    current_count = passenger_events[-1]["cantidad_a_bordo"] if passenger_events else 0
    current_up = passenger_events[-1]["suben"] if passenger_events else 0
    current_down = passenger_events[-1]["bajan"] if passenger_events else 0
    trip_distance = int_or_none(trip_starts[-1].get("DistTotal")) if trip_starts else None
    if trip_distance is not None and trip_distance <= 0:
        trip_distance = None
    panic = any(bool_value(e.get("IsPanico")) for e in events)
    employee = int_or_none(latest.get("GrupoId"))

    return {
        "posicion_e_identificacion": {
            "consola_serie": str(serial) if serial is not None else None,
            "consola_serie_formateada": f"CGI600-{serial}" if serial is not None else None,
            "terminal_id": str(internal) if internal is not None else None,
            "validador_id": None,
            "placa_bus": None,
            "unidad_negocio": f"Empresa_{employee}" if employee is not None else None,
            "empresa": "METROURBANO" if employee == 10 else None,
            "fecha_hora_gps": parse_mdy(timestamp),
            "fecha_hora_servidor": parse_mdy(timestamp),
            "timestamp_epoch": int(datetime.strptime(timestamp, "%m-%d-%Y %H:%M:%S").replace(tzinfo=ECUADOR).timestamp()) if timestamp else None,
            "latitud": lat,
            "longitud": lon,
            "gps_fix": gps_fix,
            "velocidad_kmh": speed if speed is not None else 0,
            "rumbo_grados": direction,
            "odometro_total_m": odometer,
            "precision_gps_m": None,
            "version_sw_consola": str(firmware) if firmware is not None else None,
            "version_comtrackme": None,
            "version_libhw": None,
            "estado_consola": "Servicio Activo" if trip_starts and not trip_ends else ("Turno Activo" if turn_starts and not turn_ends else "Desconocido"),
            "state_code": int_or_none(latest.get("EstadoGps")),
            "estado_conexion": "CONEXION_OK",
            "estado_validador": "VALIDATOR_OFF",
            "regla_transmision": {
                "frecuencia_s": 10,
                "cola_offline": True,
                "ultimo_registro_id": int_or_none(latest.get("Secuencia"))
            }
        },
        "conductor_viaje_emergencia": {
            "conductor_id": legajo,
            "legajo": str(legajo) if legajo is not None else None,
            "cedula": None,
            "metodo_identificacion": "LEGACY_LEGAJO" if legajo is not None else "NO_IDENTIFICADO",
            "sesion_activa": bool(turn_starts and not turn_ends),
            "linea_id": None,
            "ruta_codigo": None,
            "diagrama_servicio_id": None,
            "diagrama_tipo": None,
            "recorrido": trip_distance,
            "sentido": direction,
            "servicio_num": None,
            "turno_id": turn,
            "servicio_id": None,
            "inicio_viaje": parse_mdy(turn_starts[-1].get("FechaHoraEquipo")) if turn_starts else (parse_mdy(trip_starts[-1].get("FechaHoraEquipo")) if trip_starts else None),
            "fin_viaje": parse_mdy(trip_ends[-1].get("FechaHoraEquipo")) if trip_ends else (parse_mdy(turn_ends[-1].get("FechaHoraEquipo")) if turn_ends else None),
            "panico_activo": panic,
            "fuera_de_servicio": bool(latest_header.get("id") in (16, 3)),
            "novedades_audio": multimedia
        },
        "contador_pasajeros_y_puertas": {
            "camaras_cantidad": 4,
            "detalle_por_camara": {
                "camara_1": {"in": 0, "out": 0},
                "camara_2": {"in": 0, "out": 0},
                "camara_3": {"in": 0, "out": 0},
                "camara_4": {"in": 0, "out": 0}
            },
            "estado_sensores_camara": {
                "camara_1": "DESCONOCIDO",
                "camara_2": "DESCONOCIDO",
                "camara_3": "DESCONOCIDO",
                "camara_4": "DESCONOCIDO"
            },
            "ultimo_envio_on": current_up or 0,
            "ultimo_envio_off": current_down or 0,
            "passenger_count_a_bordo": current_count or 0,
            "last_pax_count_reset": None,
            "eventos_reinicio": [],
            "bus_type_id": None,
            "bus_type_desc": None,
            "puertas_configuradas": {},
            "telemetria_apertura_cierre_disponible": False,
            "estado_puertas": None,
            "capacidad_configurada_log": None,
            "capacidad_referencia_config": None,
            "eventos_movimiento_puertas": [],
            "historial_eventos_pasajeros": passenger_events
        },
        "camaras_vigilancia_adas_dms": {
            "modulo_disponible": False,
            "alertas_fatiga_distraccion": None,
            "evidencia_multimedia": multimedia,
            "estado_mdvr": None,
            "acceso_streaming": None
        },
        "inventario_equipos": {
            "consola": {
                "tipo": "Consola Embarcada",
                "fabricante": "CNET",
                "modelo": "CGI-600",
                "serie": str(serial) if serial is not None else None,
                "terminal": str(internal) if internal is not None else None
            },
            "validador": {
                "tipo": "Validador",
                "serie": None,
                "ip": None,
                "estado": "VALIDATOR_OFF"
            },
            "perifericos": None,
            "red_ips": {
                "eth0": None,
                "interfaz_celular": None,
                "servidor": "66.231.64.228:16212"
            },
            "mac_address": None,
            "fecha_instalacion": None
        },
        "registros_y_mensajeria": {
            "registro_id_secuencial": int_or_none(latest.get("Secuencia")),
            "paso_por_paradas": {
                "parada_actual": stop,
                "id_punto_referencia": stop,
                "ultimo_id_punto_referencia": stop_events[-1]["id_punto_referencia"] if stop_events else stop,
                "radio_enter_m": None,
                "radio_exit_m": None,
                "historial_paradas": stop_events
            },
            "mensajes_recibidos_y_respuestas": [],
            "panel_led_externo_disponible": False,
            "parametria_cargada": [],
            "transacciones_validador": {
                "contador_acumulado": int_or_none(latest.get("CantidadPasajes")) or 0,
                "ultima_validacion": None,
                "historial": []
            }
        },
        "eventos": event_history
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("log_file")
    parser.add_argument("-o", "--output", required=True)
    args = parser.parse_args()

    events, headers = parse_log(args.log_file)
    output = build_output(events, headers)
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(output, handle, indent=2, ensure_ascii=False)
    print(f"Eventos procesados: {len(events)}")
    print(f"JSON generado: {args.output}")


if __name__ == "__main__":
    main()
