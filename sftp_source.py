import base64
import hashlib
import hmac
import stat
from contextlib import contextmanager
from datetime import datetime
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

    def list_daily_system_logs(
        self,
        start_date: str,
        end_date: str | None = None,
    ) -> list[str]:
        try:
            first_day = datetime.strptime(start_date, "%Y%m%d").date()
        except ValueError as exc:
            raise ValueError(
                "La fecha inicial debe tener el formato YYYYMMDD."
            ) from exc
        last_day = None
        if end_date is not None:
            try:
                last_day = datetime.strptime(end_date, "%Y%m%d").date()
            except ValueError as exc:
                raise ValueError(
                    "La fecha final debe tener el formato YYYYMMDD."
                ) from exc

        root = PurePosixPath(self.config.sftp_root)
        paths: list[str] = []
        with self.connected() as sftp:
            for folder_entry in sftp.listdir_attr(str(root)):
                if folder_entry.st_mode is None or not stat.S_ISDIR(
                    folder_entry.st_mode
                ):
                    continue
                try:
                    folder_date = datetime.strptime(
                        folder_entry.filename,
                        "%Y%m%d",
                    ).date()
                except ValueError:
                    continue
                if folder_date < first_day or (
                    last_day is not None and folder_date > last_day
                ):
                    continue

                daily_folder = root / folder_entry.filename
                for entry in sftp.listdir_attr(str(daily_folder)):
                    if (
                        entry.st_mode is not None
                        and stat.S_ISDIR(entry.st_mode)
                    ):
                        continue
                    file_name = entry.filename.casefold()
                    if (
                        file_name.startswith("gestortrackme_sistema")
                        and file_name.endswith(".log")
                    ):
                        paths.append(str(daily_folder / entry.filename))
        return sorted(paths, key=str.casefold)

    @staticmethod
    def file_size(sftp: paramiko.SFTPClient, remote_path: str) -> int:
        return int(sftp.stat(remote_path).st_size)

    @staticmethod
    def last_complete_line_start(
        sftp: paramiko.SFTPClient,
        remote_path: str,
        size: int,
        chunk_size: int = 8192,
    ) -> int:
        if size <= 0:
            return 0
        if chunk_size < 1:
            raise ValueError("chunk_size debe ser mayor que cero.")

        with sftp.open(remote_path, "rb") as remote_file:
            search_end = size
            last_content = None
            while search_end > 0:
                chunk_start = max(0, search_end - chunk_size)
                remote_file.seek(chunk_start)
                chunk = remote_file.read(search_end - chunk_start)
                for index in range(len(chunk) - 1, -1, -1):
                    if chunk[index] not in (ord("\r"), ord("\n")):
                        last_content = chunk_start + index
                        break
                if last_content is not None:
                    break
                search_end = chunk_start

            if last_content is None:
                return size

            search_end = last_content
            while search_end > 0:
                chunk_start = max(0, search_end - chunk_size)
                remote_file.seek(chunk_start)
                chunk = remote_file.read(search_end - chunk_start)
                newline_index = chunk.rfind(b"\n")
                if newline_index >= 0:
                    return chunk_start + newline_index + 1
                search_end = chunk_start
        return 0

    @staticmethod
    def iter_complete_lines(
        sftp: paramiko.SFTPClient,
        remote_path: str,
        offset: int,
        end_offset: int | None = None,
    ) -> Iterator[tuple[int, int, str]]:
        with sftp.open(remote_path, "rb") as remote_file:
            remote_file.seek(offset)
            while True:
                start = int(remote_file.tell())
                if end_offset is not None and start >= end_offset:
                    return
                raw_line = remote_file.readline()
                if not raw_line or not raw_line.endswith(b"\n"):
                    return
                end = int(remote_file.tell())
                if end_offset is not None and end > end_offset:
                    return
                yield start, end, raw_line.decode("utf-8", errors="replace")
