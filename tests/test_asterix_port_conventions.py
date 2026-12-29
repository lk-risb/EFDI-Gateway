"""Regression checks for the EFDI ASTERIX listener-port convention."""

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    "10": 50010,
    "20": 50020,
    "21": 50021,
    "34": 50034,
    "48": 50048,
    "62": 50062,
}


class AsterixPortConventionTests(unittest.TestCase):
    def test_example_environment_has_no_dedicated_category_ports(self):
        """The edge routers receive the radar's UDP (the gateway no longer has a UDP dump service) — .env.example must not pre-configure
        per-category dedicated listener ports as if that were the default."""
        text = (ROOT / "compose" / ".env.example").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?m)^UDP_INGRESS_")
        self.assertRegex(text, r"(?m)^ASTERIX_CATEGORIES=34,48\s")
        for category in EXPECTED:
            self.assertNotRegex(text, rf"(?m)^CAT{category}_PORT=")

    def test_protocol_defaults_match_the_environment_contract(self):
        """The listener port of a category is CAT<N>_PORT, default 50000 + N: the route file says so (cat.py itself reads no environment)."""
        import json
        document = json.loads((ROOT / "transformer" / "protocols" / "vendors" / "asterix" / "cat.route.json").read_text(encoding="utf-8"))
        self.assertEqual(document["defaults"]["sources"]["udp_listen"]["port_env"], "CAT<N>_PORT")
        ports = {route["vars"]["N"]: int(route["vars"]["PORT"]) for route in document["routes"]}
        for category, port in EXPECTED.items():
            self.assertEqual(ports[category], port, msg=f"CAT-{category} protocol default drifted")


if __name__ == "__main__":
    unittest.main()
