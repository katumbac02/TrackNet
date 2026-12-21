import base64
import hashlib
import hmac
import stat
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Callable, Generator, Iterator

import paramiko

from config import AppConfig


HostKeyConfirmation = Callable[[str, str], bool]


class ConfirmHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(
        self,
        known_hosts_path: Path,
        confirm_host_key: HostKeyConfirmation | None,
    ) -> None:
        self.known_hosts_path = str(known_hosts_path)
        self.confirm_host_key = confirm_host_key

    def missing_host_key(
        self,
        client: paramiko.SSHClient,
        hostname: str,
        key: paramiko.PKey,
    ) -> None:
        if self.confirm_host_key is None:
            raise paramiko.SSHException(
                f"El host SFTP {hostname} no está registrado como confiable."
            )
        fingerprint = base64.b64encode(
            hashlib.sha256(key.asbytes()).digest()
        ).decode("ascii").rstrip("=")
        if not self.confirm_host_key(hostname, f"SHA256:{fingerprint}"):
            raise paramiko.SSHException(
                f"No se aceptó la clave SSH del host {hostname}."
            )
        client.get_host_keys().add(hostname, key.get_name(), key)
        client.save_host_keys(self.known_hosts_path)


class Sha256HostKeyPolicy(paramiko.MissingHostKeyPolicy):
    def __init__(self, fingerprint: str) -> None:
        value = fingerprint.strip().split()[-1]
        if value.lower().startswith("sha256:"):
            value = value.split(":", 1)[1]
        value = value.rstrip("=")
        try:
            digest = base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
        except ValueError as exc:
            raise ValueError(
                "SFTP_HOST_KEY_SHA256 debe ser una huella SHA-256 válida."
            ) from exc
        if len(digest) != hashlib.sha256().digest_size:
            raise ValueError(
                "SFTP_HOST_KEY_SHA256 debe ser una huella SHA-256 de 32 bytes."
            )
        self.expected_fingerprint = base64.b64encode(digest).decode("ascii").rstrip("=")

    def missing_host_key(
        self,
        client: paramiko.SSHClient,
        hostname: str,
        key: paramiko.PKey,
    ) -> None:
        del client
        actual = base64.b64encode(
            hashlib.sha256(key.asbytes()).digest()
        ).decode("ascii").rstrip("=")
        if not hmac.compare_digest(actual, self.expected_fingerprint):
            raise paramiko.SSHException(
                f"Huella SSH no coincide para {hostname}. "
                f"Esperada SHA256:{self.expected_fingerprint}; "
                f"recibida SHA256:{actual}."
            )


class SftpLogSource:
    def __init__(
        self,
        config: AppConfig,
        confirm_host_key: HostKeyConfirmation | None = None,
    ) -> None:
        self.config = config
        self.confirm_host_key = confirm_host_key

    @contextmanager
    def connected(self) -> Generator[paramiko.SFTPClient, None, None]:
        self.config.validate_sftp()
        ssh = paramiko.SSHClient()
        ssh.load_system_host_keys()
        self.config.sftp_known_hosts_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        self.config.sftp_known_hosts_path.touch(exist_ok=True)
        ssh.load_host_keys(str(self.config.sftp_known_hosts_path))
        if self.config.sftp_host_key_sha256:
            host_key_policy = Sha256HostKeyPolicy(
                self.config.sftp_host_key_sha256
            )
        else:
            host_key_policy = ConfirmHostKeyPolicy(
                self.config.sftp_known_hosts_path,
                self.confirm_host_key,
            )
        ssh.set_missing_host_key_policy(host_key_policy)
        try:
            ssh.connect(
                hostname=self.config.sftp_host,
                port=self.config.sftp_port,
                username=self.config.sftp_username,
                password=self.config.sftp_password,
                timeout=10,
                banner_timeout=10,
                auth_timeout=10,
            )
            sftp = ssh.open_sftp()
            try:
                yield sftp
            finally:
                sftp.close()
        finally:
            ssh.close()

    def list_logs(self) -> list[str]:
        root = PurePosixPath(self.config.sftp_root)
        paths: list[str] = []
        with self.connected() as sftp:
            pending = [str(root)]
            visited: set[str] = set()
            while pending:
                directory = pending.pop()
                if directory in visited:
                    continue
                visited.add(directory)
                for entry in sftp.listdir_attr(directory):
                    remote_path = str(PurePosixPath(directory) / entry.filename)
                    mode = entry.st_mode
                    if mode is not None and stat.S_ISDIR(mode):
                        pending.append(remote_path)
                    elif entry.filename.lower().endswith(".log"):
                        paths.append(remote_path)
        return sorted(paths, key=str.casefold)

    @staticmethod
    def file_size(sftp: paramiko.SFTPClient, remote_path: str) -> int:
        return int(sftp.stat(remote_path).st_size)

    @staticmethod
    def count_lines(
        sftp: paramiko.SFTPClient,
        remote_path: str,
        byte_limit: int,
    ) -> int:
        line_count = 0
        bytes_read = 0
        with sftp.open(remote_path, "rb") as remote_file:
            while bytes_read < byte_limit:
                chunk = remote_file.read(min(65536, byte_limit - bytes_read))
                if not chunk:
                    break
                line_count += chunk.count(b"\n")
                bytes_read += len(chunk)
        return line_count

    @staticmethod
    def iter_complete_lines(
        sftp: paramiko.SFTPClient,
        remote_path: str,
        offset: int,
    ) -> Iterator[tuple[int, int, str]]:
        with sftp.open(remote_path, "rb") as remote_file:
            remote_file.seek(offset)
            while True:
                start = int(remote_file.tell())
                raw_line = remote_file.readline()
                if not raw_line or not raw_line.endswith(b"\n"):
                    return
                end = int(remote_file.tell())
                yield start, end, raw_line.decode("utf-8", errors="replace")
