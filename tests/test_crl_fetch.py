"""CRL check on the gateway router: revocation_list only once crl.pem exists (zenohd does not start on a missing file), and the hourly
fetch timer from scripts/install-crl-fetch.sh (the same efdi-crl-fetch as EFDI-RouterIN/OUT)."""

import os
import pathlib
import shutil
import subprocess
import sys

import json5

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "compose" / "zenoh-admin"))
os.environ.setdefault("ZENOH_ADMIN_DB_USER", "test")
os.environ.setdefault("ZENOH_ADMIN_DB_PASSWORD", "test")
os.environ.setdefault("ZENOH_ADMIN_SECRET_KEY", "test-secret")
os.environ.setdefault("PARTNER_NAMESPACE", "hq")

from api import router_config  # noqa: E402

SCRIPT = ROOT / "scripts" / "install-crl-fetch.sh"


def _render(monkeypatch, tmp_path, crl: str | None, profile: str = "efdi") -> dict:
    monkeypatch.setattr(router_config, "TEMPLATE_PATH", str(ROOT / "examples" / "zenoh-router.json5.tmpl"))
    crl_path = tmp_path / "crl.pem"
    if crl is not None:
        crl_path.write_text(crl)
    monkeypatch.setattr(router_config, "CRL_PATH", str(crl_path))
    fields = router_config.ConfigFields(mtls_port=7447, local_tcp_port=7448, fabric_endpoint="", fabric_endpoints=[], fabric_tls_profile=profile,
                                 partner_namespace="gateway1", inbound_namespace="XX/IN", namespace_prefix="XX/ORG", publish_prefix="XX/ORG",
                                 verify_name_on_connect=False, plugins_loading_enabled=False)
    return json5.loads(router_config.render(fields))


def test_no_crl_file_no_revocation_list(monkeypatch, tmp_path):
    tls = _render(monkeypatch, tmp_path, None)["transport"]["link"]["tls"]
    assert "revocation_list" not in tls
    assert tls["close_link_on_expiration"] is True


def test_an_empty_crl_file_is_not_used(monkeypatch, tmp_path):
    assert "revocation_list" not in _render(monkeypatch, tmp_path, "")["transport"]["link"]["tls"]


def test_a_fetched_crl_file_is_loaded_by_the_router(monkeypatch, tmp_path):
    tls = _render(monkeypatch, tmp_path, "-----BEGIN X509 CRL-----\n")["transport"]["link"]["tls"]
    assert tls["revocation_list"] == "/etc/zenoh/tls/crl.pem"     # the router's mount of ${POD_STATE_DIR}/zenoh/tls


def test_the_plaintext_profile_never_gets_one(monkeypatch, tmp_path):
    assert "revocation_list" not in _render(monkeypatch, tmp_path, "x", profile="plaintext")["transport"]["link"]["tls"]


def _print(tmp_path, **env) -> subprocess.CompletedProcess:
    base = dict(PATH="/usr/bin:/bin", HOME=str(tmp_path), POD_STATE_DIR=str(tmp_path / "state"), EFDI_SYSTEMD_DIR=str(tmp_path / "sd"))
    return subprocess.run([str(SCRIPT), "--print"], env=dict(base, **env), capture_output=True, text=True)


def test_timer_fetches_every_hour_and_restarts_only_the_gateway_router(tmp_path):
    out = _print(tmp_path, EFDI_CRL_MIRRORS="http://pki4.example.org http://192.0.2.80", EFDI_CRL_CAS="root:My-Root-CA ca8 ca9").stdout
    exec_line = next(l for l in out.splitlines() if l.startswith("ExecStart="))
    assert exec_line.startswith(f"ExecStart={ROOT}/scripts/pki/efdi-crl-fetch {tmp_path}/state/zenoh/tls/crl.pem ")
    assert "'^efdi-pod-zenoh-router$$'" in exec_line                 # $$: systemd would expand a single $
    assert "'root:My-Root-CA ca8 ca9'" in exec_line and exec_line.endswith(" http://pki4.example.org http://192.0.2.80")
    assert "OnUnitActiveSec=1h" in out and "OnBootSec=2min" in out


def _install(tmp_path, settings, unit=""):
    """The installer in a copy of what it reads, with stand-ins for systemd, docker and sudo. Returns its answer, compose/.env and the unit it wrote."""
    repo, tools, units = tmp_path / "repo", tmp_path / "bin", tmp_path / "units"
    for name in ("scripts/install-crl-fetch.sh", "scripts/_env.sh", "scripts/pki/efdi-crl-fetch", "compose/docker-compose.yml", "compose/crl-cas.default"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        if (ROOT / name).exists():
            shutil.copy(ROOT / name, repo / name)
    for folder in (tools, units):
        folder.mkdir(exist_ok=True)
    (repo / "compose/.env").write_text(settings)
    (units / "efdi-crl-fetch.service").write_text(unit)
    for name, does in (("systemctl", ":"), ("docker", ":"), ("sudo", 'exec "$@"')):
        (tools / name).write_text(f"#!/bin/sh\n{does}\n")
        (tools / name).chmod(0o755)
    (tmp_path / "root.pem").write_text("x")
    done = subprocess.run(["bash", str(repo / "scripts/install-crl-fetch.sh")], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                          env={"PATH": f"{tools}:/usr/bin:/bin", "EFDI_SYSTEMD_DIR": str(units), "EFDI_CRL_ROOT": str(tmp_path / "root.pem"),
                               "POD_STATE_DIR": str(tmp_path / "state")})
    return done, (repo / "compose/.env").read_text(), (units / "efdi-crl-fetch.service").read_text()


def test_the_repository_names_no_cas_of_a_site(tmp_path):
    done, _, unit = _install(tmp_path, "EFDI_CRL_MIRRORS=http://192.0.2.80\n")
    assert done.returncode == 2 and "EFDI_CRL_CAS" in done.stderr and unit == ""


def test_an_installed_check_that_had_the_old_list_keeps_it(tmp_path):
    """The list was a file in this repository. The gateway that used it has it in its unit: it goes to compose/.env, and the check does not change."""
    exec_line = "ExecStart={0}/repo/scripts/pki/efdi-crl-fetch {0}/state/zenoh/tls/crl.pem {0}/root.pem '^efdi-pod-zenoh-router$$' '{1}' http://192.0.2.80".format(
        tmp_path, "root:EFDI-Root-CA ca2 ca3 ca4")
    for settings in ("EFDI_CRL_MIRRORS=http://192.0.2.80\n", None):
        done, after, unit = _install(tmp_path, settings or after, f"[Service]\n{exec_line}\n")
        assert done.returncode == 0, done.stderr
        assert exec_line in unit.splitlines()
        assert after.count("EFDI_CRL_CAS=root:EFDI-Root-CA ca2 ca3 ca4\n") == 1


def test_not_configured_installs_nothing(tmp_path):
    r = _print(tmp_path, EFDI_CRL_MIRRORS="")
    assert r.returncode == 0 and "not set" in r.stdout and "ExecStart" not in r.stdout


def test_a_bad_mirror_or_ca_name_is_refused(tmp_path):
    assert _print(tmp_path, EFDI_CRL_MIRRORS="http://pki.example.org;reboot", EFDI_CRL_CAS="ca9").returncode == 2
    assert _print(tmp_path, EFDI_CRL_MIRRORS="http://pki.example.org", EFDI_CRL_CAS="ca2 $(id)").returncode == 2


def test_the_fetch_script_is_the_routers_copy():
    for repo in ("EFDI-RouterIN", "EFDI-RouterOUT"):
        twin = ROOT.parent / repo / "files" / "efdi-crl-fetch"
        if twin.exists():
            assert twin.read_bytes() == (ROOT / "scripts" / "pki" / "efdi-crl-fetch").read_bytes(), repo


def _pki(tmp_path):
    """A root, a node CA `ca9` under it, and a writer of that CA's CRLs with chosen dates (DER, as the pkiN hosts serve them)."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    now = datetime.datetime.now(datetime.timezone.utc)

    def cert(name, key, issuer_name, issuer_key):
        return (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])).issuer_name(issuer_name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
                .not_valid_after(now + datetime.timedelta(days=30)).add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
                .sign(issuer_key, hashes.SHA256()))
    root_key, ca_key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "root")])
    root = cert("root", root_key, root_name, root_key)
    ca = cert("ca9", ca_key, root_name, root_key)
    (tmp_path / "root.pem").write_bytes(root.public_bytes(serialization.Encoding.PEM))

    def mirror(name, last_hours_ago, next_hours, serials):
        d = tmp_path / name
        (d / "certs").mkdir(parents=True, exist_ok=True)
        (d / "crl").mkdir(exist_ok=True)
        (d / "certs" / "ca9.crt").write_bytes(ca.public_bytes(serialization.Encoding.DER))
        b = (x509.CertificateRevocationListBuilder().issuer_name(ca.subject).last_update(now - datetime.timedelta(hours=last_hours_ago))
             .next_update(now + datetime.timedelta(hours=next_hours)))
        for serial in serials:
            b = b.add_revoked_certificate(x509.RevokedCertificateBuilder().serial_number(serial).revocation_date(now).build())
        (d / "crl" / "ca9.crl").write_bytes(b.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.DER))
        return "file://%s" % d
    return mirror


def _fetch(tmp_path, *mirrors):
    env = dict(os.environ, EFDI_CRL_STATE=str(tmp_path / "state"))
    return subprocess.run(["sh", str(ROOT / "scripts" / "pki" / "efdi-crl-fetch"), str(tmp_path / "crl.pem"), str(tmp_path / "root.pem"),
                           "^no-such-router$", "ca9", *mirrors], env=env, capture_output=True, text=True)


def _serials(tmp_path):
    out = subprocess.run(["openssl", "crl", "-in", str(tmp_path / "crl.pem"), "-noout", "-text"], capture_output=True, text=True).stdout
    return out.count("Serial Number:")


def test_the_newest_crl_of_all_mirrors_wins_and_an_older_one_never_replaces_it(tmp_path):
    mirror = _pki(tmp_path)
    stuck = mirror("stuck", 30, 2, [])                  # an old CRL from before the revocation (a stuck mirror, or a replay)
    fresh = mirror("fresh", 1, 24, [1001])
    assert _fetch(tmp_path, stuck, fresh).returncode == 0
    assert _serials(tmp_path) == 1                      # the first mirror answered, but the newer CRL won
    result = _fetch(tmp_path, stuck)                    # later only the stuck mirror answers
    assert result.returncode == 0 and "older than the kept one" in result.stderr
    assert _serials(tmp_path) == 1                      # the revoked serial is still refused


def test_a_crl_past_its_next_update_fails_the_unit(tmp_path):
    mirror = _pki(tmp_path)
    result = _fetch(tmp_path, mirror("late", 48, -1, [7]))
    assert result.returncode == 3 and "past its nextUpdate" in result.stderr
    assert _serials(tmp_path) == 1                      # still written: the last CRL known is better than none
