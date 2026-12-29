"""admin_control._is_secret judges whole words of a setting name, so a name that only contains PASS or KEY inside a word is shown as plain text."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "compose" / "control"))
import admin_control  # noqa: E402


def test_secret_names_are_judged_by_whole_words():
    for key in ("SITAWARE_PASS", "MQTT_PASS", "TAK_KEY", "EFDI_ROUTER_CA_KEY_PATH", "ZENOH_ADMIN_SECRET_KEY", "NTFY_TOKEN", "X_PASSWORD", "BACKUP_PASSPHRASE"):
        assert admin_control._is_secret(key), key
    for key in ("CAT34_RADAR_PASSIVE", "RELAY_KEYS", "CAT21_PORT", "TAK_HOST", "KEYBOARD_LAYOUT", "SITAWARE_PASSTHROUGH"):
        assert not admin_control._is_secret(key), key
