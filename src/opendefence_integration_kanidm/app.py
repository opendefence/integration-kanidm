"""The operator: the UserBinding controller"""

import logging

from cloudcoil.application import Application, RBACRule
from cloudcoil.controller import HealthServer
from lib_opendefence_core.models.v1alpha1 import UserBinding

from . import users

NAME = "kanidm-operator"
HEALTH_PORT = 8080

app = Application(
    NAME,
    users.bindings,
    namespace=users.NAMESPACE,
    leader_election=True,
    health=HealthServer(host="0.0.0.0", port=HEALTH_PORT),  # nosec B104
    rules=(RBACRule(UserBinding, verbs=("create", "delete")),),
)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    # httpx logs one line for each request, the lease renewals included
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app.main()
