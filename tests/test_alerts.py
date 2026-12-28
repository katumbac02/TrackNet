import json
import unittest

from dispatcher import Dispatcher
from parse_gestor_trackme import build_positions_output


def position_event(**overrides):
    event = {
        "IdEvento": "1",
        "Secuencia": "29528",
        "NumeroSerieEquipo": "100000481",
        "FechaHoraEquipo": "12-28-2026 10:15:30",
        "Latitud": "-0.252487",
        "Longitud": "-78.521731",
        "Sentido": "90",
        "Velocidad": "0",
        "DistTotal": "10",
        "Hdop": "1",
        "EstadoGps": "1",
        "VersionFirmware": "3",
        "LegajoConductor": "1234",
        "TurnoTeoricoId": "12",
        "CantidadPasajeros": "null",
        "PasajerosSuben": "null",
        "PasajerosBajan": "null",
        "IsPanico": "0",
        "IsMaximaVelocidad": "0",
        "IsAdvertenciaVelocidad": "0",
        "pisPuertasAbierta": "0",
        "IsDesvioRecorrido": "0",
        "IsDesvioHorario": "0",
        "Desvio": "0",
    }
    event.update(overrides)
    return event


class AlertPayloadTests(unittest.TestCase):
    def test_maps_present_sp_alerts_to_api_alert_objects(self) -> None:
        event = position_event(
            Velocidad="61",
            IsMaximaVelocidad="1",
            IsAdvertenciaVelocidad="1",
            PasajerosSuben="3",
            PasajerosBajan="2",
            IsPanico="1",
            pisPuertasAbierta="1",
            IsDesvioRecorrido="1",
            IsDesvioHorario="0",
            Desvio="4",
        )
        position = build_positions_output([event], "sample")["posiciones"][0]
        payload = Dispatcher._api_position_payload("sample", position)
        api_position = payload["posiciones"][0]
        alertas = api_position["alertas"]

        self.assertEqual(
            [alerta["tipo"] for alerta in alertas],
            [
                "exceso_velocidad",
                "ingreso_pasajeros",
                "salida_pasajeros",
                "panico",
                "puerta_abierta",
                "desvio",
            ],
        )
        self.assertEqual(
            {
                key: alertas[0][key]
                for key in (
                    "registro_id",
                    "consola_serie",
                    "fecha_hora",
                    "latitud",
                    "longitud",
                    "velocidad_kmh",
                    "umbral_60_kmh",
                )
            },
            {
                "registro_id": 29528,
                "consola_serie": "100000481",
                "fecha_hora": "2026-12-28T10:15:30-05:00",
                "latitud": -0.252487,
                "longitud": -78.521731,
                "velocidad_kmh": 61,
                "umbral_60_kmh": None,
            },
        )
        self.assertEqual(alertas[1]["cantidad"], 3)
        self.assertIsNone(alertas[1]["puerta"])
        self.assertEqual(alertas[2]["cantidad"], 2)
        self.assertIsNone(alertas[2]["puerta"])
        self.assertIsNone(alertas[3]["boton_panico"])
        self.assertIsNone(alertas[4]["puerta"])
        self.assertEqual(alertas[5]["desvio"], 4)
        self.assertIsNone(alertas[0]["giro_izquierda"])
        self.assertIsNone(alertas[0]["giro_derecha"])
        self.assertNotIn("alertas", payload)

    def test_excess_speed_alert_is_emitted_once_per_threshold_crossing(self) -> None:
        events = [
            position_event(Secuencia="1", Velocidad="60"),
            position_event(Secuencia="2", Velocidad="61"),
            position_event(Secuencia="3", Velocidad="75"),
            position_event(Secuencia="4", Velocidad="60"),
            position_event(Secuencia="5", Velocidad="61"),
        ]

        positions = build_positions_output(events, "sample")["posiciones"]

        self.assertEqual(
            positions[0]["alertas"],
            [{"giro_izquierda": None, "giro_derecha": None}],
        )
        self.assertEqual(
            [alerta["tipo"] for alerta in positions[1]["alertas"]],
            ["exceso_velocidad"],
        )
        self.assertEqual(
            positions[2]["alertas"],
            [{"giro_izquierda": None, "giro_derecha": None}],
        )
        self.assertEqual(
            positions[3]["alertas"],
            [{"giro_izquierda": None, "giro_derecha": None}],
        )
        self.assertEqual(
            [alerta["tipo"] for alerta in positions[4]["alertas"]],
            ["exceso_velocidad"],
        )

    def test_live_position_processing_keeps_speed_alert_state(self) -> None:
        parser_state = {}
        remote_path = "/logs/20261228/GestorTrackMe_Sistema_A.log"

        first = Dispatcher._position_from_sftp_event(
            position_event(Velocidad="61"),
            parser_state,
            remote_path,
        )
        next_position = Dispatcher._position_from_sftp_event(
            position_event(Secuencia="29529", Velocidad="70"),
            parser_state,
            remote_path,
        )
        below_threshold = Dispatcher._position_from_sftp_event(
            position_event(Secuencia="29530", Velocidad="60"),
            parser_state,
            remote_path,
        )
        crossed_again = Dispatcher._position_from_sftp_event(
            position_event(Secuencia="29531", Velocidad="61"),
            parser_state,
            remote_path,
        )

        self.assertEqual(
            [alerta["tipo"] for alerta in first["posiciones"][0]["alertas"]],
            ["exceso_velocidad"],
        )
        self.assertEqual(
            next_position["posiciones"][0]["alertas"],
            [{"giro_izquierda": None, "giro_derecha": None}],
        )
        self.assertEqual(
            below_threshold["posiciones"][0]["alertas"],
            [{"giro_izquierda": None, "giro_derecha": None}],
        )
        self.assertEqual(
            [
                alerta["tipo"]
                for alerta in crossed_again["posiciones"][0]["alertas"]
            ],
            ["exceso_velocidad"],
        )

    def test_no_alert_data_shows_null_giro_fields(self) -> None:
        position = build_positions_output(
            [position_event()],
            "sample",
        )["posiciones"][0]

        payload = Dispatcher._api_position_payload("sample", position)

        self.assertEqual(
            payload["posiciones"][0]["alertas"],
            [{"giro_izquierda": None, "giro_derecha": None}],
        )
        self.assertNotIn("alertas", payload)

    def test_alert_keeps_missing_values_as_json_null(self) -> None:
        event = position_event(
            Secuencia="null",
            NumeroSerieEquipo="null",
            FechaHoraEquipo="null",
            Latitud="null",
            Longitud="null",
            Velocidad="61",
            IsMaximaVelocidad="null",
            IsAdvertenciaVelocidad="null",
        )
        position = build_positions_output([event], "sample")["posiciones"][0]
        payload = Dispatcher._api_position_payload("sample", position)

        serialized = json.loads(json.dumps(payload))
        alert = serialized["posiciones"][0]["alertas"][0]

        for field in (
            "registro_id",
            "consola_serie",
            "fecha_hora",
            "latitud",
            "longitud",
            "is_maxima_velocidad",
            "is_advertencia_velocidad",
            "umbral_60_kmh",
        ):
            self.assertIn(field, alert)
            self.assertIsNone(alert[field])
