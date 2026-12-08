"""Kanidm groups mirroring core: role-<name> for each Role, group-<name> for each Group, nested as in core.

Kanidm's memberships are transitive, so a person's groups in Kanidm are the User's effective roles and groups:
group-<G> holds the persons that list G and the group-<C> of each child C of G,
role-<R> holds the persons that list R and the group-<G> of each Group G that lists R.
"""

from cloudcoil.controller import Controller, Request, ResourceKey
from lib_opendefence_core.models.v1alpha1 import Group, ObjectRef, Role, User, UserBinding

from . import users
from .kanidm import Kanidm

PREFIXES = ("role-", "group-")
# Each reconcile writes every mirrored group, so any change maps to this one key
KEY = ResourceKey("kanidm-groups", users.NAMESPACE)

# Set by the leader lifespan
kanidm: Kanidm | None = None


def _names(refs: list[ObjectRef]) -> set[str]:
    return {ref.name for ref in refs}


def wanted_groups(roles: list[Role], groups: list[Group], people: list[User]) -> dict[str, tuple[str, str, list[str]]]:
    """Return the UUID, description and member names of each mirrored group, by its Kanidm name."""
    people = [user for user in people if user.name and users.wanted(user)]
    wanted: dict[str, tuple[str, str, list[str]]] = {}
    for group in groups:
        members = [str(user.name) for user in people if group.name in _names(user.spec.assigned_groups)]
        members += [
            f"group-{child.name}"
            for child in groups
            if child.spec.assigned_parent is not None and child.spec.assigned_parent.name == group.name
        ]
        wanted[f"group-{group.name}"] = (_uid(group), group.spec.display_name, sorted(members))
    for role in roles:
        members = [str(user.name) for user in people if role.name in _names(user.spec.assigned_roles)]
        members += [f"group-{group.name}" for group in groups if role.name in _names(group.spec.assigned_roles)]
        wanted[f"role-{role.name}"] = (_uid(role), role.spec.display_name, sorted(members))
    return wanted


def _uid(resource: Role | Group) -> str:
    # The UUID is core's, so an OIDC groups claim by UUID survives a rebuild
    if resource.metadata is None or resource.metadata.uid is None:
        raise ValueError(f"{resource.kind} {resource.name} has no UID")
    return resource.metadata.uid


async def reconcile(request: Request[UserBinding]) -> None:
    """Make Kanidm's role-* and group-* groups exactly core's Roles and Groups."""
    # shortcut: group managers are not mirrored; add them when Kanidm should let managers edit membership
    if kanidm is None:
        raise RuntimeError("The Kanidm client is not set up")
    wanted = wanted_groups(request.cached(Role).list(), request.cached(Group).list(), request.cached(User).list())
    existing = {name: attrs for name, attrs in (await kanidm.groups()).items() if name.startswith(PREFIXES)}
    # A person the users controller has yet to create joins when its binding turns Synced
    persons = await kanidm.person_names()
    for name, (uuid, description, _) in wanted.items():
        if name not in existing:
            await kanidm.create_group(name, uuid, description)
        elif existing[name].get("description") != [description]:
            await kanidm.set_group_attr(name, "description", [description])
    for name, (_, _, members) in wanted.items():
        present = [member for member in members if member.startswith(PREFIXES) or member in persons]
        if sorted(existing.get(name, {}).get("member", [])) != present:
            await kanidm.set_group_attr(name, "member", present)
    for name in existing.keys() - wanted.keys():
        await kanidm.delete_group(name)


def _all(_: Role | Group | User) -> list[ResourceKey]:
    return [KEY]


# Over the operator's own UserBindings: cloudcoil grants patch on a controller's resource, and core's stay read-only.
# A binding's status changes when its person is created, which brings the person into its groups.
mirror = Controller(
    UserBinding, reconcile, name="kanidm-groups", report_status=False, events=False, status_updates=True
)
mirror.watch(Role, mapper=_all)
mirror.watch(Group, mapper=_all)
mirror.watch(User, mapper=_all)
