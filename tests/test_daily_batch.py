import stat
import tempfile
import threading
import unittest
from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dispatcher import Dispatcher
from sftp_source import SftpLogSource


def position_line(sequence: int) -> str:
    return (
        "EXEC insertEvent @pIdEvento=1"
        f",@pSecuencia={sequence}"
        ",@pNumeroSerieEquipo=100000481"
        ",@pFechaHoraEquipo='12-28-2026 04:59:57'"
        ",@pLatitud=-2.1,@pLongitud=-79.9"
        ",@pSentido=0,@pVelocidad=0,@pDistTotal=10"
        ",@pHdop=1,@pEstadoGps=1,@pVersionFirmware=3"
        ",@pLegajoConductor=1234,@pTurnoTeoricoId=12\n"
    )


class CursorDatabase:
    def __init__(self) -> None:
        self.cursors = {}
        self.events = set()

    def get_sftp_cursor(self, remote_path):
        return self.cursors.get(remote_path)

    def save_sftp_cursor(self, remote_path, offset, line_number, parser_state):
        self.cursors[remote_path] = (offset, line_number, parser_state)

    def record_sftp_position(
        self,
        processing_id,
        remote_path,
        byte_offset,
        line_number,
        parser_state,
        output_path,
    ):
        del processing_id, output_path
        key = (remote_path, byte_offset)
        self.cursors[remote_path] = (
            byte_offset,
            line_number,
            parser_state,
        )
        if key in self.events:
            return False
        self.events.add(key)
        return True


class DailyMonitorTests(unittest.TestCase):
    def test_initial_cursor_starts_at_latest_line(self) -> None:
        contents = b"old position\nlatest position\n"
        sftp = Mock()
        sftp.open.return_value = BytesIO(contents)

        self.assertEqual(
            SftpLogSource.last_complete_line_start(
                sftp,
                "/logs/20261228/file.log",
                len(contents),
            ),
            len(b"old position\n"),
        )

        partial_contents = b"old position\nnew partial"
        sftp.open.return_value = BytesIO(partial_contents)
        self.assertEqual(
            SftpLogSource.last_complete_line_start(
                sftp,
                "/logs/20261228/file.log",
                len(partial_contents),
            ),
            len(b"old position\n"),
        )

    def test_lists_system_logs_between_selected_and_current_dates(self) -> None:
        entries = {
            "/logs": [
                SimpleNamespace(filename="20261227", st_mode=stat.S_IFDIR),
                SimpleNamespace(filename="20261228", st_mode=stat.S_IFDIR),
                SimpleNamespace(filename="20261229", st_mode=stat.S_IFDIR),
                SimpleNamespace(filename="other", st_mode=stat.S_IFDIR),
            ],
            "/logs/20261227": [
                SimpleNamespace(
                    filename="GestorTrackMe_Sistema_old.log",
                    st_mode=stat.S_IFREG,
                )
            ],
            "/logs/20261228": [
                SimpleNamespace(
                    filename="GestorTrackMe_Sistema_A.log",
                    st_mode=stat.S_IFREG,
                ),
                SimpleNamespace(
                    filename="GestorTrackMe_general.log",
                    st_mode=stat.S_IFREG,
                ),
                SimpleNamespace(filename="nested", st_mode=stat.S_IFDIR),
            ],
            "/logs/20261229": [
                SimpleNamespace(
                    filename="GestorTrackMe_Sistema_B.LOG",
                    st_mode=stat.S_IFREG,
                )
            ],
            "/logs/other": [
                SimpleNamespace(
                    filename="GestorTrackMe_Sistema_other.log",
                    st_mode=stat.S_IFREG,
                )
            ],
        }
        sftp = Mock()
        sftp.listdir_attr.side_effect = lambda path: entries[path]
        source = SftpLogSource(SimpleNamespace(sftp_root="/logs"))
        source.connected = Mock(return_value=nullcontext(sftp))

        self.assertEqual(
            source.list_daily_system_logs("20261228"),
            [
                "/logs/20261228/GestorTrackMe_Sistema_A.log",
                "/logs/20261229/GestorTrackMe_Sistema_B.LOG",
            ],
        )
        self.assertEqual(
            source.list_daily_system_logs("20261227", "20261228"),
            [
                "/logs/20261227/GestorTrackMe_Sistema_old.log",
                "/logs/20261228/GestorTrackMe_Sistema_A.log",
            ],
        )

    def test_discovers_tomorrow_and_continues_after_send_failure(self) -> None:
        today_path = "/logs/20261228/GestorTrackMe_Sistema_A.log"
        tomorrow_path = "/logs/20261229/GestorTrackMe_Sistema_A.log"
        file_lines = {
            today_path: [position_line(0), position_line(1)],
            tomorrow_path: [position_line(2)],
        }
        line_bytes = {
            path: [line.encode("utf-8") for line in lines]
            for path, lines in file_lines.items()
        }
        stop_event = threading.Event()
        config = SimpleNamespace(
            output_dir=Path("."),
            sftp_poll_interval_seconds=0,
        )
        dispatcher = object.__new__(Dispatcher)
        dispatcher.config = config
        dispatcher.database = CursorDatabase()
        dispatcher._enrich_positions = Mock()
        send_results = iter(("rejected", "confirmed"))

        def send_selected(_selected, _stop, _emit):
            del _selected, _stop, _emit
            result = next(send_results)
            if result == "confirmed":
                stop_event.set()
            return result

        dispatcher.send_selected_positions = Mock(side_effect=send_selected)
        source = Mock()
        source.connected.return_value = nullcontext(object())
        source.list_daily_system_logs.side_effect = [
            [today_path],
            [today_path, tomorrow_path],
        ]

        def latest_line_start(_sftp, path, size):
            del _sftp
            contents = b"".join(line_bytes[path])[:size]
            content_end = len(contents.rstrip(b"\r\n"))
            previous_newline = contents.rfind(b"\n", 0, content_end)
            return previous_newline + 1

        source.last_complete_line_start.side_effect = latest_line_start

        def file_size(_sftp, path):
            del _sftp
            return sum(len(line) for line in line_bytes[path])

        source.file_size.side_effect = file_size

        def complete_lines(_sftp, path, offset, end_offset=None):
            del _sftp
            current_offset = 0
            for line in line_bytes[path]:
                line_end = current_offset + len(line)
                if current_offset >= offset and (
                    end_offset is None or line_end <= end_offset
                ):
                    yield current_offset, line_end, line.decode("utf-8")
                current_offset = line_end

        source.iter_complete_lines.side_effect = complete_lines
        emitted = []
        with tempfile.TemporaryDirectory() as output_dir:
            dispatcher.config.output_dir = Path(output_dir)
            with patch("dispatcher.SftpLogSource", return_value=source):
                dispatcher.monitor_sftp_daily_logs(
                    "20261228",
                    stop_event,
                    emitted.append,
                )

        self.assertEqual(source.list_daily_system_logs.call_count, 2)
        self.assertEqual(dispatcher.send_selected_positions.call_count, 2)
        self.assertEqual(len(dispatcher.database.events), 2)
        self.assertTrue(
            any(
                event.get("type") == "sftp_status"
                and "queda para reintento" in event.get("message", "")
                for event in emitted
            )
        )
        self.assertEqual(
            [
                event["remote_path"]
                for event in emitted
                if event.get("type") == "sftp_position"
            ],
            [today_path, tomorrow_path],
        )


if __name__ == "__main__":
    unittest.main()
