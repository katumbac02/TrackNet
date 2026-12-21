import base64
import hashlib
import io
import tempfile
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

    def test_count_lines_excludes_unterminated_final_line(self):
        self.assertEqual(
            SftpLogSource.count_lines(
                FakeSftp(b"one\ntwo\nthree"),
                "/logs/today.log",
                len(b"one\ntwo\nthree"),
            ),
            2,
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


if __name__ == "__main__":
    unittest.main()
