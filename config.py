import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _project_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path.resolve()


def _sftp_known_hosts_path() -> Path:
    app_data = os.getenv("APPDATA")
    if app_data:
        return Path(app_data) / "TrackNet" / "sftp_known_hosts"
    return Path.home() / ".tracknet" / "sftp_known_hosts"


def _env_bool(name: str, default: str) -> bool:
    value = os.getenv(name, default).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} debe ser yes/no, true/false, on/off o 1/0.")


@dataclass(frozen=True)
class AppConfig:
    api_endpoint: str
    api_key: str
    api_timeout_seconds: float
    api_retries: int
    api_retry_delay_seconds: float
    output_dir: Path
    parser_path: Path
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str
    db_sslmode: str
    sqlserver_driver: str
    sqlserver_server: str
    sqlserver_port: int
    sqlserver_database: str
    sqlserver_username: str
    sqlserver_password: str
    sqlserver_encrypt: bool
    sqlserver_trust_server_certificate: bool
    sftp_host: str
    sftp_port: int
    sftp_username: str
    sftp_password: str
    sftp_host_key_sha256: str
    sftp_known_hosts_path: Path
    sftp_root: str
    sftp_poll_interval_seconds: float

    @classmethod
    def from_env(cls) -> "AppConfig":
        return cls(
            api_endpoint=os.getenv(
                "TRACKNET_API_ENDPOINT",
                "https://tracktotal.com:8111/api/tracknet/datos",
            ),
            api_key=os.getenv("TRACKNET_API_KEY", "").strip(),
            api_timeout_seconds=float(os.getenv("API_TIMEOUT_SECONDS", "30")),
            api_retries=int(os.getenv("API_RETRIES", "3")),
            api_retry_delay_seconds=float(
                os.getenv("API_RETRY_DELAY_SECONDS", "2")
            ),
            output_dir=_project_path(os.getenv("RESULTS_DIR", "ResultadosApi")),
            parser_path=_project_path(
                os.getenv("PARSER_PATH", "parse_gestor_trackme.py")
            ),
            db_host=os.getenv("PGHOST", "localhost"),
            db_port=int(os.getenv("PGPORT", "5432")),
            db_name=os.getenv("PGDATABASE", "tracknet"),
            db_user=os.getenv("PGUSER", "postgres"),
            db_password=os.getenv("PGPASSWORD", ""),
            db_sslmode=os.getenv("PGSSLMODE", "prefer"),
            sqlserver_driver=os.getenv(
                "SQLSERVER_DRIVER",
                "ODBC Driver 18 for SQL Server",
            ).strip(),
            sqlserver_server=os.getenv("SQLSERVER_SERVER", "").strip(),
            sqlserver_port=int(os.getenv("SQLSERVER_PORT", "1433")),
            sqlserver_database=os.getenv("SQLSERVER_DATABASE", "TrackMe").strip(),
            sqlserver_username=os.getenv("SQLSERVER_USERNAME", "").strip(),
            sqlserver_password=os.getenv("SQLSERVER_PASSWORD", ""),
            sqlserver_encrypt=_env_bool("SQLSERVER_ENCRYPT", "yes"),
            sqlserver_trust_server_certificate=_env_bool(
                "SQLSERVER_TRUST_SERVER_CERTIFICATE",
                "no",
            ),
            sftp_host=os.getenv("SFTP_HOST", "10.0.171.41").strip(),
            sftp_port=int(os.getenv("SFTP_PORT", "22")),
            sftp_username=os.getenv("SFTP_USERNAME", "consorcio123").strip(),
            sftp_password=os.getenv("SFTP_PASSWORD", ""),
            sftp_host_key_sha256=os.getenv("SFTP_HOST_KEY_SHA256", "").strip(),
            sftp_known_hosts_path=_sftp_known_hosts_path(),
            sftp_root=os.getenv(
                "SFTP_ROOT",
                "/var/log/gestor-trackme/",
            ).rstrip("/") or "/",
            sftp_poll_interval_seconds=float(
                os.getenv("SFTP_POLL_INTERVAL_SECONDS", "3")
            ),
        )

    def validate(self) -> None:
        if not self.api_key:
            raise ValueError("Configura TRACKNET_API_KEY en el archivo .env.")
        if self.api_timeout_seconds <= 0:
            raise ValueError("API_TIMEOUT_SECONDS debe ser mayor que cero.")
        if self.api_retries < 0:
            raise ValueError("API_RETRIES no puede ser negativo.")
        if self.api_retry_delay_seconds < 0:
            raise ValueError("API_RETRY_DELAY_SECONDS no puede ser negativo.")
        if not self.api_endpoint.startswith(("http://", "https://")):
            raise ValueError("TRACKNET_API_ENDPOINT debe ser una URL HTTP o HTTPS.")
        if not self.sftp_host:
            raise ValueError("SFTP_HOST no puede estar vacío.")
        if not 1 <= self.sftp_port <= 65535:
            raise ValueError("SFTP_PORT debe estar entre 1 y 65535.")
        if self.sftp_poll_interval_seconds <= 0:
            raise ValueError("SFTP_POLL_INTERVAL_SECONDS debe ser mayor que cero.")

    def validate_sftp(self) -> None:
        if not self.sftp_username:
            raise ValueError("Configura SFTP_USERNAME en el archivo .env.")
        if not self.sftp_password:
            raise ValueError("Configura SFTP_PASSWORD en el archivo .env.")
