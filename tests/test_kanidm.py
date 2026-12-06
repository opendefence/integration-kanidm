import json

import httpx

from opendefence_integration_kanidm.kanidm import Kanidm

SESSION = "session-1"


def _kanidm(statuses: list[int | httpx.Response]) -> tuple[Kanidm, list[httpx.Request]]:
    """A client whose /v1/auth signs in with tokens token-1, token-2, ... and whose API answers each status in turn."""
    requests: list[httpx.Request] = []
    tokens = iter(range(1, 100))
    answers = iter(statuses)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path != "/v1/auth":
            answer = next(answers)
            return answer if isinstance(answer, httpx.Response) else httpx.Response(answer)
        step = json.loads(request.content)["step"]
        if "init2" in step:
            return httpx.Response(200, headers={"x-kanidm-auth-session-id": SESSION}, json={"state": {"choose": []}})
        if "begin" in step:
            return httpx.Response(200, json={"state": {"continue": ["password"]}})
        return httpx.Response(200, json={"state": {"success": f"token-{next(tokens)}"}})

    kanidm = Kanidm("http://kanidm.test", "secret")
    kanidm._client = httpx.AsyncClient(base_url="http://kanidm.test", transport=httpx.MockTransport(handler))
    return kanidm, requests


async def test_signs_in_as_privileged_idm_admin() -> None:
    kanidm, requests = _kanidm([200])
    await kanidm.request("GET", "/v1/self")
    steps = [json.loads(request.content)["step"] for request in requests[:3]]
    assert steps == [
        {"init2": {"username": "idm_admin", "issue": "token", "privileged": True}},
        {"begin": "password"},
        {"cred": {"password": "secret"}},  # pragma: allowlist secret
    ]
    assert [request.headers.get("x-kanidm-auth-session-id") for request in requests[:3]] == [None, SESSION, SESSION]
    assert requests[3].headers["authorization"] == "Bearer token-1"


async def test_keeps_the_token() -> None:
    kanidm, requests = _kanidm([200, 200])
    await kanidm.request("GET", "/v1/self")
    await kanidm.request("GET", "/v1/self")
    assert [request.url.path for request in requests].count("/v1/auth") == 3


async def test_signs_in_again_once_when_refused() -> None:
    kanidm, requests = _kanidm([403, 200, 403, 403])
    await kanidm.request("POST", "/v1/person")
    assert requests[-1].headers["authorization"] == "Bearer token-2"
    try:
        await kanidm.request("POST", "/v1/person")
    except httpx.HTTPStatusError as error:
        assert error.response.status_code == 403
    else:
        raise AssertionError("a second refusal must raise")
    assert requests[-1].headers["authorization"] == "Bearer token-3"


async def test_certificates_are_pem_by_entry() -> None:
    entry = {"attrs": {"uuid": ["entry-1"], "certificate": ["ab12\n-----BEGIN CERTIFICATE-----\nTEFG\n"]}}
    kanidm, _ = _kanidm([httpx.Response(200, json=[entry])])
    assert await kanidm.certificates("user-alpha") == {"entry-1": "-----BEGIN CERTIFICATE-----\nTEFG\n"}


async def test_deleting_a_missing_person_is_fine() -> None:
    kanidm, requests = _kanidm([404])
    await kanidm.delete_person("user-alpha")
    assert (requests[-1].method, requests[-1].url.path) == ("DELETE", "/v1/person/user-alpha")


async def test_group_members_are_names() -> None:
    entry = {"attrs": {"name": ["role-pilot"], "member": ["user-alpha@example.org", "group-wing@example.org"]}}
    kanidm, _ = _kanidm([httpx.Response(200, json=[entry])])
    assert (await kanidm.groups())["role-pilot"]["member"] == ["user-alpha", "group-wing"]
