"""One UserBinding and one Kanidm person, signed in by the User's platform certificate, for each approved User"""

import base64

from cloudcoil.apimachinery import ObjectMeta
from cloudcoil.controller import Controller, Request, ResourceKey
from cloudcoil.models.cert_manager.v1 import CertificateRequest
from lib_opendefence_core.models.v1alpha1 import (
    API_VERSION,
    SYNCED_CONDITION,
    ObjectRef,
    User,
    UserBinding,
    UserBindingSpec,
)

from .kanidm import Kanidm

NAMESPACE = "kanidm"
# Where core keeps each User's CertificateRequest, user-<User name>
CLIENT_CERT_NAMESPACE = "opendefence-client-certs"
END_CERTIFICATE = "-----END CERTIFICATE-----"

# Set by the leader lifespan
kanidm: Kanidm | None = None


def wanted(user: User) -> bool:
    """Return True for an approved User that is not revoked."""
    return user.spec.approved_at is not None and user.spec.revoked_at is None


def leaf(chain: str) -> str:
    """Return the first certificate of a base64 PEM chain, as PEM."""
    pem = base64.b64decode(chain, validate=True).decode()
    return pem[: pem.index(END_CERTIFICATE) + len(END_CERTIFICATE)] + "\n"


def same_pem(first: str, second: str) -> bool:
    return first.split() == second.split()


async def certificate(request: Request[UserBinding], user: User) -> str | None:
    """Return the certificate core accepted for the User, as PEM, or None while there is none."""
    if user.status is None or user.status.public_key is None:
        return None
    # A missing request raises rather than returning None, which would remove the registered certificate
    client = await request.client(CertificateRequest)
    issued = await client.get(f"user-{user.name}", CLIENT_CERT_NAMESPACE)
    if issued.status is None or not issued.status.certificate:
        raise ValueError(f"CertificateRequest user-{user.name} has no certificate")
    return leaf(issued.status.certificate)


async def sync_person(kanidm: Kanidm, request: Request[UserBinding], user: User) -> None:
    """Make the person match the User: its callsign, and exactly the User's certificate."""
    if user.metadata is None or user.metadata.uid is None:
        raise ValueError(f"User {user.name} has no UID")
    # The name is the User's, as the callsign can change. The UUID is the User's, so the OIDC subject survives a rebuild.
    person = await kanidm.person(request.name)
    if person is None:
        await kanidm.create_person(request.name, user.spec.callsign, user.metadata.uid)
    elif person.get("displayname") != [user.spec.callsign]:
        await kanidm.set_displayname(request.name, user.spec.callsign)
    pem = await certificate(request, user)
    registered = await kanidm.certificates(request.name)
    for uuid, existing in registered.items():
        if pem is None or not same_pem(existing, pem):
            await kanidm.remove_certificate(uuid)
    if pem is not None and not any(same_pem(existing, pem) for existing in registered.values()):
        await kanidm.add_certificate(request.name, pem)


async def reconcile(request: Request[UserBinding]) -> None:
    """Keep the binding and the person exactly while the User is wanted."""
    if kanidm is None:
        raise RuntimeError("The Kanidm client is not set up")
    user = request.cached(User).get(request.name)
    bindings_client = await request.client(UserBinding)
    if user is None or not wanted(user):
        if request.resource is not None:
            # Deleting the person also ends its OIDC sessions; removing its certificate would not
            await kanidm.delete_person(request.name)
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
        return
    try:
        await sync_person(kanidm, request, user)
    except Exception as exc:
        request.condition(SYNCED_CONDITION, False, reason="ProvisionFailed", message=str(exc))
        raise
    request.condition(SYNCED_CONDITION, True, reason="Provisioned")


bindings = Controller(UserBinding, reconcile, name="userbindings", events=False, status_updates=False)


def user_key(user: User) -> list[ResourceKey]:
    return [ResourceKey(user.name, NAMESPACE)] if user.name else []


bindings.watch(User, mapper=user_key)
