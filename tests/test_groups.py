from collections.abc import Iterator
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from cloudcoil.apimachinery import ObjectMeta
from cloudcoil.controller import Request
from lib_opendefence_core.models.v1alpha1 import (
    API_VERSION,
    Group,
    GroupSpec,
    ObjectRef,
    Role,
    RoleSpec,
    User,
    UserBinding,
    UserSpec,
)

from opendefence_integration_kanidm import groups
from opendefence_integration_kanidm.kanidm import Kanidm

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def role(name: str) -> Role:
    return Role(
        api_version=API_VERSION,
        kind="Role",
        metadata=ObjectMeta(name=name, uid=f"uid-{name}"),
        spec=RoleSpec(display_name=name.title()),
    )


def group(name: str, *, parent: str | None = None, roles: tuple[str, ...] = ()) -> Group:
    return Group(
        api_version=API_VERSION,
        kind="Group",
        metadata=ObjectMeta(name=name, uid=f"uid-{name}"),
        spec=GroupSpec(
            display_name=name.title(),
            assigned_parent=ObjectRef(name=parent) if parent else None,
            assigned_roles=[ObjectRef(name=name) for name in roles],
        ),
    )


def user(name: str, *, roles: tuple[str, ...] = (), groups: tuple[str, ...] = (), revoked: bool = False) -> User:
    return User(
        api_version=API_VERSION,
        kind="User",
        metadata=ObjectMeta(name=name),
        spec=UserSpec(
            callsign=f"Callsign_{name.removeprefix('user-')}",
            approved_at=NOW,
            revoked_at=NOW if revoked else None,
            assigned_roles=[ObjectRef(name=name) for name in roles],
            assigned_groups=[ObjectRef(name=name) for name in groups],
        ),
    )


ROLES = [role("pilot"), role("medic")]
GROUPS = [group("wing", roles=("pilot",)), group("squadron", parent="wing"), group("flight", parent="squadron")]
USERS = [
    user("user-a", groups=("flight",)),
    user("user-b", roles=("medic",), groups=("wing",)),
    user("user-c", roles=("medic",), revoked=True),
]


def test_groups_nest_as_core_resolves_them() -> None:
    assert groups.wanted_groups(ROLES, GROUPS, USERS) == {
        "group-wing": ("uid-wing", "Wing", ["group-squadron", "user-b"]),
        "group-squadron": ("uid-squadron", "Squadron", ["group-flight"]),
        "group-flight": ("uid-flight", "Flight", ["user-a"]),
        # user-a reaches pilot through flight, squadron and wing; revoked user-c has no person
        "role-pilot": ("uid-pilot", "Pilot", ["group-wing"]),
        "role-medic": ("uid-medic", "Medic", ["user-b"]),
    }


@pytest.fixture
def kanidm() -> Iterator[AsyncMock]:
    fake = AsyncMock(spec=Kanidm)
    fake.person_names.return_value = {"user-a", "idm_admin"}
    existing: dict[str, dict[str, list[str]]] = {
        "idm_admins": {"name": ["idm_admins"], "member": ["idm_admin"]},
        "role-pilot": {"name": ["role-pilot"], "description": ["Old"], "member": ["group-wing"]},
        "role-gone": {"name": ["role-gone"], "member": []},
    }
    fake.groups.return_value = existing
    groups.kanidm = fake
    yield fake
    groups.kanidm = None


def request_for(roles: list[Role], found_groups: list[Group], users: list[User]) -> Request[UserBinding]:
    request = Mock(spec=Request)
    lists = {Role: roles, Group: found_groups, User: users}

    def cached(kind: type) -> Mock:
        return Mock(list=Mock(return_value=lists[kind]))

    request.cached.side_effect = cached
    return cast(Request[UserBinding], request)


async def test_reconcile_writes_only_the_differences(kanidm: AsyncMock) -> None:
    await groups.reconcile(
        request_for(
            [role("pilot")],
            [group("wing", roles=("pilot",))],
            [user("user-a", groups=("wing",)), user("user-b", groups=("wing",))],
        )
    )
    kanidm.create_group.assert_awaited_once_with("group-wing", "uid-wing", "Wing")
    # user-b has no person yet, so it joins later
    assert kanidm.set_group_attr.await_args_list == [
        (("role-pilot", "description", ["Pilot"]),),
        (("group-wing", "member", ["user-a"]),),
    ]
    kanidm.delete_group.assert_awaited_once_with("role-gone")
