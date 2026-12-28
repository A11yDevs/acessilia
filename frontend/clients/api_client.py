from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

import httpx

API_VERSION_PREFIX = "/api/v1"
_PATH_SEGMENT = r"[A-Za-z0-9_-]{1,128}"


class ApiError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class ApiClient:
    """HTTP client for the Acessilia API.

    Used by the frontends (web, telegram, cli) and ready for new clients.
    """

    def __init__(
        self,
        base_url: str,
        timeout: float = 60.0,
        api_key: str | None = None,
        observability_token: str | None = None,
        operations_token: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._observability_token = observability_token
        self._operations_token = operations_token
        self._job_tokens: OrderedDict[str, str] = OrderedDict()
        self._headers: dict[str, str] = {}
        if api_key:
            self._headers["X-API-Key"] = api_key

    def _url(self, path: str) -> str:
        return f"{self.base_url}{API_VERSION_PREFIX}{path}"

    @staticmethod
    def _path_segment(value: str) -> str:
        """Return ``value`` if it is safe in a URL path, or fail as an unknown resource.

        Ids, tokens and formats can come from a visitor: "..", "/", "?" or "#"
        would send the request, with this client's credentials, to another API route.
        """
        if not re.fullmatch(_PATH_SEGMENT, value):
            raise ApiError(404, "Not found")
        return value

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.status_code >= 400:
            try:
                payload = response.json()
                detail = (
                    payload.get("detail", response.text)
                    if isinstance(payload, dict)
                    else response.text
                )
            except ValueError:
                detail = response.text
            raise ApiError(response.status_code, str(detail))

    @staticmethod
    def _json_object(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise ApiError(502, "Invalid JSON response from API") from exc
        if not isinstance(payload, dict):
            raise ApiError(502, "Expected a JSON object from API")
        return payload

    async def submit_job(
        self,
        file_path: Path,
        filename: str,
        mode: str = "normal",
        custom_prompt: str | None = None,
        thinking_mode: bool = False,
        email: str | None = None,
        source: str = "api",
    ) -> dict[str, Any]:
        data = {
            "mode": mode,
            "thinking_mode": str(thinking_mode).lower(),
            "source": source,
        }
        if custom_prompt:
            data["custom_prompt"] = custom_prompt
        if email:
            data["email"] = email
        files = {}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            with file_path.open("rb") as file_handle:
                files["document_file"] = (filename, file_handle, "application/octet-stream")
                response = await client.post(
                    self._url("/jobs"),
                    files=files,
                    data=data,
                    headers=self._headers,
                )
        self._raise_for_status(response)
        result = self._json_object(response)
        task_id = result.get("task_id")
        token = result.get("job_token")
        if (
            not isinstance(task_id, str)
            or not re.fullmatch(_PATH_SEGMENT, task_id)
            or (token is not None and not isinstance(token, str))
        ):
            raise ApiError(502, "Invalid job receipt from API")
        if result.get("job_token"):
            self.remember_job_token(result["task_id"], result["job_token"])
        return result

    def remember_job_token(self, task_id: str, job_token: str) -> None:
        """Register a job token received earlier, including after a bot restart."""
        self._job_tokens[task_id] = job_token
        self._job_tokens.move_to_end(task_id)
        while len(self._job_tokens) > 256:
            self._job_tokens.popitem(last=False)

    async def get_job_status(self, task_id: str, job_token: str | None = None) -> dict[str, Any]:
        segment = self._path_segment(task_id)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                self._url(f"/jobs/{segment}"), headers=self._job_headers(task_id, job_token)
            )
        self._raise_for_status(response)
        return self._json_object(response)

    async def cancel_job(self, task_id: str, job_token: str | None = None) -> dict[str, Any]:
        segment = self._path_segment(task_id)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                self._url(f"/jobs/{segment}/cancel"), headers=self._job_headers(task_id, job_token)
            )
        self._raise_for_status(response)
        return self._json_object(response)

    def _job_headers(self, task_id: str, token: str | None = None) -> dict[str, str]:
        headers = dict(self._headers)
        access_token = token or self._job_tokens.get(task_id)
        if access_token:
            headers["X-Job-Token"] = access_token
        return headers

    async def get_download_info(self, token: str) -> dict[str, Any]:
        segment = self._path_segment(token)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                self._url(f"/download/{segment}"), headers=self._headers
            )
        self._raise_for_status(response)
        return self._json_object(response)

    async def download_file(
        self, token: str, format: str, destination: Path
    ) -> Path:
        path = f"/download/{self._path_segment(token)}/{self._path_segment(format)}"
        destination.parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            async with client.stream(
                "GET",
                self._url(path),
                headers=self._headers,
            ) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    await response.aclose()
                    raise ApiError(response.status_code, body.decode(errors="replace"))
                with destination.open("wb") as buffer:
                    async for chunk in response.aiter_bytes():
                        buffer.write(chunk)
        return destination

    async def health(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                self._url("/health"), headers=self._headers
            )
        self._raise_for_status(response)
        return self._json_object(response)

    async def history(self, limit: int = 20) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(
                self._url(f"/history?limit={limit}"), headers=self._admin_headers()
            )
        self._raise_for_status(response)
        return response.json()

    async def stats(self) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(self._url("/stats"), headers=self._admin_headers())
        self._raise_for_status(response)
        return self._json_object(response)

    async def clear_cache(self) -> int:
        """Clear the server's published processing cache; returns entries removed."""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                self._url("/cache/clear"), headers=self._operations_headers()
            )
        self._raise_for_status(response)
        return int(self._json_object(response).get("removed", 0))

    def _auth_headers(self, token: str | None) -> dict[str, str]:
        headers = dict(self._headers)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _admin_headers(self) -> dict[str, str]:
        return self._auth_headers(self._observability_token)

    def _operations_headers(self) -> dict[str, str]:
        return self._auth_headers(self._operations_token)


def get_default_client() -> ApiClient:
    from backend.config.settings import settings

    return ApiClient(
        base_url=settings.api_base_url,
        operations_token=settings.operations_api_token,
    )


default_client = get_default_client()
