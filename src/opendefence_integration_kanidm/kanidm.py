"""Kanidm REST API client, signed in as idm_admin"""

import logging
from typing import Any, Self

import httpx

LOGGER = logging.getLogger(__name__)

# shortcut: idm_admin rather than a least-privilege service account; add one once the operator's writes settle
ADMIN = "idm_admin"


class Kanidm:
    """Async client for Kanidm's REST API. Use as an async context manager.

    It signs in with a privileged session, keeps the token, and signs in again once when Kanidm refuses it.
    """

    def __init__(self, url: str, password: str) -> None:
        self._password = password
        self._token: str | None = None
        self._client = httpx.AsyncClient(base_url=url, timeout=30.0)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._client.aclose()

    async def _auth_step(self, step: dict[str, Any], session: dict[str, str]) -> httpx.Response:
        resp = await self._client.post("/v1/auth", json={"step": step}, headers=session)
        resp.raise_for_status()
        return resp

    async def _sign_in(self) -> str:
        """Return a new token for ADMIN, with write access."""
        resp = await self._auth_step({"init2": {"username": ADMIN, "issue": "token", "privileged": True}}, {})
        session = {"x-kanidm-auth-session-id": resp.headers["x-kanidm-auth-session-id"]}
        await self._auth_step({"begin": "password"}, session)
        resp = await self._auth_step({"cred": {"password": self._password}}, session)
        LOGGER.info("Signed in to Kanidm as %s", ADMIN)
        return str(resp.json()["state"]["success"])

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Send a request as ADMIN and raise on an error status."""
        for attempt in range(2):
            if self._token is None or attempt:
                self._token = await self._sign_in()
            resp = await self._client.request(
                method, path, headers={"authorization": f"Bearer {self._token}"}, **kwargs
            )
            # Tokens expire after a day, and a privileged session turns read-only after 10 minutes
            if resp.status_code not in (401, 403):
                break
        resp.raise_for_status()
        return resp
