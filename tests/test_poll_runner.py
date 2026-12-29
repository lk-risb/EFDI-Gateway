"""The shared polling loop: a failed fetch never retracts, backoff grows and resets, a successful fetch retracts what vanished."""

import pathlib
import sys

for _p in ("compose", "compose/control"):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / _p))
from protocols.vendors.random.poll_runner import PollBridge  # noqa: E402


def make(results):
    puts, retracts = [], []
    it = iter(results)
    bridge = PollBridge("t", object(), lambda: next(it), lambda s, p, t: puts.append(t["id"]),
                        lambda s, uid, p, t, now: retracts.append(uid), interval_s=30, max_backoff_s=300)
    return bridge, puts, retracts


def item(i):
    return str(i), ("p", {"id": i})


def test_failed_fetch_keeps_everything_and_backs_off():
    b, puts, retracts = make([dict([item(1), item(2)]), None, None, dict([item(1)])])
    assert b.step(0) == 30
    assert b.step(1) == 60          # failure 1
    assert b.step(2) == 120         # failure 2, doubling
    assert retracts == []           # nothing retracted by a failed fetch
    assert b.step(3) == 30          # success resets the wait
    assert retracts == ["2"]        # and only now is the vanished item retracted


def test_backoff_is_capped_and_an_exception_counts_as_a_failure():
    def boom():
        raise RuntimeError("x")
    b = PollBridge("t", object(), boom, None, None, interval_s=30, max_backoff_s=300)
    waits = [b.step(i) for i in range(8)]
    assert waits[-1] == 300 and b.failures == 8


def test_an_empty_but_successful_fetch_does_retract():
    b, _, retracts = make([dict([item(1)]), {}])
    b.step(0)
    b.step(1)
    assert retracts == ["1"]
