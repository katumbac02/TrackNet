import threading
from typing import Any, Callable

from config import AppConfig


class SqlServerTurnoLookup:
    QUERY = """
        SELECT tt.DiagramaServicioId, ds.idLinea, l.Descripcion
        FROM [TrackMe].[dbo].[TurnoTeorico] AS tt
        LEFT JOIN [TrackMe].[dbo].[DiagramaServicio] AS ds
            ON tt.DiagramaServicioId = ds.id
        LEFT JOIN [TrackMe].[dbo].[Linea] AS l
            ON ds.idLinea = l.id
        WHERE tt.id = ?
    """
    CONDUCTOR_QUERY = """
        SELECT TOP (1) [Apellido], [Nombre]
        FROM [TrackMe].[dbo].[Conductor]
        WHERE [Legajo] = ?
        ORDER BY [Activo] DESC, [deleted] ASC, [id] DESC
    """

    def __init__(
        self,
        config: AppConfig,
        connector: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        if connector is None:
            import pyodbc

            connector = pyodbc.connect
        self.connector = connector
        self._turno_cache: dict[int, tuple[Any, Any, Any] | None] = {}
        self._conductor_cache: dict[int, tuple[Any, Any] | None] = {}
        self._cache_lock = threading.Lock()

    def lookup(self, turno_id: int) -> tuple[Any, Any, Any] | None:
        if turno_id <= 0:
            raise ValueError("El id de TurnoTeorico debe ser mayor que cero.")
        with self._cache_lock:
            if turno_id not in self._turno_cache:
                self._turno_cache[turno_id] = self._query_turno(turno_id)
            return self._turno_cache[turno_id]

    def lookup_conductor(self, legajo: int) -> tuple[Any, Any] | None:
        if legajo <= 0:
            raise ValueError("El legajo del conductor debe ser mayor que cero.")
        with self._cache_lock:
            if legajo not in self._conductor_cache:
                self._conductor_cache[legajo] = self._query_conductor(legajo)
            return self._conductor_cache[legajo]

    def _query_turno(self, turno_id: int) -> tuple[Any, Any, Any] | None:
        connection_string = self._connection_string()
        connection = self.connector(connection_string, timeout=10)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(self.QUERY, turno_id)
                row = cursor.fetchone()
            finally:
                cursor.close()
        finally:
            connection.close()

        if row is None:
            return None
        return row[0], row[1], row[2]

    def _query_conductor(self, legajo: int) -> tuple[Any, Any] | None:
        connection_string = self._connection_string()
        connection = self.connector(connection_string, timeout=10)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(self.CONDUCTOR_QUERY, legajo)
                row = cursor.fetchone()
            finally:
                cursor.close()
        finally:
            connection.close()

        if row is None:
            return None
        return row[0], row[1]

    def _connection_string(self) -> str:
        if not self.config.sqlserver_server:
            raise ValueError(
                "Configura SQLSERVER_SERVER en .env para consultar SQL Server."
            )
        if not self.config.sqlserver_database:
            raise ValueError(
                "Configura SQLSERVER_DATABASE en .env para consultar SQL Server."
            )
        if not self.config.sqlserver_driver:
            raise ValueError(
                "Configura SQLSERVER_DRIVER en .env para consultar SQL Server."
            )
        if bool(self.config.sqlserver_username) != bool(
            self.config.sqlserver_password
        ):
            raise ValueError(
                "Configura SQLSERVER_USERNAME y SQLSERVER_PASSWORD juntos, "
                "o déjalos vacíos para usar autenticación de Windows."
            )

        server, port = self._server_address()
        parts = [
            f"DRIVER={self._odbc_value(self.config.sqlserver_driver)}",
            f"SERVER=tcp:{server},{port}",
            f"DATABASE={self._odbc_value(self.config.sqlserver_database)}",
            f"Encrypt={'yes' if self.config.sqlserver_encrypt else 'no'}",
            (
                "TrustServerCertificate="
                f"{'yes' if self.config.sqlserver_trust_server_certificate else 'no'}"
            ),
        ]
        if self.config.sqlserver_username:
            parts.extend(
                (
                    f"UID={self._odbc_value(self.config.sqlserver_username)}",
                    f"PWD={self._odbc_value(self.config.sqlserver_password)}",
                )
            )
        else:
            parts.append("Trusted_Connection=yes")
        return ";".join(parts)

    def _server_address(self) -> tuple[str, int]:
        server = self.config.sqlserver_server.strip()
        if server.lower().startswith("tcp:"):
            server = server[4:]

        port = self.config.sqlserver_port
        if "," in server:
            server, _, configured_port = server.rpartition(",")
            port = int(configured_port)
        elif server.count(":") == 1:
            server, _, configured_port = server.rpartition(":")
            port = int(configured_port)

        if not server or ";" in server:
            raise ValueError("SQLSERVER_SERVER debe contener un host válido.")
        if not 1 <= port <= 65535:
            raise ValueError("SQLSERVER_PORT debe estar entre 1 y 65535.")
        return server, port

    @staticmethod
    def _odbc_value(value: str) -> str:
        return "{" + value.replace("}", "}}") + "}"
