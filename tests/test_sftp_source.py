import base64
import hashlib
import io
import tempfile
import threading
import unittest
from pathlib import Path

import paramiko

from dispatcher import Dispatcher
from parse_gestor_trackme import parse_store_values
from sftp_source import (
    ConfirmHostKeyPolicy,
    Sha256HostKeyPolicy,
    SftpLogSource,
)


class FakeSftpFile(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exception_type, exception, traceback):
        del exception_type, exception, traceback
        self.close()


class FakeSftp:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def open(self, path: str, mode: str) -> FakeSftpFile:
        del path, mode
        return FakeSftpFile(self.content)


class SftpSourceTests(unittest.TestCase):
    def test_confirmed_host_key_is_saved_for_future_connections(self):
        key = paramiko.Ed25519Key.generate()
        client = paramiko.SSHClient()
        with tempfile.TemporaryDirectory() as directory:
            known_hosts_path = Path(directory) / "sftp_known_hosts"
            known_hosts_path.touch()
            client.load_host_keys(str(known_hosts_path))

            def confirm(hostname: str, fingerprint: str) -> bool:
                return hostname == "sftp.example" and fingerprint.startswith("SHA256:")

            policy = ConfirmHostKeyPolicy(
                known_hosts_path,
                confirm,
            )

            policy.missing_host_key(client, "sftp.example", key)

            self.assertIn("sftp.example", known_hosts_path.read_text())

    def test_unconfirmed_host_key_is_not_saved(self):
        key = paramiko.Ed25519Key.generate()
        client = paramiko.SSHClient()
        with tempfile.TemporaryDirectory() as directory:
            known_hosts_path = Path(directory) / "sftp_known_hosts"
            known_hosts_path.touch()
            client.load_host_keys(str(known_hosts_path))

            def reject(hostname: str, fingerprint: str) -> bool:
                return hostname != "sftp.example" or not fingerprint

            policy = ConfirmHostKeyPolicy(
                known_hosts_path,
                reject,
            )

            with self.assertRaises(paramiko.SSHException):
                policy.missing_host_key(client, "sftp.example", key)

            self.assertEqual(known_hosts_path.read_text(), "")

    def test_sha256_host_key_policy_accepts_only_configured_fingerprint(self):
        key = paramiko.Ed25519Key.generate()
        fingerprint = base64.b64encode(
            hashlib.sha256(key.asbytes()).digest()
        ).decode("ascii").rstrip("=")
        policy = Sha256HostKeyPolicy(f"SHA256:{fingerprint}")
        client = paramiko.SSHClient()

        policy.missing_host_key(client, "sftp.example", key)
        with self.assertRaises(paramiko.SSHException):
            Sha256HostKeyPolicy(
                "SHA256:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
            ).missing_host_key(client, "sftp.example", key)

    def test_reads_only_complete_lines_after_saved_byte_offset(self):
        first_line = b"old line\n"
        new_line = b"new event\n"
        sftp = FakeSftp(first_line + new_line + b"partial")

        lines = list(
            SftpLogSource.iter_complete_lines(
                sftp,
                "/logs/today.log",
                len(first_line),
            )
        )

        self.assertEqual(
            lines,
            [(len(first_line), len(first_line + new_line), "new event\n")],
        )

    def test_reads_only_lines_inside_initial_file_snapshot(self):
        complete_line = b"existing line\n"
        incomplete_snapshot_line = b"new line"
        sftp = FakeSftp(complete_line + incomplete_snapshot_line + b"\n")

        lines = list(
            SftpLogSource.iter_complete_lines(
                sftp,
                "/logs/today.log",
                0,
                end_offset=len(complete_line + incomplete_snapshot_line),
            )
        )

        self.assertEqual(lines, [(0, len(complete_line), "existing line\n")])

    def test_initial_cursor_skips_existing_positions_and_preserves_parser_state(self):
        contents = (
            b"@pIdEvento=54,@pCantidadPasajeros=12,"
            b"@pPasajerosSuben=2,@pPasajerosBajan=1\n"
            b"@pIdEvento=1,@pFechaHoraEquipo='12-21-2026 09:00:00'\n"
            b"partial"
        )
        dispatcher = object.__new__(Dispatcher)
        source = object.__new__(SftpLogSource)

        offset, line_number, parser_state = dispatcher._initial_sftp_cursor(
            source,
            FakeSftp(contents),
            "/logs/today.log",
            len(contents),
            threading.Event(),
        )

        self.assertEqual(offset, len(contents) - len(b"partial"))
        self.assertEqual(line_number, 2)
        self.assertEqual(parser_state["pasajeros"], 12)
        self.assertEqual(parser_state["suben"], 2)
        self.assertTrue(parser_state["passenger_event"])

    def test_cursor_before_requested_line_preserves_state_and_includes_target_line(self):
        first_line = (
            b"@pIdEvento=54,@pCantidadPasajeros=12,"
            b"@pPasajerosSuben=2,@pPasajerosBajan=1\n"
        )
        second_line = b"@pIdEvento=1,@pFileName='voice.wav'\n"
        contents = first_line + second_line
        dispatcher = object.__new__(Dispatcher)
        source = object.__new__(SftpLogSource)

        cursor = dispatcher._cursor_before_sftp_line(
            source,
            FakeSftp(contents),
            "/logs/today.log",
            2,
            len(contents),
            threading.Event(),
        )

        self.assertIsNotNone(cursor)
        self.assertEqual(cursor[0], len(first_line))
        self.assertEqual(cursor[1], 1)
        self.assertEqual(cursor[2]["pasajeros"], 12)
        self.assertEqual(cursor[2]["suben"], 2)

    def test_starting_at_gps_line_keeps_preceding_multimedia_filename(self):
        multimedia_line = b"@pIdEvento=57,@pFileName='voice.wav'\n"
        gps_line = b"@pIdEvento=1,@pFileName=null\n"
        contents = multimedia_line + gps_line
        dispatcher = object.__new__(Dispatcher)
        source = object.__new__(SftpLogSource)

        cursor = dispatcher._cursor_before_sftp_line(
            source,
            FakeSftp(contents),
            "/logs/today.log",
            2,
            len(contents),
            threading.Event(),
        )
        self.assertIsNotNone(cursor)
        event = parse_store_values(gps_line.decode("utf-8"))
        payload = dispatcher._position_from_sftp_event(
            event,
            cursor[2],
            "/logs/today.log",
        )

        self.assertEqual(
            payload["posiciones"][0]["paneles"][0]["texto"],
            "voice.wav",
        )

    def test_cursor_before_missing_line_fails_without_falling_back_to_start(self):
        dispatcher = object.__new__(Dispatcher)
        source = object.__new__(SftpLogSource)

        with self.assertRaisesRegex(ValueError, "línea completa número 2"):
            dispatcher._cursor_before_sftp_line(
                source,
                FakeSftp(b"one line\n"),
                "/logs/today.log",
                2,
                len(b"one line\n"),
                threading.Event(),
            )

    def test_position_carries_state_from_previous_passenger_event(self):
        state = Dispatcher._advance_sftp_state(
            "@pIdEvento=54,@pCantidadPasajeros=12,"
            "@pPasajerosSuben=2,@pPasajerosBajan=1\n",
            {},
        )
        position_event = parse_store_values(
            "@pIdEvento=1,@pFechaHoraEquipo='12-21-2026 09:00:00',"
            "@pLatitud=123,@pLongitud=456\n"
        )

        payload = Dispatcher._position_from_sftp_event(
            position_event,
            state,
            "/var/log/gestor-trackme/2026-12-21/today.log",
        )

        self.assertIsNotNone(payload)
        position = payload["posiciones"][0]
        self.assertEqual(position["pasajeros_a_bordo"], 12)
        self.assertEqual(position["puertas"][0]["subidas"], 2)
        self.assertEqual(position["puertas"][1]["bajadas"], 1)

    def test_sftp_position_uses_and_consumes_multimedia_file_name(self):
        state = Dispatcher._advance_sftp_state(
            "@pIdEvento=57,@pFileName='voice.wav'\n",
            {},
        )
        position_event = parse_store_values("@pIdEvento=1,@pFileName=null\n")

        payload = Dispatcher._position_from_sftp_event(
            position_event,
            state,
            "/logs/today.log",
        )

        self.assertEqual(
            payload["posiciones"][0]["paneles"][0]["texto"],
            "voice.wav",
        )
        self.assertNotIn("file_name", state)


if __name__ == "__main__":
    unittest.main()
