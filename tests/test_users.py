from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from cloudcoil.apimachinery import ObjectMeta
from cloudcoil.controller import Request
from lib_opendefence_core.models.v1alpha1 import (
    API_VERSION,
    ObjectRef,
    ResolvedRef,
    User,
    UserBinding,
    UserBindingSpec,
    UserSpec,
    UserStatus,
)

from opendefence_integration_kanidm import users

NOW = datetime(2026, 1, 1, tzinfo=UTC)
BINDING = UserBinding(
    api_version=API_VERSION,
    kind="UserBinding",
    metadata=ObjectMeta(name="user-alpha", namespace="kanidm"),
    spec=UserBindingSpec(user_ref=ObjectRef(name="user-alpha")),
)


def user(*, roles: tuple[str, ...] = ("kanidm-user",), approved: bool = True, revoked: bool = False) -> User:
    return User(
        api_version=API_VERSION,
        kind="User",
        metadata=ObjectMeta(name="user-alpha"),
        spec=UserSpec(
            callsign="Lokki",
            approved_at=NOW if approved else None,
            revoked_at=NOW if revoked else None,
        ),
        status=UserStatus(effective_roles=[ResolvedRef(name=name, uid=name) for name in roles]),
    )


@pytest.fixture
def bindings() -> AsyncMock:
    return AsyncMock()


def request_for(bindings: AsyncMock, found: User | None, binding: UserBinding | None) -> Request[UserBinding]:
    request = Mock(spec=Request)
    request.name = "user-alpha"
    request.namespace = "kanidm"
    request.resource = binding
    request.cached.return_value.get.return_value = found
    request.client = AsyncMock(return_value=bindings)
    return cast(Request[UserBinding], request)


@pytest.mark.parametrize("role", ["kanidm-user", "kanidm-admin", "superadmin"])
async def test_wanted_user_without_a_binding_gets_one(bindings: AsyncMock, role: str) -> None:
    await users.reconcile(request_for(bindings, user(roles=(role,)), None))
    created: UserBinding = bindings.create.await_args.args[0]
    assert (created.name, created.namespace, created.spec.user_ref.name) == ("user-alpha", "kanidm", "user-alpha")


async def test_wanted_user_with_a_binding_is_left_alone(bindings: AsyncMock) -> None:
    await users.reconcile(request_for(bindings, user(), BINDING))
    assert bindings.mock_calls == []


@pytest.mark.parametrize("found", [user(roles=("tak-user",)), user(approved=False), user(revoked=True), None])
async def test_unwanted_user_loses_the_binding(bindings: AsyncMock, found: User | None) -> None:
    await users.reconcile(request_for(bindings, found, BINDING))
    bindings.delete.assert_awaited_once_with("user-alpha")


@pytest.mark.parametrize("found", [user(roles=()), None])
async def test_unwanted_user_without_a_binding_is_left_alone(bindings: AsyncMock, found: User | None) -> None:
    await users.reconcile(request_for(bindings, found, None))
    assert bindings.mock_calls == []


def test_user_key() -> None:
    assert users.user_key(user()) == [users.ResourceKey("user-alpha", "kanidm")]
