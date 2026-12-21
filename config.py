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
