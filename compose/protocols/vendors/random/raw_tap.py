"""Publish the bytes a polling bridge fetched, unchanged, under ``<root>/raw/<source>/<name>``.

Native sensor frames already travel as raw; an HTTP-polled feed otherwise loses its original
response once it is converted. A body is sent when it differs from the last one for that name, or
after ``KEEPALIVE_S`` so a late subscriber and the archive still see a quiet feed. Only for feeds
that carry nothing private (the radar site rule: never tap a radar). A failed put never breaks the poll.
"""

import hashlib
import re
import time

import zenoh

KEEPALIVE_S = 300
MAX_BYTES = 10_000_000


class RawTap:
    def __init__(self, session, root: str, source: str, keepalive_s: float = KEEPALIVE_S):
        self._session = session
        self._base = "{}/raw/{}".format(root.strip("/"), source)
        self._keepalive = keepalive_s
        self._last: dict = {}                       # name -> (digest, time sent)

    def put(self, name: str, body: bytes) -> bool:
        if not body or len(body) > MAX_BYTES:
            return False
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "feed"
        digest, now = hashlib.sha256(body).digest(), time.time()
        sent = self._last.get(name)
        if sent and sent[0] == digest and now - sent[1] < self._keepalive:
            return False
        try:
            self._session.put("{}/{}".format(self._base, name), body, encoding=zenoh.Encoding.APPLICATION_JSON)
        except Exception as exc:                    # the poll must go on
            print("raw tap {} failed: {}".format(name, exc), flush=True)
            return False
        self._last[name] = (digest, now)
        return True
