import stat
from contextlib import contextmanager
from pathlib import PurePosixPath
from typing import Generator, Iterator

import paramiko

from config import AppConfig


class SftpLogSource:
    def __init__(self, config: AppConfig) -> None:
        self.config = config

    @contextmanager
    def connected(self) -> Generator[paramiko.SFTPClient, None, None]:
        self.config.validate_sftp()
        ssh = paramiko.SSHClient()
        ssh.load_system_host_keys()
        ssh.set_missing_host_key_policy(paramiko.RejectPolicy())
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
