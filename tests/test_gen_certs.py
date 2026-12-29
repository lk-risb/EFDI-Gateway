"""scripts/gen-certs.sh: the certificate names the machine, so a client can check the router's name; the CA key stays apart."""
import socket
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _gen(bundle, *args):
    subprocess.run(["bash", str(ROOT / "scripts/gen-certs.sh"), *args], env={"PATH": "/usr/bin:/bin", "BUNDLE_DIR": str(bundle)}, capture_output=True, text=True, check=True)


def _verify(bundle, *check):
    identity = bundle / "identity"
    return subprocess.run(["openssl", "verify", "-CAfile", str(identity / "efdi-ca-root.pem"), *check, str(identity / "gateway9-cert.pem")], capture_output=True).returncode


def test_certificate_names_this_machine_and_what_the_caller_gives(tmp_path):
    _gen(tmp_path, "gateway9", "192.0.2.7", "gw.example.org", "2001:db8::7")
    for check in (["-verify_hostname", "localhost"], ["-verify_ip", "127.0.0.1"], ["-verify_hostname", socket.gethostname()], ["-verify_ip", "192.0.2.7"],
                  ["-verify_hostname", "gw.example.org"], ["-verify_ip", "2001:db8::7"]):
        assert _verify(tmp_path, *check) == 0, check
    assert _verify(tmp_path, "-verify_hostname", "other.example.org") != 0
    assert (tmp_path / "ca" / "efdi-ca-root-key.pem").is_file() and not (tmp_path / "identity" / "efdi-ca-root-key.pem").exists()


def test_a_key_in_the_old_place_is_moved_and_the_ca_stays(tmp_path):
    _gen(tmp_path, "gateway9")
    (tmp_path / "ca" / "efdi-ca-root-key.pem").rename(tmp_path / "identity" / "efdi-ca-root-key.pem")
    ca = (tmp_path / "identity" / "efdi-ca-root.pem").read_text()
    _gen(tmp_path, "gateway9")
    assert (tmp_path / "identity" / "efdi-ca-root.pem").read_text() == ca and not (tmp_path / "identity" / "efdi-ca-root-key.pem").exists()
