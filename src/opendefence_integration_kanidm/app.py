"""The operator: the UserBinding and group controllers, and the Kanidm client of the elected leader"""

import logging
import os
from collections.abc import AsyncIterator

from cloudcoil.application import Application, RBACRule
from cloudcoil.controller import HealthServer
from cloudcoil.models.cert_manager.v1 import CertificateRequest
from lib_opendefence_core.models.v1alpha1 import UserBinding

from . import groups, users
from .kanidm import Kanidm

NAME = "kanidm-operator"
HEALTH_PORT = 8080

app = Application(
    NAME,
    users.bindings,
    groups.mirror,
    namespace=users.NAMESPACE,
    leader_election=True,
    health=HealthServer(host="0.0.0.0", port=HEALTH_PORT),  # nosec B104
    rules=(
        RBACRule(UserBinding, verbs=("create", "delete")),
        # Each User's certificate, to register it with Kanidm
        RBACRule(
            CertificateRequest,
            verbs=("get",),
            plural="certificaterequests",
            scope="Namespaced",
            namespace=users.CLIENT_CERT_NAMESPACE,
        ),
    ),
)


@app.lifespan(scope="leader")
async def kanidm() -> AsyncIterator[None]:
    async with Kanidm("http://kanidm.kanidm.svc", os.environ["KANIDM_ADMIN_PASSWORD"]) as client:
        # Fail at start, not at the first reconcile, when Kanidm or the password is wrong
        await client.request("GET", "/v1/self")
        users.kanidm = groups.kanidm = client
        yield


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # httpx logs one line for each request, the lease renewals included
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app.main()
