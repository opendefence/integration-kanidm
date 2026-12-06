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

    async def person(self, name: str) -> dict[str, list[str]] | None:
        """Return the person's attributes, or None if there is no such person."""
        entry = (await self.request("GET", f"/v1/person/{name}")).json()
        return dict(entry["attrs"]) if entry else None

    async def create_person(self, name: str, displayname: str, uuid: str) -> None:
        attrs = {"name": [name], "displayname": [displayname], "uuid": [uuid]}
        await self.request("POST", "/v1/person", json={"attrs": attrs})
        LOGGER.info("Created Kanidm person %s", name)

    async def set_displayname(self, name: str, displayname: str) -> None:
        await self.request("PUT", f"/v1/person/{name}/_attr/displayname", json=[displayname])

    async def delete_person(self, name: str) -> None:
        """Delete the person, which ends its sessions. A missing person is not an error."""
        try:
            await self.request("DELETE", f"/v1/person/{name}")
        except httpx.HTTPStatusError as error:
            if error.response.status_code != 404:
                raise
            return
        LOGGER.info("Deleted Kanidm person %s", name)

    async def certificates(self, name: str) -> dict[str, str]:
        """Return the person's client certificates as PEM, by the UUID of each certificate's entry."""
        entries = (await self.request("GET", f"/v1/person/{name}/_certificate")).json()
        # Kanidm gives each as the hex SHA-256 of the public key, a newline, then the PEM
        return {entry["attrs"]["uuid"][0]: entry["attrs"]["certificate"][0].split("\n", 1)[1] for entry in entries}

    async def add_certificate(self, name: str, pem: str) -> None:
        await self.request("POST", f"/v1/person/{name}/_certificate", json={"attrs": {"certificate": [pem]}})
        LOGGER.info("Registered a client certificate for Kanidm person %s", name)

    async def remove_certificate(self, uuid: str) -> None:
        await self.request("DELETE", f"/scim/v1/Entry/{uuid}")
