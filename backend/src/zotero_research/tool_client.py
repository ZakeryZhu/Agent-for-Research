"""Authenticated loopback access shared by the CLI and external MCP bridge."""

import json
import re
from pathlib import Path

import httpx

from . import PROTOCOL, SERVICE_ID
from .paths import home, validate_namespace
from .tool_contracts import validate_arguments


class BackendUnavailable(ValueError):
    pass


class ToolClient:
    def __init__(
        self,
        namespace: str | None = None,
        root: Path | None = None,
        task_id: str | None = None,
    ):
        self.root = root if root is not None else home()
        self.namespace = validate_namespace(namespace) if namespace else None
        if task_id and not re.fullmatch(r"research_[0-9a-f]{16}", task_id):
            raise ValueError("invalid_client_task")
        self.task_id = task_id

    def profiles(self) -> list[str]:
        result = []
        for path in sorted((self.root / "profiles").glob("*")):
            if path.is_symlink() or not (path / "sources.sqlite3").is_file():
                continue
            try:
                result.append(validate_namespace(path.name))
            except ValueError:
                continue
        return result

    def selected_profile(self) -> str:
        profiles = self.profiles()
        if self.namespace:
            if self.namespace not in profiles:
                raise BackendUnavailable(
                    "profile_not_found: open Zotero and enable literature synchronization first"
                )
            return self.namespace
        if len(profiles) != 1:
            raise BackendUnavailable(
                "profile_required: run 'agent-for-research profiles' and select --profile ID"
            )
        return profiles[0]

    def connection(self) -> tuple[str, str]:
        try:
            values = []
            for name in ("endpoint.json", "pairing.json"):
                path = self.root / name
                if path.stat().st_size > 16384:
                    raise ValueError()
                values.append(json.loads(path.read_text(encoding="utf-8")))
            endpoint, pairing = values
            if any(
                not isinstance(v, dict)
                or v.get("service") != SERVICE_ID
                or v.get("protocol") != PROTOCOL
                for v in values
            ):
                raise ValueError()
            port, token = endpoint.get("port"), pairing.get("token")
            if (
                type(port) is not int
                or not 1 <= port <= 65535
                or not isinstance(token, str)
                or not 16 <= len(token) <= 512
            ):
                raise ValueError()
        except (OSError, ValueError, TypeError):
            raise BackendUnavailable(
                "backend_not_ready: start Agent for Research in Zotero, or run 'agent-for-research serve'"
            ) from None
        # Never accept an arbitrary URL, honor proxy environment variables or
        # follow a redirect with the local pairing credential.
        return f"http://127.0.0.1:{port}", token

    async def _request(self, path: str, arguments: dict | None = None) -> dict:
        url, token = self.connection()
        try:
            async with httpx.AsyncClient(
                timeout=30, trust_env=False, follow_redirects=False
            ) as client:
                response = await client.request(
                    "GET" if arguments is None else "POST",
                    url + path,
                    headers={"Authorization": "Bearer " + token},
                    json=arguments,
                )
        except httpx.HTTPError:
            raise BackendUnavailable(
                "backend_unreachable: start the Zotero plugin and run 'agent-for-research doctor'"
            ) from None
        if response.status_code in (401, 403):
            raise BackendUnavailable(
                "backend_authentication_failed: reopen the Zotero plugin to pair the local service"
            )
        if response.status_code == 404:
            raise BackendUnavailable(
                "research_tools_unavailable: update the backend runtime as well as the Zotero plugin"
            )
        if response.status_code >= 300:
            detail = "backend_request_failed"
            if response.status_code == 422:
                try:
                    value = response.json().get("detail")
                    if isinstance(value, str):
                        detail = value[:500]
                except (ValueError, AttributeError):
                    pass
            raise BackendUnavailable(detail)
        try:
            value = response.json()
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except ValueError:
            raise BackendUnavailable("invalid_backend_response") from None

    async def health(self) -> dict:
        value = await self._request("/v1/health")
        if value.get("service") != SERVICE_ID or value.get("protocol") != PROTOCOL:
            raise BackendUnavailable("incompatible_backend")
        if "research_tools_v1" not in value.get("capabilities", []):
            raise BackendUnavailable(
                "research_tools_unavailable: update the backend runtime as well as the Zotero plugin"
            )
        return value

    async def call(self, name: str, arguments: dict) -> dict:
        value = validate_arguments(name, arguments)
        namespace = self.selected_profile()
        query = "?task_id=" + self.task_id if self.task_id else ""
        return await self._request(f"/v1/{namespace}/tools/{name}" + query, value)
