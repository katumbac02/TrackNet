import unittest

from dispatcher import Dispatcher
from parse_gestor_trackme import build_positions_output


class PanelesFormatTests(unittest.TestCase):
    def test_parser_outputs_paneles_as_a_list(self):
        payload = build_positions_output([{"IdEvento": "1"}], "test-envio")

        self.assertIsInstance(payload["posiciones"][0]["paneles"], list)

    def test_api_payload_converts_legacy_panel_object_to_list(self):
        panel = {"numero": 1, "nombre": "frontal"}

        payload = Dispatcher._api_position_payload(
            "test-envio",
            {"paneles": panel},
        )

        self.assertEqual(payload["posiciones"][0]["paneles"], [panel])

    def test_api_payload_rejects_invalid_paneles(self):
        with self.assertRaisesRegex(ValueError, "paneles debe ser una lista"):
            Dispatcher._api_position_payload("test-envio", {"paneles": None})


if __name__ == "__main__":
    unittest.main()
