"""Two gateways talk over TLS: a console shows a certificate of its own CA, so the asker learns that CA from an answer signed by the member.
The settings (they hold password hashes) go only over a connection checked against that CA."""
import datetime
import http.server
import ipaddress
import json
import ssl
import sys
import threading
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gateway_sync import MEMBERS, gs, members_world  # noqa: E402, F401

from api import deploy_credentials, edge_control  # noqa: E402
from api.signed_command import CommandError, sign  # noqa: E402


def console_ca(name="Console CA"):
    """A console's own CA and its certificate for 127.0.0.1, as Caddy makes them: (CA PEM, certificate and key PEM)."""
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])

    def builder(public_key, who):
        return (x509.CertificateBuilder().subject_name(who).issuer_name(subject).public_key(public_key).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(hours=1)).not_valid_after(now + datetime.timedelta(hours=1))
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False))
    usage = x509.KeyUsage(False, False, False, False, False, True, True, False, False)
    ca = (builder(ca_key.public_key(), subject).add_extension(x509.BasicConstraints(True, None), critical=True)
          .add_extension(usage, critical=True).sign(ca_key, hashes.SHA256()))
    leaf = (builder(key.public_key(), x509.Name([])).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=True)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    return ca.public_bytes(pem).decode(), leaf.public_bytes(pem) + key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


@pytest.fixture
def consoles(members_world, monkeypatch, tmp_path):  # noqa: F811
    """This gateway is gw-a; `start` runs the console of a member on 127.0.0.1 and notes the actions it is asked for."""
    root, keys, now = members_world
    monkeypatch.setattr(deploy_credentials, "_ca_root", lambda: root)
    monkeypatch.setattr(edge_control, "_identity", lambda: keys["gw-a"])
    monkeypatch.setattr(gs, "my_name", lambda: "gw-a")
    monkeypatch.setattr(gs, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(gs, "_CONSOLE_CA", {}, raising=False)
    servers = []

    def start(shows, tells, signer="gw-b"):
        """`shows`: its TLS certificate; `tells`: the CA it names in its answer; `signer`: who signs its answers."""
        asked = []

        class Console(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                action = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["payload"]["action"]
                asked.append(action)
                body = {"pem": tells} if action == "console-ca" else {"version": 7}
                answer = json.dumps(sign({"action": action, "target": "gw-a", "issued_at": now, "counter": gs._counter(), **body}, *keys[signer])).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_):
                pass
        file = tmp_path / f"console{len(servers)}.pem"
        file.write_bytes(shows)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(file)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Console)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return {"name": "gw-b", "url": f"https://127.0.0.1:{server.server_port}"}, asked
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def test_a_console_with_its_own_ca_is_reached_and_its_ca_is_asked_only_once(consoles):
    ca, certificate = console_ca()
    member, asked = consoles(certificate, ca)
    assert gs.ask(member, {"action": "sync"})["version"] == 7
    assert gs.ask(member, {"action": "sync"})["version"] == 7
    assert asked == ["console-ca", "sync", "sync"]


def test_a_console_that_made_a_new_ca_is_reached_again(consoles):
    (old_ca, old), (new_ca, new) = console_ca(), console_ca()
    member, _ = consoles(old, old_ca)
    gs.ask(member, {"action": "sync"})
    member, asked = consoles(new, new_ca)
    assert gs.ask(member, {"action": "sync"})["version"] == 7 and asked == ["console-ca", "sync"]


def test_someone_in_the_middle_never_gets_a_request_for_the_settings(consoles):
    member_ca, _ = console_ca()
    _, middle = console_ca("Somebody else")
    member, asked = consoles(middle, member_ca)            # passes on the member's true signed answer, but shows a certificate of its own
    with pytest.raises(urllib.error.URLError, match="CERTIFICATE_VERIFY_FAILED"):
        gs.ask(member, {"action": "sync"})
    assert asked == ["console-ca"]


def test_a_ca_that_the_member_did_not_sign_is_not_taken(consoles):
    ca, certificate = console_ca("Somebody else")
    member, asked = consoles(certificate, ca, signer="forged")
    with pytest.raises(CommandError):
        gs.ask(member, {"action": "sync"})
    assert asked == ["console-ca"] and not gs._CONSOLE_CA


def test_only_a_member_may_ask_for_the_console_ca(members_world):  # noqa: F811
    root, keys, now = members_world

    def request(signer, counter):
        return sign({"action": "console-ca", "target": "gw-a", "issued_at": now, "counter": counter}, *keys[signer])
    assert gs.authorize_member(request("gw-b", 1), MEMBERS, "gw-a", root, now=now)[1]["action"] == "console-ca"
    with pytest.raises(CommandError, match="not a member"):
        gs.authorize_member(request("outsider", 2), MEMBERS, "gw-a", root, now=now)


@pytest.fixture
def ours(monkeypatch, members_world):  # noqa: F811
    """A certificate for the console's page from the CA of the gateways (/etc/efdi/console)."""
    ca, certificate = console_ca("Our Root")
    monkeypatch.setattr(deploy_credentials, "_ca_root", lambda: (members_world[0] + ca.encode()).rstrip())      # a file without a last line end
    return certificate


def test_a_console_with_a_certificate_of_the_common_ca_is_reached_without_a_question(consoles, ours):
    member, asked = consoles(ours, "")
    assert gs.ask(member, {"action": "sync"})["version"] == 7 and asked == ["sync"]


def test_a_console_is_reached_when_it_changes_to_the_common_ca_and_back(consoles, ours):
    """One gateway after the other gets its certificate, and a gateway keeps the CA that it learned until it restarts."""
    ca, certificate = console_ca()
    for shows, questions in ((certificate, ["console-ca", "sync"]), (ours, ["sync"]), (certificate, ["sync"])):
        member, asked = consoles(shows, ca)
        assert gs.ask(member, {"action": "sync"})["version"] == 7 and asked == questions
