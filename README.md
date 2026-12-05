# integration-kanidm

Kanidm integration for the OpenDefence stack, as a Zarf package. It needs the [base](https://github.com/opendefence/base) and [core](https://github.com/opendefence/core) packages in the cluster.

```sh
mise install
task up                                                # cluster, base and core unless installed, then this checkout
task up BASE_VERSION=<version> CORE_VERSION=<version>  # the same, with the versions to install
task build:deploy                                      # this checkout only
task dev                                               # this checkout only, with Tilt: redeploys on change
task down
```

Kanidm serves its UI at `https://<domain>:<port>/ui`, by default port 8443. It claims that port with `httpsPorts` on its Integration, so it needs:

- base with the port in its `traefik.tlsPorts` value, and a kind cluster that maps it (`TLS_PORTS`)
- core with `httpsPorts` support

The port requires a platform client certificate, so a browser needs an enrolled user's certificate. To check Kanidm without one:

```sh
kubectl -n kanidm port-forward svc/kanidm 18443:8443
curl -k https://localhost:18443/status  # true
```

The deploy stores the password of Kanidm's `idm_admin` account in Secret `kanidm-idm-admin`:

```sh
kubectl -n kanidm get secret kanidm-idm-admin -o jsonpath='{.data.password}' | base64 -d
```

A deploy onto a new Kanidm volume with the Secret left over keeps the stale password: delete the Secret and redeploy.
