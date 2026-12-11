import argparse
import json
import re
import os
from datetime import datetime
from pathlib import Path


def cargar_config(ruta_config: str) -> dict:
    with open(ruta_config, "r", encoding="utf-8") as f:
        return json.load(f)


def parsear_log_cnet(ruta_log: str, config: dict) -> dict:
    if not os.path.exists(ruta_log):
        raise FileNotFoundError(f"No se encontró el archivo de log: {ruta_log}")

    with open(ruta_log, "r", encoding="utf-8", errors="replace") as f:
        lineas = f.readlines()

    estado = {
        "unidad": None,
        "equipo_id": None,
        "fecha_hora": None,
        "timestamp": None,
        "estado_servicio": "Desconocido",
        "servidor": config["red_y_equipo"]["servidor_destino"],
        "estado_conexion": "DESCONECTADO",
        "validador": "VALIDATOR_OFF",
        "ruta_codigo": None,
        "parada_actual": None,
        "id_punto_referencia": None,
        "ultimo_id_punto_referencia": None,
        "latitud": None,
        "longitud": None,
        "velocidad_kmh": 0,
        "velocidad_umbral_kmh": config["red_y_equipo"]["velocidad_umbral_kmh"],
        "camaras_cantidad": config["red_y_equipo"]["cantidad_camaras"],
        "camara_in": 0,
        "camara_out": 0,
        "total_camara": 0,
        "contador_validador": 0,
        "ultima_validacion": None,
        "transacciones_recientes": []
    }

    fecha_base = datetime.now().strftime("%Y-%m-%d")

    re_fecha_log = re.compile(r"^(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2}:\d{2})")
    re_hora_corta = re.compile(r"(\d{2}:\d{2}:\d{2})")
    re_service = re.compile(r"service\s*=\s*([^\r\n]+)")
    re_periodic = re.compile(r"periodic\s*=\s*([^\r\n]+)")
    re_id_punto = re.compile(r"idPuntoReferencia\s*[:=]\s*(\d+)")
    re_last_id_punto = re.compile(r"lastIdPuntoReferencia\s*[:=]\s*(\d+)")
    re_timestamp = re.compile(r"TIMESTAMP\s*[:=]\s*(\d+)")
    re_camera = re.compile(r"Camera\[(\d+),(\d+),(\d+),(\d+)\]")
    re_passengers = re.compile(r"ON\s+(\d+)\s+OFF\s+(\d+)")
    re_tx = re.compile(
        r"Perfil\s*[:=]\s*(\d+).*?(?:Contador|Count)\s*[:=]\s*(\d+)(?:.*?(Saldo Insuficiente|OK|Rechazado))?",
        re.IGNORECASE
    )

    for linea in lineas:
        m_fecha = re_fecha_log.search(linea)
        hora_linea = None
        if m_fecha:
            fecha_base = m_fecha.group(1)
            hora_linea = m_fecha.group(2)
            estado["fecha_hora"] = f"{fecha_base}T{hora_linea}"
        else:
            m_hora = re_hora_corta.search(linea)
            if m_hora:
                hora_linea = m_hora.group(1)
                estado["fecha_hora"] = f"{fecha_base}T{hora_linea}"

        if "CONEXION_OK" in linea:
            estado["estado_conexion"] = "CONEXION_OK"
        elif "CONEXION_ERROR" in linea or "DISCONNECTED" in linea:
            estado["estado_conexion"] = "CONEXION_ERROR"

        if "VALIDATOR_ON" in linea:
            estado["validador"] = "VALIDATOR_ON"
        elif "VALIDATOR_OFF" in linea:
            estado["validador"] = "VALIDATOR_OFF"

        if "Servicio Activo" in linea:
            estado["estado_servicio"] = "Servicio Activo"

        m_srv = re_service.search(linea)
        if m_srv:
            partes = [p.strip() for p in m_srv.group(1).split(",")]
            for p in partes:
                if re.match(r"^\d{4}-\d{5}$", p):
                    estado["unidad"] = p
                elif re.match(r"^\d+_\d+$", p):
                    estado["equipo_id"] = p
                elif p.startswith("T") and "-" in p:
                    estado["ruta_codigo"] = p
                elif p.startswith("R") and "-" in p:
                    estado["parada_actual"] = p

        m_per = re_periodic.search(linea)
        if m_per:
            partes = [p.strip() for p in m_per.group(1).split(",")]
            coords = []
            for p in partes:
                try:
                    val = float(p)
                    if -90.0 <= val <= 90.0 and "." in p and val < 0:
                        coords.append(val)
                    elif 0 <= val <= 160 and "." not in p and len(coords) >= 2:
                        estado["velocidad_kmh"] = int(val)
                except ValueError:
                    continue
            if len(coords) >= 2:
                estado["latitud"] = coords[0]
                estado["longitud"] = coords[1]

        m_id_p = re_id_punto.search(linea)
        if m_id_p:
            estado["id_punto_referencia"] = int(m_id_p.group(1))

        m_last_p = re_last_id_punto.search(linea)
        if m_last_p:
            estado["ultimo_id_punto_referencia"] = int(m_last_p.group(1))

        m_ts = re_timestamp.search(linea)
        if m_ts:
            estado["timestamp"] = int(m_ts.group(1))

        m_cam = re_camera.search(linea)
        if m_cam:
            valores = [int(x) for x in m_cam.groups()]
            estado["total_camara"] = sum(valores)

        m_pas = re_passengers.search(linea)
        if m_pas:
            estado["camara_in"] = int(m_pas.group(1))
            estado["camara_out"] = int(m_pas.group(2))
            estado["total_camara"] = estado["camara_in"] - estado["camara_out"]

        if "SocketServer" in linea or "Perfil" in linea:
            m_tx = re_tx.search(linea)
            if m_tx:
                perfil = int(m_tx.group(1))
                contador = int(m_tx.group(2))
                estado_tx = m_tx.group(3) if m_tx.group(3) else (
                    "Saldo Insuficiente" if "Saldo Insuficiente" in linea else "OK"
                )
                estado["contador_validador"] = contador
                if estado["fecha_hora"]:
                    estado["ultima_validacion"] = estado["fecha_hora"]

                descripcion_perfil = config.get("perfiles_validador", {}).get(
                    str(perfil), f"Perfil {perfil}"
                )
                estado["transacciones_recientes"].append({
                    "hora": hora_linea or "",
                    "perfil": perfil,
                    "descripcion_perfil": descripcion_perfil,
                    "contador": contador,
                    "estado": estado_tx
                })

    if estado["timestamp"] is None:
        estado["timestamp"] = int(datetime.now().timestamp())

    m = config["mapeo_campos_consola"]
    salida_json = {
        m["unidad"]: estado["unidad"],
        m["equipo_id"]: estado["equipo_id"],
        m["fecha_hora"]: estado["fecha_hora"],
        m["timestamp"]: estado["timestamp"],
        m["estado_servicio"]: estado["estado_servicio"],
        "conexion": {
            m["conexion"]["servidor"]: estado["servidor"],
            m["conexion"]["estado"]: estado["estado_conexion"],
            m["conexion"]["validador"]: estado["validador"]
        },
        "ruta": {
            m["ruta"]["codigo"]: estado["ruta_codigo"],
            m["ruta"]["parada_actual"]: estado["parada_actual"],
            m["ruta"]["id_punto_referencia"]: estado["id_punto_referencia"],
            m["ruta"]["ultimo_id_punto_referencia"]: estado["ultimo_id_punto_referencia"]
        },
        "gps": {
            m["gps"]["latitud"]: estado["latitud"],
            m["gps"]["longitud"]: estado["longitud"],
            m["gps"]["velocidad_kmh"]: estado["velocidad_kmh"],
            m["gps"]["velocidad_umbral_kmh"]: estado["velocidad_umbral_kmh"]
        },
        "pasajeros": {
            m["pasajeros"]["camaras_cantidad"]: estado["camaras_cantidad"],
            m["pasajeros"]["camara_in"]: estado["camara_in"],
            m["pasajeros"]["camara_out"]: estado["camara_out"],
            m["pasajeros"]["total_camara"]: estado["total_camara"],
            m["pasajeros"]["contador_validador"]: estado["contador_validador"],
            m["pasajeros"]["ultima_validacion"]: estado["ultima_validacion"]
        },
        m["transacciones_recientes"]: estado["transacciones_recientes"]
    }

    return salida_json


def main():
    parser = argparse.ArgumentParser(
        description="Parsea logs del daemon cnet (ej. consola1.log) y genera el JSON de telemetría."
    )
    parser.add_argument(
        "log_file",
        nargs="?",
        default=None,
        help="Ruta del archivo .log de entrada (ej. consola1.log). Si se omite, usa el definido en el config."
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="Ruta del archivo .json de salida (opcional)."
    )
    parser.add_argument(
        "-c", "--config",
        default=str(Path(__file__).with_name("config.json")),
        help="Ruta del archivo de configuración JSON (por defecto: config.json)."
    )

    args = parser.parse_args()
    config = cargar_config(args.config)

    ruta_log = args.log_file or config["archivos"]["log_entrada_default"]
    
    # Si se pasa un log por parámetro y no se especifica -o, nombra el JSON según el log (ej. consola1.log -> consola1_telemetry.json)
    if args.output:
        ruta_salida = args.output
    elif args.log_file:
        stem = Path(ruta_log).stem
        ruta_salida = f"{stem}_telemetry.json"
    else:
        ruta_salida = config["archivos"]["json_salida_default"]

    codificacion = config["archivos"].get("codificacion", "utf-8")

    resultado = parsear_log_cnet(ruta_log, config)

    with open(ruta_salida, "w", encoding=codificacion) as f:
        json.dump(resultado, f, indent=2, ensure_ascii=False)

    print(f"Log procesado: {ruta_log}")
    print(f"JSON generado: {ruta_salida}")


if __name__ == "__main__":
    main()
