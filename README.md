# Integration KaniDM

_Note: This repo is archived and read-only, a decision was made to pivot away from kanidm for the opendefence OIDC provider._

Kanidm integration for the OpenDefence stack, as a Zarf package. It needs the [base](https://github.com/opendefence/base) and [core](https://github.com/opendefence/core) packages in the cluster.

```sh
mise install
task up                                                # cluster, base and core unless installed, then this checkout
task up BASE_VERSION=<version> CORE_VERSION=<version>  # the same, with the versions to install
task build:deploy                                      # this checkout only
task dev                                               # this checkout only, with Tilt: redeploys on change
task down
```

Kanidm serves its UI at `https://<domain>:<port>/ui`, by default port 8443. It claims that port with `httpsPorts` on its Integration. Traefik passes TLS through, so Kanidm presents the certificate for `<domain>` and reads the browser's platform client certificate itself. It needs:

- base with the port in its `traefik.tlsPorts` value, a kind cluster that maps it (`TLS_PORTS`), and Secret `client-ca` published to namespaces with the `platform.opendefence.fi/client-ca` label
- core with `tls: Passthrough` on `httpsPorts`

Meshed pods call Kanidm at `http://kanidm.kanidm.svc`. To check it from your machine:

```sh
kubectl -n kanidm port-forward svc/kanidm 18080:80
curl http://localhost:18080/status  # true
```

The Integration's spec cannot change once installed, so a deploy that changes `manifests/integration.yaml` needs `kubectl delete integration kanidm` first.

The deploy stores the password of Kanidm's `idm_admin` account in Secret `kanidm-idm-admin`:

```sh
kubectl -n kanidm get secret kanidm-idm-admin -o jsonpath='{.data.password}' | base64 -d
```

A deploy onto a new Kanidm volume with the Secret left over keeps the stale password: delete the Secret and redeploy.
