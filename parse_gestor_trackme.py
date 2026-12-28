import argparse
import json
import re
from datetime import datetime, timedelta, timezone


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
    if not value or value.strip().lower() == "null":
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


def event_file_name(event):
    file_name = event.get("FileName")
    if isinstance(file_name, str) and file_name.lower() in ("", "null"):
        return None
    return file_name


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


def nullable_bool_value(value):
    if value is None or str(value).strip().lower() in ("", "null"):
        return None
    return bool_value(value)


def is_speed_alert_active(event):
    speed = int_or_none(event.get("Velocidad"))
    return (
        bool_value(event.get("IsMaximaVelocidad"))
        or bool_value(event.get("IsAdvertenciaVelocidad"))
        or (speed is not None and speed > 60)
    )


def build_position_alerts(
    event,
    position,
    previous_speed_alert_active=False,
    panic_pending=False,
    passenger_event_pending=False,
    passengers_suben=None,
    passengers_bajan=None,
):
    alerts = []
    current_speed_alert_active = is_speed_alert_active(event)
    serial = event.get("NumeroSerieEquipo")
    if serial is None or str(serial).strip().lower() in ("", "null"):
        serial = None
    elif serial is not None:
        serial = str(serial)

    def add_alert(alert_type, **details):
        alert = {
            "registro_id": position.get("registro_id"),
            "consola_serie": serial,
            "fecha_hora": position.get("fecha_hora_gps"),
            "tipo": alert_type,
            "latitud": position.get("latitud"),
            "longitud": position.get("longitud"),
            "velocidad_kmh": position.get("velocidad_kmh"),
            "giro_izquierda": None,
            "giro_derecha": None,
        }
        alert.update(details)
        alerts.append(alert)

    if current_speed_alert_active and not previous_speed_alert_active:
        add_alert(
            "exceso_velocidad",
            is_maxima_velocidad=nullable_bool_value(
                event.get("IsMaximaVelocidad")
            ),
            is_advertencia_velocidad=nullable_bool_value(
                event.get("IsAdvertenciaVelocidad")
            ),
            umbral_60_kmh=None,
        )

    if passenger_event_pending:
        passengers_in = passengers_suben
        passengers_out = passengers_bajan
    else:
        passengers_in = int_or_none(event.get("PasajerosSuben"))
        passengers_out = int_or_none(event.get("PasajerosBajan"))
    if passengers_in is not None and passengers_in > 0:
        add_alert(
            "ingreso_pasajeros",
            cantidad=passengers_in,
            puerta=None,
        )
    if passengers_out is not None and passengers_out > 0:
        add_alert(
            "salida_pasajeros",
            cantidad=passengers_out,
            puerta=None,
        )

    if panic_pending or bool_value(event.get("IsPanico")):
        add_alert("panico", boton_panico=None)

    door_open = bool_value(event.get("pisPuertasAbierta"))
    if door_open:
        add_alert("puerta_abierta", puerta=None)

    is_route_deviation = nullable_bool_value(event.get("IsDesvioRecorrido"))
    is_schedule_deviation = nullable_bool_value(event.get("IsDesvioHorario"))
    deviation = int_or_none(event.get("Desvio"))
    if is_route_deviation or is_schedule_deviation or (deviation or 0) != 0:
        add_alert(
            "desvio",
            is_desvio_recorrido=is_route_deviation,
            is_desvio_horario=is_schedule_deviation,
            desvio=deviation,
        )

    if not alerts:
        alerts.append(
            {
                "giro_izquierda": None,
                "giro_derecha": None,
            }
        )
    return alerts, current_speed_alert_active


def build_positions_output(
    events,
    envio_id,
    previous_speed_alert_active=False,
    initial_panic_pending=False,
    initial_passenger_counts=None,
):
    posiciones = []
    fallback_legajo = None
    fallback_turn = None
    pasajeros_a_bordo = 0
    pasajeros_suben = (
        int_or_none(str(initial_passenger_counts.get("suben")))
        if initial_passenger_counts is not None
        else 0
    )
    pasajeros_bajan = (
        int_or_none(str(initial_passenger_counts.get("bajan")))
        if initial_passenger_counts is not None
        else 0
    )
    passenger_event_pending = initial_passenger_counts is not None
    panico_pendiente = initial_panic_pending
    speed_alert_active = previous_speed_alert_active
    pending_file_name = None
    for event in reversed(events):
        candidate_legajo = int_or_none(event.get("LegajoConductor"))
        if candidate_legajo and candidate_legajo > 0:
            fallback_legajo = candidate_legajo
            break
    for event in reversed(events):
        candidate_turn = int_or_none(event.get("TurnoTeoricoId"))
        if candidate_turn and candidate_turn > 0:
            fallback_turn = candidate_turn
            break

    for event in events:
        event_id = int_or_none(event.get("IdEvento"))
        if event_id == 0:
            panico_pendiente = True
        if event_id == 54:
            event_count = int_or_none(event.get("CantidadPasajeros"))
            if event_count is not None:
                pasajeros_a_bordo = event_count
            pasajeros_suben = int_or_none(event.get("PasajerosSuben")) or 0
            pasajeros_bajan = int_or_none(event.get("PasajerosBajan")) or 0
            passenger_event_pending = True
        if event_id == 57:
            pending_file_name = event_file_name(event)
            continue
        if event_id != 1:
            continue

        serial = int_or_none(event.get("NumeroSerieEquipo"))
        fecha_hora = parse_mdy(event.get("FechaHoraEquipo"))
        legajo = int_or_none(event.get("LegajoConductor"))
        if not legajo or legajo <= 0:
            legajo = fallback_legajo
        turn = int_or_none(event.get("TurnoTeoricoId"))
        if not turn or turn <= 0:
            turn = fallback_turn

        fecha = None
        hora_inicio = None
        if fecha_hora:
            fecha = fecha_hora[:10].replace("-", "")
            hora_inicio = fecha_hora[11:19]

        pasajeros = int_or_none(event.get("CantidadPasajeros"))
        if pasajeros is not None:
            pasajeros_a_bordo = pasajeros
        firmware = int_or_none(event.get("VersionFirmware"))
        lat = float_or_none(event.get("Latitud"))
        lon = float_or_none(event.get("Longitud"))
        gps_state = int_or_none(event.get("EstadoGps"))
        file_name = event_file_name(event) or pending_file_name
        pending_file_name = None

        position = {
            "registro_id": int_or_none(event.get("Secuencia")),
            "consola_serie": f"CGI600-{serial}" if serial is not None else None,
            "placa": None,
            "fecha_hora_gps": fecha_hora,
            "latitud": lat,
            "longitud": lon,
            "rumbo_grados": int_or_none(event.get("Sentido")),
            "velocidad_kmh": int_or_none(event.get("Velocidad")),
            "odometro_total_m": int_or_none(event.get("DistTotal")),
            "precision_gps_m": int_or_none(event.get("Hdop")),
            "encendido": gps_state is not None and gps_state > 0,
            "version_programa": str(firmware) if firmware is not None else None,
            "conductor_cedula": str(legajo) if legajo and legajo > 0 else None,
            "conductor_nombre": event.get("NombreConductor") or "",
            "viaje": {
                "ruta_id": "",
                "ruta_nombre": "",
                "viaje_id": str(turn) if turn and turn > 0 else "",
                "fecha": fecha or "",
                "hora_inicio": hora_inicio or ""
            },
            "pasajeros_a_bordo": pasajeros_a_bordo,
            "boton_panico": (
                panico_pendiente or bool_value(event.get("IsPanico"))
            ),
            "puertas": [
                {
                    "numero": 1,
                    "nombre": "delantera",
                    "abierta": False,
                    "subidas": pasajeros_suben,
                    "bajadas": 0,
                },
                {
                    "numero": 2,
                    "nombre": "posterior",
                    "abierta": False,
                    "subidas": 0,
                    "bajadas": pasajeros_bajan,
                },
            ],
            "paneles": [
                {
                    "numero": 1,
                    "nombre": "frontal",
                    "encendido": True,
                    "texto": file_name,
                },
            ],
        }
        alerts, speed_alert_active = build_position_alerts(
            event,
            position,
            previous_speed_alert_active=speed_alert_active,
            panic_pending=panico_pendiente,
            passenger_event_pending=passenger_event_pending,
            passengers_suben=pasajeros_suben,
            passengers_bajan=pasajeros_bajan,
        )
        position["alertas"] = alerts
        posiciones.append(position)
        panico_pendiente = False
        passenger_event_pending = False

    return {
        "envio_id": envio_id,
        "posiciones": posiciones
    }



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("log_file")
    parser.add_argument("-o", "--output", required=True)
    parser.add_argument(
        "--envio-id",
        default=None,
        help="Identificador del envío para el esquema compacto."
    )
    parser.add_argument(
        "--esquema",
        choices=("completo", "posiciones"),
        default="completo",
        help="Tipo de JSON generado."
    )
    args = parser.parse_args()

    events, _ = parse_log(args.log_file)
    if args.esquema == "posiciones":
        output = build_positions_output(events, args.envio_id)
    else:
        pass
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(output, handle, indent=2, ensure_ascii=False)
    print(f"Eventos procesados: {len(events)}")
    print(f"JSON generado: {args.output}")


if __name__ == "__main__":
    main()
