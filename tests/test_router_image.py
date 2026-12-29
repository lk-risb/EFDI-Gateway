"""The router image (compose/zenoh-router): the TLS libraries it is built with carry the published fixes, together with the zenoh change that
makes those versions safe, and every repository ships the same image."""
import filecmp
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "compose" / "zenoh-router"
# First releases with the fixes: RUSTSEC-2026-0349 (an attacker turns off the post-quantum key exchange of later connections) and -0382.
FIXED = {"rustls": (0, 23, 46), "rustls-webpki": (0, 103, 16)}
COPIES = ("EFDI-Edge/compose/zenoh-router", "EFDI-RouterIN/docker/zenoh", "EFDI-RouterOUT/docker/zenoh", "EFDI-Allies/zenoh-router")


@pytest.mark.parametrize("crate", FIXED)
def test_the_lock_file_names_a_release_with_the_fix(crate):
    lock = (IMAGE / "patches" / "zenohd-pq-1.10.2-Cargo.lock.patch").read_text()
    found = re.search(rf'^[ +]name = "{crate}"\n(?:-.*\n)*\+version = "([0-9.]+)"', lock, re.M)
    assert found, f"the lock file patch leaves {crate} at the release zenoh 1.10.2 came with"
    assert tuple(map(int, found.group(1).split("."))) >= FIXED[crate]


def test_the_build_refuses_these_releases_without_the_split_tls_stream():
    """zenoh 1.10.2 reads and writes one TLS connection at the same time; from rustls 0.23.46 on ordinary traffic then crashes the router (#2910)."""
    split = (IMAGE / "patches" / "upstream-2910-tls-stream-mutex-1.10.2.patch").read_text()
    assert "+    writer: AsyncMutex<WriteHalf<TlsStream<TcpStream>>>," in split
    build = (IMAGE / "Dockerfile").read_text()
    assert re.search(r"^RUN .*grep -q 'WriteHalf<TlsStream' .*zenoh-link-tls/src/unicast\.rs", build, re.M)


def test_the_build_closes_a_link_whose_dial_ran_out_of_time():
    """Without upstream #2829 a dial that ends in the wrong millisecond leaves a link that nobody reads, and every new dial is refused."""
    fix = (IMAGE / "patches" / "upstream-2829-cancelled-open-1.10.2.patch").read_text()
    assert fix.count("+        let cancel_guard = CloseIfCancelled::arm(") == 2      # a new transport, and a new link of an existing one


def test_the_build_replies_to_an_admin_query_without_the_lock():
    """Without upstream #2619 the console's query for the links can stop the router for good."""
    fix = (IMAGE / "patches" / "upstream-2619-adminspace-reply-lock-1.10.2.patch").read_text()
    assert "+    let to_reply: Vec<_> = {" in fix and "-    let rtables = zread!(tables.tables);" in fix


def test_every_repository_builds_the_same_image():
    names = ["Dockerfile", *(f"patches/{p.name}" for p in (IMAGE / "patches").iterdir())]
    for copy in COPIES:
        other = ROOT.parent / copy
        if (ROOT.parent / copy.split("/")[0]).is_dir():
            assert filecmp.cmpfiles(IMAGE, other, names, shallow=False)[1:] == ([], []), copy
            assert len(list((other / "patches").iterdir())) == len(names) - 1, copy
