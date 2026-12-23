import unittest

from parse_gestor_trackme import build_positions_output, parse_store_values


class PositionTextTests(unittest.TestCase):
    def test_texto_uses_event_file_name(self):
        event = parse_store_values(
            "@pIdEvento=1,@pFileName='100000481-12-22-2026-20:56:52.wav'"
        )

        payload = build_positions_output([event], "test-envio")

        self.assertEqual(
            payload["posiciones"][0]["paneles"][0]["texto"],
            "100000481-12-22-2026-20:56:52.wav",
        )

    def test_texto_is_null_when_event_has_no_file_name(self):
        event = parse_store_values("@pIdEvento=1,@pFileName=null")

        payload = build_positions_output([event], "test-envio")

        self.assertIsNone(payload["posiciones"][0]["paneles"][0]["texto"])


if __name__ == "__main__":
    unittest.main()
