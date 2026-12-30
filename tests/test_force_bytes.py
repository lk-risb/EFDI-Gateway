"""The exact bytes nffi_layer and ffi_layer send, as hashes, for a table of TAK users under every setting that changes them. A change that
is meant to change nothing must leave every one as it is. The hashes were taken from the layers of v0.4.1; run this file as a
script to print the present ones."""

import hashlib
import importlib
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
for sub in ("compose", "compose/control", "compose/generated", "compose/generated/protocols"):
    sys.path.insert(0, str(ROOT / sub))

NOW = 1791885330.25
USER = {"uid": "ANDROID-7e82", "callsign": "Alpha (1)", "lat_deg": 54.76, "lon_deg": 25.26, "alt_m": 120.0, "heading_deg": 370, "speed_ms": 10,
        "cot_type": "a-f-G-U-C", "tak_role": "Medic", "tak_team": "Cyan", "tak_platform": "ATAK-CIV", "cot_time_epoch_s": 1791885326.0}
LONG = "x" * 45                                              # "EMERGENCY " + 45 + " Red " is 60 characters: the cut falls on a space
CHANGES = {
    "moving": {}, "standing": {"speed_ms": 0.0}, "bare": {"speed_ms": None, "heading_deg": None, "alt_m": None},
    "air": {"cot_type": "a-f-A-C-F"}, "sea": {"cot_type": "a-f-S-X"}, "infantry": {"cot_type": "a-f-G-U-C-I", "tak_role": None},
    "hq": {"tak_role": "HQ"}, "no-callsign": {"callsign": None}, "no-role": {"tak_role": None}, "no-team": {"tak_team": None},
    "device-only": {"tak_role": None, "tak_team": None}, "emergency": {"emergency_str": "911 Alert"},
    "emergency-no-team": {"emergency_str": "911 Alert", "tak_team": None}, "emergency-no-role": {"emergency_str": "911 Alert", "tak_role": None},
    "emergency-alone": {"emergency_str": "911 Alert", "tak_role": None, "tak_team": None},
    "emergency-cut": {"emergency_str": LONG, "tak_team": "Red"}, "long-team": {"tak_team": " " + "Very Long Team " * 5},
    "odd": {"callsign": "<x>&'\"\u0105\u010d\x00" * 4, "uid": "A'B<>&\u0119", "tak_team": "<&>"},
    "south-west": {"lat_deg": -54.9999999, "lon_deg": -25.9999999}, "text-numbers": {"lat_deg": "54.5", "lon_deg": "25.5"},
    "record-time": {"cot_time_epoch_s": None, "_ts": 1791885000.0}, "no-time": {"cot_time_epoch_s": 1e300},
    "wrap": {"heading_deg": -10, "speed_ms": -3}, "no-position": {"lat_deg": None}, "zero": {"lat_deg": 0.0, "lon_deg": 0.0},
    "marker": {"tak_platform": None, "tak_role": None, "tak_team": None}, "nan": {"lat_deg": float("nan")},
}
RECORDS = {name: dict(USER, **change) for name, change in CHANGES.items()}
SETTINGS = {
    "default": {}, "country": {"NFFI_COUNTRY": " ltu "}, "two-letter-country": {"NFFI_COUNTRY": "lt"}, "blank-country": {"NFFI_COUNTRY": " "},
    "1.4": {"NFFI_LAYER_VERSION": "1.4"}, "2.0": {"NFFI_LAYER_VERSION": "2.0"},
    "header": {"NFFI_LAYER_HEADER_SYSTEM": "7", "NFFI_LAYER_HEADER_SUBSYSTEM": "9", "NFFI_LAYER_HEADER_COUNTRY": "440"},
    "xml": {"NFFI_LAYER_FRAMING": "xml"}, "nodecl": {"NFFI_LAYER_FRAMING": "nodecl"}, "length": {"NFFI_LAYER_FRAMING": "length"},
    "nul": {"NFFI_LAYER_FRAMING": "nul"}, "unknown-framing": {"NFFI_LAYER_FRAMING": "other"},
    "app6d": {"FFI_LAYER_SYMBOL_STANDARD": "APP-6(D)"}, "app6d-lower": {"FFI_LAYER_SYMBOL_STANDARD": "app-6(d) <x>"},
}


def layers(monkeypatch, settings: dict):
    """nffi_layer and ffi_layer as a process with these settings imports them; the modules of the other tests come back afterwards."""
    import layers.vendors.sitaware as package
    for name in ("NFFI_COUNTRY", "NFFI_LAYER_VERSION", "NFFI_LAYER_FRAMING", "NFFI_LAYER_HEADER_SYSTEM", "NFFI_LAYER_HEADER_SUBSYSTEM",
                 "NFFI_LAYER_HEADER_COUNTRY", "FFI_LAYER_SYMBOL_STANDARD"):
        monkeypatch.delenv(name, raising=False)
    for name, value in dict(settings, PARTNER_NAMESPACE="xx/org/gateway1").items():
        monkeypatch.setenv(name, value)
    for name in ("nffi_layer", "ffi_layer"):
        monkeypatch.setitem(sys.modules, "layers.vendors.sitaware." + name, None)
        del sys.modules["layers.vendors.sitaware." + name]
        monkeypatch.setattr(package, name, None, raising=False)
        delattr(package, name)
    return [importlib.import_module("layers.vendors.sitaware." + name) for name in ("nffi_layer", "ffi_layer")]


def digest(data):
    return "none" if data is None else hashlib.sha256(data).hexdigest()[:20]


def messages(monkeypatch) -> dict:
    monkeypatch.setattr("time.time", lambda: NOW)
    found = {}
    for setting, env in SETTINGS.items():
        nffi, ffi = layers(monkeypatch, env)
        for kind, module in (("nffi", nffi), ("ffi", ffi)):
            built = {name: module.track_message(record, NOW) for name, record in RECORDS.items()}
            if setting == "default":
                found.update(("{} {}".format(kind, name), digest(data)) for name, data in built.items())
                found["{} without a clock".format(kind)] = digest(module.track_message(RECORDS["no-time"]))
            found["{} with {}".format(kind, setting)] = digest(b"".join(data or b"-" for data in built.values()))
    return found


EXPECTED = {
    "nffi moving": "3735b210e43473c1957c",
    "nffi standing": "b33f38eda1b8e1baf521",
    "nffi bare": "6c4c4922677b77bd32ba",
    "nffi air": "1bd1f6b54761719c87b4",
    "nffi sea": "7deb008bde2f369ccb72",
    "nffi infantry": "bc09d18b910460400b56",
    "nffi hq": "f002788104efebf2bdb0",
    "nffi no-callsign": "73c0d3f171bc62755223",
    "nffi no-role": "bc09d18b910460400b56",
    "nffi no-team": "6271b17c5ef500861875",
    "nffi device-only": "7fbd80b337988e6faf3e",
    "nffi emergency": "fd2d2fff98b3877e1c63",
    "nffi emergency-no-team": "34eb42e3d42581ed9c08",
    "nffi emergency-no-role": "cf7691e567f3951a7131",
    "nffi emergency-alone": "1c290d1c1d98b27f508e",
    "nffi emergency-cut": "324ac52c5d15372e171d",
    "nffi long-team": "53befe468f8b26e289ae",
    "nffi odd": "3a6e71109c37a484d630",
    "nffi south-west": "f6b8bfb477e35fbe3261",
    "nffi text-numbers": "9578d92bb2e1da4858b2",
    "nffi record-time": "627e3db70978fae6b08e",
    "nffi no-time": "773661b38daeee116259",
    "nffi wrap": "1ba9e9268bc6dac2bc79",
    "nffi no-position": "none",
    "nffi zero": "none",
    "nffi marker": "none",
    "nffi nan": "none",
    "nffi without a clock": "773661b38daeee116259",
    "nffi with default": "1c01a641b4147f4c1e91",
    "ffi moving": "648e20942f99c8b8fb0e",
    "ffi standing": "648e20942f99c8b8fb0e",
    "ffi bare": "648e20942f99c8b8fb0e",
    "ffi air": "f82a79d97ef7f0c97cff",
    "ffi sea": "5902448eb532d41361ac",
    "ffi infantry": "671a11a0d887b7c752d3",
    "ffi hq": "fe05fd0e80a3087732fe",
    "ffi no-callsign": "cd9eecae637c1500d506",
    "ffi no-role": "671a11a0d887b7c752d3",
    "ffi no-team": "648e20942f99c8b8fb0e",
    "ffi device-only": "671a11a0d887b7c752d3",
    "ffi emergency": "648e20942f99c8b8fb0e",
    "ffi emergency-no-team": "648e20942f99c8b8fb0e",
    "ffi emergency-no-role": "671a11a0d887b7c752d3",
    "ffi emergency-alone": "671a11a0d887b7c752d3",
    "ffi emergency-cut": "648e20942f99c8b8fb0e",
    "ffi long-team": "648e20942f99c8b8fb0e",
    "ffi odd": "9d9ed5de45c5803aef38",
    "ffi south-west": "9f050266c632a7aee990",
    "ffi text-numbers": "b40dea28566790c60d21",
    "ffi record-time": "81eea43428ff042a6ae9",
    "ffi no-time": "59a5385704a9b01257d4",
    "ffi wrap": "648e20942f99c8b8fb0e",
    "ffi no-position": "none",
    "ffi zero": "none",
    "ffi marker": "none",
    "ffi nan": "none",
    "ffi without a clock": "59a5385704a9b01257d4",
    "ffi with default": "f746e9bd850fbd9f603b",
    "nffi with country": "67799bf43fd03d54f5b3",
    "ffi with country": "8fef2c425301ac8ad870",
    "nffi with two-letter-country": "f91c8da22263918f8cd9",
    "ffi with two-letter-country": "f115f9a2801300194ad2",
    "nffi with blank-country": "f91c8da22263918f8cd9",
    "ffi with blank-country": "e4fd3768778e410e1759",
    "nffi with 1.4": "06d62def57c54bc0b7cd",
    "ffi with 1.4": "f746e9bd850fbd9f603b",
    "nffi with 2.0": "1c01a641b4147f4c1e91",
    "ffi with 2.0": "f746e9bd850fbd9f603b",
    "nffi with header": "d5896eebf02227482c47",
    "ffi with header": "9d6f313d94aa099f3951",
    "nffi with xml": "fd55716c8db97ff7dfd1",
    "ffi with xml": "f746e9bd850fbd9f603b",
    "nffi with nodecl": "f17f797be6b3285d1cf1",
    "ffi with nodecl": "f746e9bd850fbd9f603b",
    "nffi with length": "19b113bc6fea110869b2",
    "ffi with length": "f746e9bd850fbd9f603b",
    "nffi with nul": "fbbee1afa95734a3abce",
    "ffi with nul": "f746e9bd850fbd9f603b",
    "nffi with unknown-framing": "fd55716c8db97ff7dfd1",
    "ffi with unknown-framing": "f746e9bd850fbd9f603b",
    "nffi with app6d": "1c01a641b4147f4c1e91",
    "ffi with app6d": "ecced3fe72c8437e5f92",
    "nffi with app6d-lower": "1c01a641b4147f4c1e91",
    "ffi with app6d-lower": "b6f9e04f6e730fc4366d",
}


def test_every_message_of_the_layers_is_byte_for_byte_as_before(monkeypatch):
    assert messages(monkeypatch) == EXPECTED


if __name__ == "__main__":
    with pytest.MonkeyPatch.context() as patch:
        print("EXPECTED = {\n" + "".join('    "{}": "{}",\n'.format(*row) for row in messages(patch).items()) + "}")
