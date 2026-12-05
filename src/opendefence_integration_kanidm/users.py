"""One UserBinding for each User that holds a Kanidm role"""

from cloudcoil.apimachinery import ObjectMeta
from cloudcoil.controller import Controller, Request, ResourceKey
from lib_opendefence_core.models.v1alpha1 import (
    API_VERSION,
    ObjectRef,
    User,
    UserBinding,
    UserBindingSpec,
)

NAMESPACE = "kanidm"
# superadmin is a core role: it counts as kanidm-admin here
KANIDM_ROLES = {"kanidm-user", "kanidm-admin", "superadmin"}


def wanted(user: User) -> bool:
    """Return True for an approved, not revoked User that holds a Kanidm role."""
    roles = user.status.effective_roles if user.status else []
    return (
        user.spec.approved_at is not None
        and user.spec.revoked_at is None
        and not KANIDM_ROLES.isdisjoint(role.name for role in roles)
    )


async def reconcile(request: Request[UserBinding]) -> None:
    """Keep the binding exactly while the User is wanted."""
    # shortcut: bindings only, no Kanidm account and no Synced condition; add them with the Kanidm client
    user = request.cached(User).get(request.name)
    bindings_client = await request.client(UserBinding)
    if user is None or not wanted(user):
        if request.resource is not None:
            await bindings_client.delete(request.name)
        return
    if request.resource is None:
        await bindings_client.create(
            UserBinding(
                api_version=API_VERSION,
                kind="UserBinding",
                metadata=ObjectMeta(name=request.name, namespace=request.namespace),
                spec=UserBindingSpec(user_ref=ObjectRef(name=request.name)),
            )
        )


bindings = Controller(UserBinding, reconcile, name="userbindings", events=False, status_updates=False)


def user_key(user: User) -> list[ResourceKey]:
    return [ResourceKey(user.name, NAMESPACE)] if user.name else []


bindings.watch(User, mapper=user_key)
