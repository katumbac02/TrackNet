import logging
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from dispatcher import Dispatcher
from sqlserver import SqlServerTurnoLookup


def make_sqlserver_config():
    return SimpleNamespace(
        sqlserver_driver="ODBC Driver 18 for SQL Server",
        sqlserver_server="sql.example.test",
        sqlserver_port=1433,
        sqlserver_database="TrackMe",
        sqlserver_username="tracknet",
        sqlserver_password="test-password",
        sqlserver_encrypt=True,
        sqlserver_trust_server_certificate=False,
    )


class SqlServerTurnoLookupTests(unittest.TestCase):
    def test_lookup_uses_turno_id_and_caches_metadata(self):
        query_calls = []

        class FakeCursor:
            def execute(self, query, turno_id):
                query_calls.append((query, turno_id))

            def fetchone(self):
                return 8871, 23, "Ruta de prueba"

            def close(self):
                pass

        class FakeConnection:
            def cursor(self):
                return FakeCursor()

            def close(self):
                pass

        connections = []

        def connect(connection_string, timeout):
            connections.append((connection_string, timeout))
            return FakeConnection()

        lookup = SqlServerTurnoLookup(make_sqlserver_config(), connect)

        self.assertEqual(
            lookup.lookup(140670),
            (8871, 23, "Ruta de prueba"),
        )
        self.assertEqual(
            lookup.lookup(140670),
            (8871, 23, "Ruta de prueba"),
        )

        self.assertEqual(len(connections), 1)
        self.assertEqual(query_calls[0][1], 140670)
        self.assertIn("[TrackMe].[dbo].[TurnoTeorico]", query_calls[0][0])
        self.assertIn("[Linea] AS l", query_calls[0][0])
        self.assertIn("WHERE tt.id = ?", query_calls[0][0])
        self.assertIn("SERVER=tcp:sql.example.test,1433", connections[0][0])

    def test_conductor_lookup_queries_by_legajo_and_caches_name(self):
        query_calls = []

        class FakeCursor:
            def execute(self, query, legajo):
                query_calls.append((query, legajo))

            def fetchone(self):
                return "Pérez", "Ana"

            def close(self):
                pass

        class FakeConnection:
            def cursor(self):
                return FakeCursor()

            def close(self):
                pass

        connections = []

        def connect(connection_string, timeout):
            connections.append((connection_string, timeout))
            return FakeConnection()

        lookup = SqlServerTurnoLookup(make_sqlserver_config(), connect)

        self.assertEqual(lookup.lookup_conductor(5012), ("Pérez", "Ana"))
        self.assertEqual(lookup.lookup_conductor(5012), ("Pérez", "Ana"))
        self.assertEqual(len(connections), 1)
        self.assertIn("[TrackMe].[dbo].[Conductor]", query_calls[0][0])
        self.assertIn("WHERE [Legajo] = ?", query_calls[0][0])
        self.assertEqual(query_calls[0][1], 5012)

    def test_connection_string_normalizes_combined_host_and_port(self):
        config = make_sqlserver_config()
        config.sqlserver_server = "10.177.6.42:1433"
        lookup = SqlServerTurnoLookup(config, lambda *_args, **_kwargs: None)

        connection_string = lookup._connection_string()

        self.assertIn("SERVER=tcp:10.177.6.42,1433", connection_string)

    def test_enrichment_maps_diagrama_and_line_ids_to_api_fields(self):
        dispatcher = object.__new__(Dispatcher)
        dispatcher.sqlserver_turno_lookup = Mock()
        dispatcher.sqlserver_turno_lookup.lookup.return_value = (
            8871,
            23,
            "Ruta de prueba",
        )
        dispatcher.sqlserver_turno_lookup.lookup_conductor.return_value = (
            "Pérez",
            "Ana",
        )
        dispatcher.logger = logging.getLogger("sqlserver-enrichment-test")
        positions = [
            {
                "viaje": {"viaje_id": "140670", "ruta_id": ""},
                "conductor_cedula": "5012",
                "paneles": [],
            }
        ]

        dispatcher._enrich_positions(positions)

        dispatcher.sqlserver_turno_lookup.lookup.assert_called_once_with(140670)
        dispatcher.sqlserver_turno_lookup.lookup_conductor.assert_called_once_with(
            5012
        )
        self.assertEqual(
            positions[0]["viaje"],
            {
                "viaje_id": "8871",
                "ruta_id": "23",
                "ruta_nombre": "Ruta de prueba",
            },
        )
        self.assertEqual(positions[0]["conductor_nombre"], "Pérez Ana")
        self.assertEqual(positions[0]["conductor_cedula"], "0000000000")
        payload = Dispatcher._api_position_payload(
            "test-envio",
            positions[0],
        )
        self.assertEqual(
            payload["posiciones"][0]["conductor_nombre"],
            "Pérez Ana",
        )
        self.assertEqual(
            payload["posiciones"][0]["conductor_cedula"],
            "0000000000",
        )
        self.assertEqual(
            payload["posiciones"][0]["viaje"]["ruta_nombre"],
            "Ruta de prueba",
        )

    def test_enrichment_fails_when_turno_has_no_sql_record(self):
        dispatcher = object.__new__(Dispatcher)
        dispatcher.sqlserver_turno_lookup = Mock()
        dispatcher.sqlserver_turno_lookup.lookup.return_value = None
        dispatcher.logger = logging.getLogger("sqlserver-enrichment-test")

        with self.assertRaisesRegex(LookupError, "140670"):
            dispatcher._enrich_positions(
                [{"viaje": {"viaje_id": "140670", "ruta_id": ""}}]
            )

    def test_enrichment_sends_fixed_cedula_when_legajo_is_missing(self):
        dispatcher = object.__new__(Dispatcher)
        dispatcher.sqlserver_turno_lookup = Mock()
        dispatcher.sqlserver_turno_lookup.lookup.return_value = None
        dispatcher.logger = logging.getLogger("sqlserver-enrichment-test")
        position = {
            "viaje": {"viaje_id": "", "ruta_id": ""},
            "conductor_cedula": None,
        }

        dispatcher._enrich_positions([position])

        dispatcher.sqlserver_turno_lookup.lookup.assert_not_called()
        dispatcher.sqlserver_turno_lookup.lookup_conductor.assert_not_called()
        self.assertEqual(position["conductor_nombre"], "")
        self.assertEqual(position["conductor_cedula"], "0000000000")


if __name__ == "__main__":
    unittest.main()
