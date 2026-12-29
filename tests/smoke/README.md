# Smoke test

`loopback.sh` runs `tests/security/zenoh_identity_acl.sh`. CI runs it on the router image that it builds from `compose/zenoh-router`.
The test starts a disposable router with disposable certificates and passwords under `mktemp`, and checks that:

- certificate CN and username are enforced together;
- a publish outside the granted keys is denied, also as a wildcard put that reaches a denied key;
- a quarantine deny overrides an allow;
- an active link closes when its certificate expires.

It never reads deployment certificates, `compose/.env` or runtime state. Build the image first:
`docker build -t efdi-zenoh-router:1.10.2-pq-crl-acl-3 compose/zenoh-router`. If the virtual environment is not there, set
`EFDI_ZENOH_PYTHON` to a Python with `eclipse-zenoh==1.9.0`.
