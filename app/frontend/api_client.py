"""Small HTTP client for calls from the Streamlit frontend to FastAPI."""

import os
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

API_BASE_URL = os.getenv("ACME_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
API_TIMEOUT_SECONDS = float(os.getenv("ACME_API_TIMEOUT_SECONDS", "10"))


class APIClientError(Exception):
    """A connection or HTTP failure returned while calling FastAPI."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class APIClient:
    def __init__(self, base_url: str = API_BASE_URL, timeout: float = API_TIMEOUT_SECONDS):
        self._client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def get(self, path: str, *, headers: dict[str, str] | None = None) -> Any:
        return self._request("GET", path, headers=headers)

    def post(self, path: str, *, json: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
        return self._request("POST", path, json=json, headers=headers)

    def get_task_details(self, session_id: str, task_id: str, *, headers: dict[str, str]) -> Any:
        return self.get(f"/sessions/{session_id}/tasks/{task_id}", headers=headers)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
            response.raise_for_status()
            try:
                data = response.json()
            except ValueError as exc:
                raise APIClientError("The API returned invalid JSON.") from exc
            if not isinstance(data, dict):
                raise APIClientError("The API returned an unexpected response format.")
            return data
        except httpx.ConnectError as exc:
            raise APIClientError(f"Cannot connect to the API at {API_BASE_URL}.") from exc
        except httpx.TimeoutException as exc:
            raise APIClientError("The API request timed out.") from exc
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            logger.warning("API returned HTTP %s for %s %s", code, method, path)
            raise APIClientError(f"API returned HTTP {code}.", status_code=code) from exc
        except httpx.RequestError as exc:
            logger.warning("API request failed: %s", exc, exc_info=True)
            raise APIClientError("The API request failed. Check the connection and try again.") from exc

    def close(self) -> None:
        self._client.close()
