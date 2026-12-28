import json
import threading
from dataclasses import dataclass
from typing import Any

import requests


@dataclass(frozen=True)
class ApiResult:
    http_status: int | None
    response_json: Any
    response_text: str | None
    ok: bool | None
    success: bool
    retryable: bool
    error: str | None


class ApiClient:
    def __init__(
        self,
        endpoint: str,
        timeout_seconds: float,
        api_key: str,
    ) -> None:
        self.endpoint = endpoint
        self.timeout_seconds = timeout_seconds
        self.api_key = api_key
        self._thread_local = threading.local()

    @property
    def session(self) -> requests.Session:
        session = getattr(self._thread_local, "session", None)
        if session is None:
            session = requests.Session()
            self._thread_local.session = session
        return session

    def send(self, payload: dict[str, Any]) -> ApiResult:
        try:
            response = self.session.post(
                self.endpoint,
                json=payload,
                headers={"X-Api-Key": self.api_key},
                timeout=self.timeout_seconds,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            return ApiResult(
                http_status=None,
                response_json=None,
                response_text=None,
                ok=None,
                success=False,
                retryable=True,
                error=f"Error de conexión: {exc}",
            )

        try:
            response_json = response.json()
        except (json.JSONDecodeError, requests.exceptions.JSONDecodeError):
            response_json = None

        status_ok = 200 <= response.status_code < 300
        response_is_object = isinstance(response_json, dict)
        api_ok = response_json.get("ok") if response_is_object else None
        valid_ok_field = isinstance(api_ok, bool)
        success = status_ok and valid_ok_field and api_ok is True
        retryable = (
            response.status_code in (408, 429)
            or response.status_code >= 500
            or (status_ok and not valid_ok_field)
        )

        error = None
        if not success:
            if not status_ok:
                error = f"HTTP {response.status_code}: {response.text[:1000]}"
            elif not response_is_object:
                error = (
                    "La API devolvió una respuesta JSON inválida o no-objeto: "
                    f"{response.text[:1000]}"
                )
            elif not valid_ok_field:
                error = "La respuesta JSON no contiene un campo booleano `ok`."
            elif api_ok is not True:
                error = (
                    "La API rechazó el envío (ok no es true): "
                    f"{json.dumps(response_json, ensure_ascii=False)}"
                )

        return ApiResult(
            http_status=response.status_code,
            response_json=response_json,
            response_text=response.text,
            ok=api_ok if isinstance(api_ok, bool) else None,
            success=success,
            retryable=retryable,
            error=error,
        )
