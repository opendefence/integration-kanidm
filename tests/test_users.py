import base64
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from cloudcoil.apimachinery import ObjectMeta
from cloudcoil.controller import Request
from cloudcoil.models.cert_manager.v1 import CertificateRequest
from lib_opendefence_core.models.v1alpha1 import (
    API_VERSION,
    SYNCED_CONDITION,
    ObjectRef,
    User,
    UserBinding,
    UserBindingSpec,
    UserSpec,
    UserStatus,
)

from opendefence_integration_kanidm import users
from opendefence_integration_kanidm.kanidm import Kanidm

NOW = datetime(2026, 1, 1, tzinfo=UTC)
UID = "0b4e3f56-6f1c-4d7e-9a3b-2c1d0e9f8a7b"
BINDING = UserBinding(
    api_version=API_VERSION,
    kind="UserBinding",
    metadata=ObjectMeta(name="user-alpha", namespace="kanidm"),
    spec=UserBindingSpec(user_ref=ObjectRef(name="user-alpha")),
)
LEAF = "-----BEGIN CERTIFICATE-----\nTEFG\n-----END CERTIFICATE-----\n"
CA = "-----BEGIN CERTIFICATE-----\nQ0E=\n-----END CERTIFICATE-----\n"
OTHER = "-----BEGIN CERTIFICATE-----\nT1RIRVI=\n-----END CERTIFICATE-----\n"


def user(*, approved: bool = True, revoked: bool = False, certified: bool = True, callsign: str = "Lokki") -> User:
    return User(
        api_version=API_VERSION,
        kind="User",
        metadata=ObjectMeta(name="user-alpha", uid=UID),
        spec=UserSpec(callsign=callsign, approved_at=NOW if approved else None, revoked_at=NOW if revoked else None),
        status=UserStatus(public_key="ab12" if certified else None),
    )


@pytest.fixture
def kanidm() -> Iterator[AsyncMock]:
    fake = AsyncMock(spec=Kanidm)
    fake.person.return_value = {"displayname": ["Lokki"]}
    registered: dict[str, str] = {}
    fake.certificates.return_value = registered
    users.kanidm = fake
    yield fake
    users.kanidm = None


@pytest.fixture
def bindings() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def requests() -> AsyncMock:
    """The CertificateRequest client: user-alpha's chain is LEAF then CA."""
    client = AsyncMock()
    client.get.return_value = Mock(status=Mock(certificate=base64.b64encode((LEAF + CA).encode()).decode()))
    return client


def request_for(bindings: AsyncMock, requests: AsyncMock, found: User | None, binding: UserBinding | None) -> Mock:
    request = Mock(spec=Request)
    request.name = "user-alpha"
    request.namespace = "kanidm"
    request.resource = binding
    request.cached.return_value.get.return_value = found

    def client(kind: type) -> AsyncMock:
        return requests if kind is CertificateRequest else bindings

    request.client = AsyncMock(side_effect=client)
    return request


async def reconcile(request: Mock) -> None:
    await users.reconcile(cast(Request[UserBinding], request))


async def test_wanted_user_without_a_binding_gets_one(
    kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock
) -> None:
    await reconcile(request_for(bindings, requests, user(), None))
    created: UserBinding = bindings.create.await_args.args[0]
    assert (created.name, created.namespace, created.spec.user_ref.name) == ("user-alpha", "kanidm", "user-alpha")
    assert kanidm.mock_calls == []


async def test_new_person_is_named_and_identified_after_the_user(
    kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock
) -> None:
    kanidm.person.return_value = None
    request = request_for(bindings, requests, user(certified=False), BINDING)
    await reconcile(request)
    kanidm.create_person.assert_awaited_once_with("user-alpha", "Lokki", UID)
    request.condition.assert_called_once_with(SYNCED_CONDITION, True, reason="Provisioned")


async def test_changed_callsign_renames_the_person(kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock) -> None:
    await reconcile(request_for(bindings, requests, user(callsign="Kettu"), BINDING))
    kanidm.set_displayname.assert_awaited_once_with("user-alpha", "Kettu")
    kanidm.create_person.assert_not_awaited()


async def test_issued_certificate_replaces_any_other(
    kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock
) -> None:
    kanidm.certificates.return_value = {"old": OTHER}
    await reconcile(request_for(bindings, requests, user(), BINDING))
    requests.get.assert_awaited_once_with("user-user-alpha", "opendefence-client-certs")
    kanidm.remove_certificate.assert_awaited_once_with("old")
    kanidm.add_certificate.assert_awaited_once_with("user-alpha", LEAF)


async def test_registered_certificate_is_kept(kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock) -> None:
    # Kanidm re-encodes the PEM, so only the whitespace may differ
    kanidm.certificates.return_value = {"current": LEAF.replace("\n", "\r\n")}
    await reconcile(request_for(bindings, requests, user(), BINDING))
    kanidm.remove_certificate.assert_not_awaited()
    kanidm.add_certificate.assert_not_awaited()


async def test_withdrawn_certificate_is_removed(kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock) -> None:
    kanidm.certificates.return_value = {"current": LEAF}
    await reconcile(request_for(bindings, requests, user(certified=False), BINDING))
    requests.get.assert_not_awaited()
    kanidm.remove_certificate.assert_awaited_once_with("current")


async def test_failure_marks_the_binding_unsynced(kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock) -> None:
    requests.get.return_value = Mock(status=None)
    request = request_for(bindings, requests, user(), BINDING)
    with pytest.raises(ValueError, match="has no certificate"):
        await reconcile(request)
    assert request.condition.call_args.args[:2] == (SYNCED_CONDITION, False)
    kanidm.remove_certificate.assert_not_awaited()


@pytest.mark.parametrize("found", [user(approved=False), user(revoked=True), None])
async def test_unwanted_user_loses_the_person_then_the_binding(
    kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock, found: User | None
) -> None:
    await reconcile(request_for(bindings, requests, found, BINDING))
    kanidm.delete_person.assert_awaited_once_with("user-alpha")
    bindings.delete.assert_awaited_once_with("user-alpha")


@pytest.mark.parametrize("found", [user(revoked=True), None])
async def test_unwanted_user_without_a_binding_is_left_alone(
    kanidm: AsyncMock, bindings: AsyncMock, requests: AsyncMock, found: User | None
) -> None:
    await reconcile(request_for(bindings, requests, found, None))
    assert bindings.mock_calls == []
    assert kanidm.mock_calls == []


def test_leaf_is_the_first_certificate() -> None:
    assert users.leaf(base64.b64encode((LEAF + CA).encode()).decode()) == LEAF


def test_user_key() -> None:
    assert users.user_key(user()) == [users.ResourceKey("user-alpha", "kanidm")]
