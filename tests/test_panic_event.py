import threading
import unittest

from dispatcher import Dispatcher
from parse_gestor_trackme import build_positions_output, parse_store_values


class PanicEventTests(unittest.TestCase):
    def test_panic_event_marks_only_the_next_gps_position(self):
        payload = build_positions_output(
            [
                {"IdEvento": "0"},
                {"IdEvento": "1"},
                {"IdEvento": "1"},
            ],
            "test-envio",
        )

        self.assertEqual(
            [position["boton_panico"] for position in payload["posiciones"]],
            [True, False],
        )

    def test_sftp_panic_event_marks_and_consumes_next_gps_position(self):
        parser_state = Dispatcher._advance_sftp_state(
            "@pIdEvento=0\n",
            {},
        )
        gps_event = parse_store_values("@pIdEvento=1\n")

        payload = Dispatcher._position_from_sftp_event(
            gps_event,
            parser_state,
            "/logs/today.log",
        )

        self.assertTrue(payload["posiciones"][0]["boton_panico"])
        self.assertFalse(parser_state["panic_pending"])

        next_payload = Dispatcher._position_from_sftp_event(
            gps_event,
            parser_state,
            "/logs/today.log",
        )

        self.assertFalse(next_payload["posiciones"][0]["boton_panico"])

    def test_initial_cursor_consumes_panic_before_the_end_of_history(self):
        class FakeSource:
            def iter_complete_lines(self, sftp, remote_path, offset, end_offset=None):
                del remote_path, end_offset
                position = offset
                for line in sftp.splitlines(keepends=True):
                    end = position + len(line)
                    yield position, end, line.decode("utf-8")
                    position = end

        contents = b"@pIdEvento=0\n@pIdEvento=1\n"
        _, _, parser_state = Dispatcher._initial_sftp_cursor(
            object.__new__(Dispatcher),
            FakeSource(),
            contents,
            "/logs/today.log",
            len(contents),
            threading.Event(),
        )

        self.assertFalse(parser_state.get("panic_pending", False))


if __name__ == "__main__":
    unittest.main()
