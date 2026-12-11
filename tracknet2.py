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

    num_camaras = config["red_y_equipo"]["cantidad_camaras"]

    # Estado interno acumulado a lo largo de la lectura del log
    s = {
        # Bloque 1: Posición e Identificación (REQ-01 a REQ-08, REQ-37)
        "consola_serie": None,
        "terminal_id": None,
        "validador_id": None,
        "unidad_negocio": None,
        "empresa": None,
        "fecha_hora_gps": None,
        "fecha_hora_servidor": None,
        "timestamp_epoch": None,
        "latitud": None,
        "longitud": None,
        "gps_fix": False,
        "velocidad_kmh": 0,
        "rumbo_grados": None,
        "odometro_total_m": None,
        "precision_gps_m": None,
        "version_sw_consola": None,
        "version_comtrackme": None,
        "version_libhw": None,
        "estado_consola": "Desconocido",
        "state_code": None,
        "estado_conexion": "DESCONECTADO",
        "estado_validador": "VALIDATOR_OFF",
        "log_time_s": config["red_y_equipo"]["frecuencia_reporte_s"],
        "encolado_offline": config["red_y_equipo"]["cola_offline_habilitada"],
        "registro_id": 0,

        # Bloque 2: Conductor, Viaje y Emergencia (REQ-09 a REQ-14)
        "conductor_id": None,
        "legajo": None,
        "metodo_identificacion": "NO_IDENTIFICADO",
        "sesion_activa": False,
        "linea_id": None,
        "ruta_codigo": None,
        "diagrama_servicio_id": None,
        "diagrama_tipo": None,
        "recorrido": None,
        "sentido": None,
        "servicio_num": None,
        "turno_id": None,
        "servicio_id": None,
        "inicio_viaje": None,
        "fin_viaje": None,
        "panico_activo": False,
        "fuera_de_servicio": False,
        "novedades_audio": [],

        # Bloque 3: Contador de Pasajeros y Puertas (REQ-15 a REQ-19)
        "camaras_cantidad": num_camaras,
        "detalle_por_camara": {
            f"camara_{i}": {"in": 0, "out": 0} for i in range(1, num_camaras + 1)
        },
        "estado_sensores_camara": {
            f"camara_{i}": "DESCONOCIDO" for i in range(1, num_camaras + 1)
        },
        "ultimo_envio_on": 0,
        "ultimo_envio_off": 0,
        "passenger_count_a_bordo": 0,
        "last_pax_count_reset": None,
        "eventos_reinicio": [],
        "bus_type_id": None,
        "bus_type_desc": None,
        "puertas_configuradas": {},
        "telemetria_apertura_cierre_disponible": False,
        "estado_puertas": None,
        "capacidad_configurada_log": None,
        "eventos_movimiento_puertas": [],

        # Bloque 5: Inventario / Red (REQ-24 a REQ-26)
        "ip_eth0": None,
        "ip_validador": None,
        "interfaz_celular": None,

        # Bloque 6 y 7: Registros, Paradas, Mensajería y Parametría (REQ-27 a REQ-36)
        "parada_actual": None,
        "id_punto_referencia": None,
        "ultimo_id_punto_referencia": None,
        "radio_parada_enter": None,
        "radio_parada_exit": None,
        "paso_por_paradas": [],
        "mensajes_recibidos": {},
        "parametria_cargada": [],
        "contador_validador": 0,
        "ultima_validacion": None,
        "transacciones_validador": []
    }

    fecha_base = datetime.now().strftime("%Y-%m-%d")

    # Expresiones regulares para todas las evidencias de Console 1 y Console 2
    re_fecha_iso = re.compile(r"(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2}:\d{2})")
    re_fecha_mdy = re.compile(r"(\d{2}-\d{2}-\d{4})-(\d{2}:\d{2}:\d{2})")
    re_hora_corta = re.compile(r"(\d{2}:\d{2}:\d{2})")

    # REQ-01, REQ-02, REQ-07, REQ-08, REQ-37
    re_serial = re.compile(r"SERIALNUMBER_ID\s*[:=]\s*(\d+)")
    re_terminal = re.compile(r"Terminal[_\s:=]+(\d+)")
    re_validador_id = re.compile(r"(?:idValidador\s*[:=]\s*)?(\d{4}-\d{5})")
    re_empresa = re.compile(r"Empresa_(\d+)(?:\s*\(([^)]+)\))?")
    re_sw_ver = re.compile(r"(?:CGI-600\s+|SW\s*[:=]\s*)(v?\d+\.\d+\.\d+)")
    re_ctm_ver = re.compile(r"ComTrackMe\s*[:=]\s*(\d+\.\d+\.\d+)")
    re_libhw_ver = re.compile(r"LibHw\s*[:=]\s*([\w.-]+)")
    re_state = re.compile(r"State\s*[:=]\s*(\d+)")
    re_speed = re.compile(r"Current speed\s*[:=]\s*(\d+)")
    re_log_time = re.compile(r"LogTime\s*[:=]\s*(\d+)")
    re_reg_id = re.compile(r"registro_id\s*[:=]\s*(\d+)")

    # REQ-03, REQ-04, REQ-05, REQ-06
    re_timestamp = re.compile(r"TIMESTAMP\s*[:=]\s*(\d+)")
    re_service = re.compile(r"service\s*=\s*([^\r\n]+)")
    re_periodic = re.compile(r"periodic\s*=\s*([^\r\n]+)")

    # REQ-09 a REQ-14
    re_conductor = re.compile(r"ConductorID\s*[:=]\s*(\d+)(?:\s*-\s*Legajo\s*[:=]\s*(\d+))?")
    re_driver_cfg = re.compile(r"Name\s*:\s*DRIVER_ID,\s*Value\s*:\s*(\d+)")
    re_touchpad = re.compile(r"TouchpadInput buffer:.*?'text'\s*:\s*'([^']+)'")
    re_linea_id = re.compile(r"LINEA_ID\s*[:=]\s*(\d+)(?:\s*\(([^)]+)\))?")
    re_diag_id = re.compile(r"DIAGRAMASERVICIO_ID\s*[:=]\s*(\d+)(?:\s*\(([^)]+)\))?")
    re_recorrido = re.compile(r"RECORRIDO\s*[:=]\s*(\d+)")
    re_servicio_num = re.compile(r"SERVICIO\s*[:=]\s*(\d+)")
    re_turno_id = re.compile(r"TURNO_ID\s*[:=]\s*(\d+)")
    re_servicio_id = re.compile(r"SERVICIO_ID\s*[:=]\s*(\d+)")
    re_emergency = re.compile(r"Emergency\s*[:=]\s*(true|false)", re.IGNORECASE)
    re_out_of_srv = re.compile(r"OutOfService\s*[:=]\s*(true|false)", re.IGNORECASE)
    re_audio_file = re.compile(r'''(/data/audios/[^\s'"\r\n]+\.wav)''')

    # REQ-15 a REQ-19
    re_pax_count = re.compile(r"PASSENGER_COUNT\s*[:=]\s*(-?\d+)")
    re_last_reset = re.compile(r"LAST_PAX_COUNT_RESET\s*[:=]\s*([^\s,\r\n]+)")
    re_passengers_send = re.compile(r"\[Passengers\]\s*Sending\s*:\s*ON\s+(\d+)\s+OFF\s+(\d+)")
    re_camera_arr = re.compile(r"Camera\[(\d+),(\d+),(\d+),(\d+)\]")
    re_cam_in_out = re.compile(r"(IN|OUT)\s*Cam(?:ara)?\s*(\d+)\s*[:=]\s*(\d+)", re.IGNORECASE)
    re_bus_type = re.compile(r"ID\s*:\s*(\d+)\s*-\s*DESC\s*:\s*([A-Za-z0-9_-]+)\s*\(CURRENT\)", re.IGNORECASE)
    re_door_type = re.compile(r"DOOR\s*(\d+)\s*TYPE\s*[:=]\s*([^\s,\r\n]+)", re.IGNORECASE)
    re_cam_status = re.compile(r"CONTADOR\s*(\d+)\s*(REINICIADO CORRECTAMENTE|NO SE PUDO REINICIAR[^\r\n]*)", re.IGNORECASE)

    # REQ-25, REQ-29, REQ-31, REQ-33, REQ-36
    re_ip_eth0 = re.compile(r"eth0\s*[:=]\s*(\d+\.\d+\.\d+\.\d+)")
    re_ip_val = re.compile(r"validador\s*[:=]\s*(\d+\.\d+\.\d+\.\d+)", re.IGNORECASE)
    re_id_punto = re.compile(r"idPuntoReferencia\s*[:=]\s*(\d+)")
    re_last_id_punto = re.compile(r"lastIdPuntoReferencia\s*[:=]\s*(\d+)")
    re_bus_stop_radio = re.compile(r"SetBusStopRadio\s*ENTER\s*[:=]\s*(\d+)\s*EXIT\s*[:=]\s*(\d+)")
    re_msg_new = re.compile(r"\[MSG\]\s*Nuevo Mensaje:\s*ID\s*\[(\d+)\](?:\s*\|\s*type:\s*\[([^\]]+)\])?")
    re_msg_resp = re.compile(r"Response:\s*ID\s*\[(\d+)\]")
    re_parametria = re.compile(r"([A-Za-z0-9_.-]+\.tar)(?:\s*\+\s*\.md5)?")
    re_tx = re.compile(
        r"Perfil\s*[:=]\s*(\d+).*?(?:Contador|Count)\s*[:=]\s*(\d+)(?:.*?(Saldo Insuficiente|OK|Rechazado))?",
        re.IGNORECASE
    )

    ultima_parada_registrada = None

    for linea in lineas:
        # Timestamp y fecha/hora
        hora_linea = None
        m_iso = re_fecha_iso.search(linea)
        m_mdy = re_fecha_mdy.search(linea)
        if m_iso:
            fecha_base = m_iso.group(1)
            hora_linea = m_iso.group(2)
            s["fecha_hora_gps"] = f"{fecha_base}T{hora_linea}"
            s["fecha_hora_servidor"] = s["fecha_hora_gps"]
        elif m_mdy:
            mm, dd, yyyy = m_mdy.group(1).split("-")
            fecha_base = f"{yyyy}-{mm}-{dd}"
            hora_linea = m_mdy.group(2)
            s["fecha_hora_gps"] = f"{fecha_base}T{hora_linea}"
            s["fecha_hora_servidor"] = s["fecha_hora_gps"]
        else:
            m_h = re_hora_corta.search(linea)
            if m_h:
                hora_linea = m_h.group(1)
                s["fecha_hora_gps"] = f"{fecha_base}T{hora_linea}"
                s["fecha_hora_servidor"] = s["fecha_hora_gps"]

        m_ts = re_timestamp.search(linea)
        if m_ts:
            s["timestamp_epoch"] = int(m_ts.group(1))

        # Identificadores (REQ-01, REQ-02)
        m_ser = re_serial.search(linea)
        if m_ser:
            s["consola_serie"] = m_ser.group(1)

        m_term = re_terminal.search(linea)
        if m_term:
            s["terminal_id"] = m_term.group(1)

        m_val_id = re_validador_id.search(linea)
        if m_val_id:
            s["validador_id"] = m_val_id.group(1)

        m_emp = re_empresa.search(linea)
        if m_emp:
            s["unidad_negocio"] = f"Empresa_{m_emp.group(1)}"
            if m_emp.group(2):
                s["empresa"] = m_emp.group(2)

        # Versiones y estados (REQ-07, REQ-08, REQ-37)
        m_sw = re_sw_ver.search(linea)
        if m_sw:
            s["version_sw_consola"] = m_sw.group(1)

        m_ctm = re_ctm_ver.search(linea)
        if m_ctm:
            s["version_comtrackme"] = m_ctm.group(1)

        m_lhw = re_libhw_ver.search(linea)
        if m_lhw:
            s["version_libhw"] = m_lhw.group(1)

        m_st = re_state.search(linea)
        if m_st:
            s["state_code"] = int(m_st.group(1))

        if "Servicio Activo" in linea:
            s["estado_consola"] = "Servicio Activo"
        elif "Servicio Cerrado" in linea:
            s["estado_consola"] = "Servicio Cerrado"

        for conn_flag in ("CONEXION_OK", "CONEXION_OFF", "GESTOR_OFF", "CONEXION_ERROR"):
            if conn_flag in linea:
                s["estado_conexion"] = conn_flag

        if "VALIDATOR_ON" in linea:
            s["estado_validador"] = "VALIDATOR_ON"
        elif "VALIDATOR_OFF" in linea:
            s["estado_validador"] = "VALIDATOR_OFF"

        if "HAS_FIX" in linea:
            s["gps_fix"] = True

        m_spd = re_speed.search(linea)
        if m_spd:
            s["velocidad_kmh"] = int(m_spd.group(1))

        m_lt = re_log_time.search(linea)
        if m_lt:
            s["log_time_s"] = int(m_lt.group(1))

        if "stconf.Encolado: true" in linea:
            s["encolado_offline"] = True

        m_rid = re_reg_id.search(linea)
        if m_rid:
            s["registro_id"] = int(m_rid.group(1))
        else:
            s["registro_id"] += 1

        # Trama service = ...
        m_srv = re_service.search(linea)
        if m_srv:
            partes = [p.strip() for p in m_srv.group(1).split(",")]
            for p in partes:
                if re.match(r"^\d{4}-\d{5}$", p):
                    s["validador_id"] = p
                elif re.match(r"^\d+_\d+$", p):
                    t_id, s_id = p.split("_", 1)
                    s["terminal_id"] = t_id
                    s["consola_serie"] = s_id
                elif p.startswith("T") and "-" in p:
                    s["ruta_codigo"] = p
                elif p.startswith("R") and "-" in p:
                    s["parada_actual"] = p
                    if p != ultima_parada_registrada:
                        ultima_parada_registrada = p
                        s["paso_por_paradas"].append({
                            "orden": len(s["paso_por_paradas"]) + 1,
                            "parada": p,
                            "id_punto_referencia": s["id_punto_referencia"],
                            "fecha_hora": s["fecha_hora_gps"],
                            "latitud": s["latitud"],
                            "longitud": s["longitud"]
                        })

        # Trama periodic = ...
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
                        s["velocidad_kmh"] = int(val)
                except ValueError:
                    continue
            if len(coords) >= 2:
                s["latitud"] = coords[0]
                s["longitud"] = coords[1]

        # Bloque 2: Conductor, Viaje y Emergencia (REQ-09 a REQ-14)
        m_cond = re_conductor.search(linea)
        if m_cond:
            s["conductor_id"] = int(m_cond.group(1))
            if m_cond.group(2):
                s["legajo"] = m_cond.group(2)
            s["sesion_activa"] = True

        m_dcfg = re_driver_cfg.search(linea)
        if m_dcfg and m_dcfg.group(1) == "0":
            s["sesion_activa"] = False

        m_tp = re_touchpad.search(linea)
        if m_tp:
            s["metodo_identificacion"] = "TECLADO_TACTIL_LEGAJO"
            if len(m_tp.group(1)) >= 4 and m_tp.group(1).isdigit():
                s["legajo"] = m_tp.group(1)

        m_lid = re_linea_id.search(linea)
        if m_lid:
            s["linea_id"] = int(m_lid.group(1))
            if m_lid.group(2):
                s["ruta_codigo"] = m_lid.group(2)

        m_did = re_diag_id.search(linea)
        if m_did:
            s["diagrama_servicio_id"] = int(m_did.group(1))
            if m_did.group(2):
                s["diagrama_tipo"] = m_did.group(2)

        m_rec = re_recorrido.search(linea)
        if m_rec:
            s["recorrido"] = int(m_rec.group(1))

        m_snum = re_servicio_num.search(linea)
        if m_snum:
            s["servicio_num"] = int(m_snum.group(1))

        m_tid = re_turno_id.search(linea)
        if m_tid:
            s["turno_id"] = int(m_tid.group(1))

        m_sid = re_servicio_id.search(linea)
        if m_sid:
            s["servicio_id"] = int(m_sid.group(1))

        if "Abriendo servicio" in linea or "SERVICE_ACTIVE_VIEW" in linea:
            if s["inicio_viaje"] is None:
                s["inicio_viaje"] = s["fecha_hora_gps"]

        if "closeService()" in linea or "Cerrando servicio" in linea:
            s["fin_viaje"] = s["fecha_hora_gps"]

        m_em = re_emergency.search(linea)
        if m_em:
            s["panico_activo"] = m_em.group(1).lower() == "true"

        m_oos = re_out_of_srv.search(linea)
        if m_oos:
            s["fuera_de_servicio"] = m_oos.group(1).lower() == "true"

        if "BOTON AUDIO PRESIONADO" in linea or "/data/audios/" in linea:
            m_aud = re_audio_file.search(linea)
            s["novedades_audio"].append({
                "fecha_hora": s["fecha_hora_gps"],
                "archivo_wav": m_aud.group(1) if m_aud else None,
                "latitud": s["latitud"],
                "longitud": s["longitud"],
                "velocidad_kmh": s["velocidad_kmh"]
            })

        # Bloque 3: Pasajeros, Cámaras y Puertas (REQ-15 a REQ-19)
        for m_cio in re_cam_in_out.finditer(linea):
            tipo = m_cio.group(1).lower()
            cam_num = int(m_cio.group(2))
            valor = int(m_cio.group(3))
            clave_cam = f"camara_{cam_num}"
            if clave_cam not in s["detalle_por_camara"]:
                s["detalle_por_camara"][clave_cam] = {"in": 0, "out": 0}
            s["detalle_por_camara"][clave_cam][tipo] = valor

        m_cam_arr = re_camera_arr.search(linea)
        if m_cam_arr:
            vals = [int(x) for x in m_cam_arr.groups()]
            for idx, v in enumerate(vals, start=1):
                if v > 0:
                    s["detalle_por_camara"][f"camara_{idx}"]["in"] = v

        m_pas_send = re_passengers_send.search(linea)
        if m_pas_send:
            on_val = int(m_pas_send.group(1))
            off_val = int(m_pas_send.group(2))
            s["ultimo_envio_on"] = on_val
            s["ultimo_envio_off"] = off_val
            if on_val > 0 or off_val > 0:
                s["eventos_movimiento_puertas"].append({
                    "fecha_hora": s["fecha_hora_gps"],
                    "latitud": s["latitud"],
                    "longitud": s["longitud"],
                    "parada": s["parada_actual"],
                    "subidas_on": on_val,
                    "bajadas_off": off_val
                })

        m_pax = re_pax_count.search(linea)
        if m_pax:
            s["passenger_count_a_bordo"] = int(m_pax.group(1))

        m_lreset = re_last_reset.search(linea)
        if m_lreset:
            s["last_pax_count_reset"] = m_lreset.group(1)

        if "ResetCameraCounters" in linea or "reiniciando" in linea.lower():
            s["eventos_reinicio"].append({
                "fecha_hora": s["fecha_hora_gps"],
                "detalle": linea.strip()
            })

        m_cstat = re_cam_status.search(linea)
        if m_cstat:
            cam_idx = int(m_cstat.group(1))
            msg_st = m_cstat.group(2).upper()
            s["estado_sensores_camara"][f"camara_{cam_idx}"] = (
                "OPERATIVO" if "CORRECTAMENTE" in msg_st else "FALLA_DESCONECTADO"
            )

        m_bus = re_bus_type.search(linea)
        if m_bus:
            s["bus_type_id"] = int(m_bus.group(1))
            s["bus_type_desc"] = m_bus.group(2).upper()

        m_door = re_door_type.search(linea)
        if m_door:
            s["puertas_configuradas"][f"DOOR_{m_door.group(1)}"] = m_door.group(2)

        # Bloque 5, 6 y 7: IPs, Geocercas, Mensajería, Parametría y Validador
        m_eth = re_ip_eth0.search(linea)
        if m_eth:
            s["ip_eth0"] = m_eth.group(1)

        m_ipv = re_ip_val.search(linea)
        if m_ipv:
            s["ip_validador"] = m_ipv.group(1)

        if "rmnet_data0" in linea:
            s["interfaz_celular"] = "rmnet_data0"

        m_idp = re_id_punto.search(linea)
        if m_idp:
            s["id_punto_referencia"] = int(m_idp.group(1))

        m_lidp = re_last_id_punto.search(linea)
        if m_lidp:
            s["ultimo_id_punto_referencia"] = int(m_lidp.group(1))

        m_bsr = re_bus_stop_radio.search(linea)
        if m_bsr:
            s["radio_parada_enter"] = int(m_bsr.group(1))
            s["radio_parada_exit"] = int(m_bsr.group(2))

        m_msg_n = re_msg_new.search(linea)
        if m_msg_n:
            mid = m_msg_n.group(1)
            s["mensajes_recibidos"][mid] = {
                "mensaje_id": mid,
                "tipo": m_msg_n.group(2) or "Desconocido",
                "hora_recepcion": s["fecha_hora_gps"],
                "respondido": False,
                "hora_respuesta": None
            }

        m_msg_r = re_msg_resp.search(linea)
        if m_msg_r:
            mid = m_msg_r.group(1)
            if mid not in s["mensajes_recibidos"]:
                s["mensajes_recibidos"][mid] = {"mensaje_id": mid}
            s["mensajes_recibidos"][mid]["respondido"] = True
            s["mensajes_recibidos"][mid]["hora_respuesta"] = s["fecha_hora_gps"]

        m_par = re_parametria.search(linea)
        if m_par:
            archivo_tar = m_par.group(1)
            if archivo_tar not in s["parametria_cargada"]:
                s["parametria_cargada"].append(archivo_tar)

        if "SocketServer" in linea or "Perfil" in linea:
            m_tx = re_tx.search(linea)
            if m_tx:
                perfil = int(m_tx.group(1))
                contador = int(m_tx.group(2))
                estado_tx = m_tx.group(3) if m_tx.group(3) else (
                    "Saldo Insuficiente" if "Saldo Insuficiente" in linea else "OK"
                )
                s["contador_validador"] = contador
                s["ultima_validacion"] = s["fecha_hora_gps"]
                desc_perfil = config.get("perfiles_validador", {}).get(
                    str(perfil), f"Perfil {perfil}"
                )
                s["transacciones_validador"].append({
                    "hora": hora_linea or "",
                    "perfil": perfil,
                    "descripcion_perfil": desc_perfil,
                    "contador": contador,
                    "estado": estado_tx
                })

    if s["timestamp_epoch"] is None:
        s["timestamp_epoch"] = int(datetime.now().timestamp())

    # Cruzar catálogos de referencia del config (Placa, Cédula, Capacidad Bus)
    cat = config.get("catalogos_referencia", {})
    veh_info = cat.get("vehiculos_por_terminal", {}).get(str(s["terminal_id"]), {})
    placa_bus = veh_info.get("placa")
    empresa_final = s["empresa"] or veh_info.get("empresa")

    cond_info = cat.get("conductores_por_legajo", {}).get(str(s["legajo"]), {})
    cedula_cond = cond_info.get("cedula")

    caps_bus = cat.get("capacidad_maxima_por_tipo_bus", {})
    cap_ref = caps_bus.get(s["bus_type_desc"], caps_bus.get("DEFAULT")) if s["bus_type_desc"] else None

    consola_serie_fmt = f"CGI600-{s['consola_serie']}" if s["consola_serie"] else None

    # Construir JSON final estructurado por los 7 bloques de Tracktotal
    m = config["mapeo_campos_consola"]
    b1 = m["bloque_1_posicion_identificacion"]
    b2 = m["bloque_2_conductor_viaje_emergencia"]
    b3 = m["bloque_3_pasajeros_puertas"]
    b4 = m["bloque_4_vigilancia_adas_dms"]
    b5 = m["bloque_5_inventario_equipos"]
    b6 = m["bloque_6_y_7_registros_y_mensajeria"]

    salida_json = {
        "posicion_e_identificacion": {
            b1["consola_serie"]: s["consola_serie"],
            b1["consola_serie_formateada"]: consola_serie_fmt,
            b1["terminal_id"]: s["terminal_id"],
            b1["validador_id"]: s["validador_id"],
            b1["placa_bus"]: placa_bus,
            b1["unidad_negocio"]: s["unidad_negocio"],
            b1["empresa"]: empresa_final,
            b1["fecha_hora_gps"]: s["fecha_hora_gps"],
            b1["fecha_hora_servidor"]: s["fecha_hora_servidor"],
            b1["timestamp_epoch"]: s["timestamp_epoch"],
            b1["latitud"]: s["latitud"],
            b1["longitud"]: s["longitud"],
            b1["gps_fix"]: s["gps_fix"],
            b1["velocidad_kmh"]: s["velocidad_kmh"],
            b1["rumbo_grados"]: s["rumbo_grados"],
            b1["odometro_total_m"]: s["odometro_total_m"],
            b1["precision_gps_m"]: s["precision_gps_m"],
            b1["version_sw_consola"]: s["version_sw_consola"],
            b1["version_comtrackme"]: s["version_comtrackme"],
            b1["version_libhw"]: s["version_libhw"],
            b1["estado_consola"]: s["estado_consola"],
            b1["state_code"]: s["state_code"],
            b1["estado_conexion"]: s["estado_conexion"],
            b1["estado_validador"]: s["estado_validador"],
            b1["regla_transmision"]: {
                "frecuencia_s": s["log_time_s"],
                "cola_offline": s["encolado_offline"],
                "ultimo_registro_id": s["registro_id"]
            }
        },
        "conductor_viaje_emergencia": {
            b2["conductor_id"]: s["conductor_id"],
            b2["legajo"]: s["legajo"],
            b2["cedula"]: cedula_cond,
            b2["metodo_identificacion"]: s["metodo_identificacion"],
            b2["sesion_activa"]: s["sesion_activa"],
            b2["linea_id"]: s["linea_id"],
            b2["ruta_codigo"]: s["ruta_codigo"],
            b2["diagrama_servicio_id"]: s["diagrama_servicio_id"],
            b2["diagrama_tipo"]: s["diagrama_tipo"],
            b2["recorrido"]: s["recorrido"],
            b2["sentido"]: s["sentido"],
            b2["servicio_num"]: s["servicio_num"],
            b2["turno_id"]: s["turno_id"],
            b2["servicio_id"]: s["servicio_id"],
            b2["inicio_viaje"]: s["inicio_viaje"],
            b2["fin_viaje"]: s["fin_viaje"],
            b2["panico_activo"]: s["panico_activo"],
            b2["fuera_de_servicio"]: s["fuera_de_servicio"],
            b2["novedades_audio"]: s["novedades_audio"]
        },
        "contador_pasajeros_y_puertas": {
            b3["camaras_cantidad"]: s["camaras_cantidad"],
            b3["detalle_por_camara"]: s["detalle_por_camara"],
            b3["estado_sensores_camara"]: s["estado_sensores_camara"],
            b3["ultimo_envio_on"]: s["ultimo_envio_on"],
            b3["ultimo_envio_off"]: s["ultimo_envio_off"],
            b3["passenger_count_a_bordo"]: s["passenger_count_a_bordo"],
            b3["last_pax_count_reset"]: s["last_pax_count_reset"],
            b3["eventos_reinicio"]: s["eventos_reinicio"],
            b3["bus_type_id"]: s["bus_type_id"],
            b3["bus_type_desc"]: s["bus_type_desc"],
            b3["puertas_configuradas"]: s["puertas_configuradas"],
            b3["telemetria_apertura_cierre_disponible"]: s["telemetria_apertura_cierre_disponible"],
            b3["estado_puertas"]: s["estado_puertas"],
            b3["capacidad_configurada_log"]: s["capacidad_configurada_log"],
            b3["capacidad_referencia_config"]: cap_ref,
            b3["eventos_movimiento_puertas"]: s["eventos_movimiento_puertas"]
        },
        "camaras_vigilancia_adas_dms": {
            b4["modulo_disponible"]: False,
            b4["alertas_fatiga_distraccion"]: None,
            b4["evidencia_multimedia"]: None,
            b4["estado_mdvr"]: None,
            b4["acceso_streaming"]: None
        },
        "inventario_equipos": {
            b5["consola"]: {
                "tipo": "Consola Embarcada",
                "fabricante": "CNET",
                "modelo": "CGI-600",
                "serie": s["consola_serie"],
                "terminal": s["terminal_id"]
            },
            b5["validador"]: {
                "tipo": "Validador",
                "serie": s["validador_id"],
                "ip": s["ip_validador"],
                "estado": s["estado_validador"]
            },
            b5["perifericos"]: None,
            b5["red_ips"]: {
                "eth0": s["ip_eth0"],
                "interfaz_celular": s["interfaz_celular"],
                "servidor": config["red_y_equipo"]["servidor_destino"]
            },
            b5["mac_address"]: None,
            b5["fecha_instalacion"]: None
        },
        "registros_y_mensajeria": {
            b6["registro_id_secuencial"]: s["registro_id"],
            b6["paso_por_paradas"]: {
                "parada_actual": s["parada_actual"],
                "id_punto_referencia": s["id_punto_referencia"],
                "ultimo_id_punto_referencia": s["ultimo_id_punto_referencia"],
                "radio_enter_m": s["radio_parada_enter"],
                "radio_exit_m": s["radio_parada_exit"],
                "historial_paradas": s["paso_por_paradas"]
            },
            b6["mensajes_recibidos_y_respuestas"]: list(s["mensajes_recibidos"].values()),
            b6["panel_led_externo_disponible"]: False,
            b6["parametria_cargada"]: s["parametria_cargada"],
            b6["transacciones_validador"]: {
                "contador_acumulado": s["contador_validador"],
                "ultima_validacion": s["ultima_validacion"],
                "historial": s["transacciones_validador"]
            }
        }
    }

    return salida_json


def main():
    parser = argparse.ArgumentParser(
        description="Parsea logs del daemon cnet (consola1.log / consola2.log) cubriendo REQ-01 a REQ-37."
    )
    parser.add_argument(
        "log_file",
        nargs="?",
        default=None,
        help="Ruta del archivo .log de entrada (ej. consola1.log o consola2.log)."
    )
    parser.add_argument(
        "-o", "--output",
        default=None,
        help="Ruta del archivo .json de salida (opcional)."
    )
    parser.add_argument(
        "-c", "--config",
        default=str(Path(__file__).with_name("config2.json")),
        help="Ruta del archivo de configuración JSON."
    )

    args = parser.parse_args()
    config = cargar_config(args.config)

    ruta_log = args.log_file or config["archivos"]["log_entrada_default"]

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