# SPDX-License-Identifier: GPL-3.0-or-later
"""The guided installer's pure parts and its iwd client, without a display."""

from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import installation_run as run  # noqa: E402

try:
    import installation_wizard as wizard
except (ImportError, ValueError):  # GTK 4 missing: the wizard cannot load here.
    wizard = None


class Reply:
    def __init__(self, *values):
        self.values = values

    def unpack(self):
        return self.values


class FakeError(Exception):
    pass


def fake_wifi(objects, ordered, storage=None, fail_connect=False):
    wifi = object.__new__(run.Wifi)
    wifi.storage = Path(storage or "/nonexistent")
    wifi.GLib = type("GLib", (), {"Error": FakeError})
    wifi.known_wait = 0
    wifi.pending = None
    wifi.agent = False
    wifi.exported = False
    calls = []

    def call(path, interface, method, args=None, timeout=15000):
        calls.append((path, interface, method))
        if method == "GetOrderedNetworks":
            return Reply(ordered)
        if method == "Connect" and fail_connect:
            raise FakeError("wrong passphrase")
        return Reply()

    wifi._call = call
    wifi._objects = lambda: objects
    return wifi, calls


STATION = "/net/connman/iwd/0/4"
OBJECTS = {
    "/net/connman/iwd/0": {run.Wifi.ADAPTER: {"Powered": True}},
    STATION: {run.Wifi.DEVICE: {"Powered": True}, run.Wifi.STATION: {"Scanning": False}},
    f"{STATION}/a": {run.Wifi.NETWORK: {"Name": "Casa", "Type": "psk", "Connected": True}},
    f"{STATION}/b": {run.Wifi.NETWORK: {"Name": "Ospiti", "Type": "open", "Connected": False}},
    f"{STATION}/c": {run.Wifi.NETWORK: {"Name": "Casa", "Type": "psk", "Connected": False}},
}


class Wifi(unittest.TestCase):
    def test_state_lists_every_named_network_once_strongest_first(self):
        wifi, _ = fake_wifi(OBJECTS, [(f"{STATION}/a", -4800), (f"{STATION}/b", -7100), (f"{STATION}/c", -8000)])
        state = wifi.state()
        self.assertTrue(state["adapter"] and state["powered"])
        self.assertEqual(state["connected"], "Casa")
        self.assertEqual([(n["name"], n["type"], n["dbm"]) for n in state["networks"]],
                         [("Casa", "psk", -48.0), ("Ospiti", "open", -71.0)])

    def test_state_without_a_station_reports_the_adapter(self):
        objects = {"/net/connman/iwd/0": {run.Wifi.ADAPTER: {"Powered": False}}}
        wifi, calls = fake_wifi(objects, [])
        state = wifi.state()
        self.assertEqual((state["adapter"], state["powered"], state["networks"]), (True, False, []))
        self.assertEqual(calls, [])
        wifi, _ = fake_wifi({}, [])
        self.assertFalse(wifi.state()["adapter"])

    def test_wrong_passphrase_leaves_no_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            network = {"path": f"{STATION}/a", "name": "Casa", "type": "psk", "known": False}
            wifi, _ = fake_wifi(OBJECTS, [], storage=temp, fail_connect=True)
            with self.assertRaises(FakeError):
                wifi.connect(network, "sbagliata")
            self.assertEqual(list(Path(temp).iterdir()), [])
            wifi, calls = fake_wifi(OBJECTS, [], storage=temp)
            wifi.connect(network, "giusta123")
            profile = Path(temp) / "Casa.psk"
            self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o600)
            self.assertIn((f"{STATION}/a", run.Wifi.NETWORK, "Connect"), calls)
            with self.assertRaises(ValueError):
                wifi.connect({"path": "/x", "name": "Ente", "type": "8021x"}, "")

    def test_a_powered_off_client_reads_off_even_next_to_an_access_point(self):
        objects = {
            "/net/connman/iwd/0": {run.Wifi.ADAPTER: {"Powered": True}},
            "/net/connman/iwd/0/3": {run.Wifi.DEVICE: {"Powered": False, "Mode": "station"}},
            "/net/connman/iwd/1": {run.Wifi.ADAPTER: {"Powered": True}},
            "/net/connman/iwd/1/4": {run.Wifi.DEVICE: {"Powered": True, "Mode": "ap"}},
        }
        wifi, calls = fake_wifi(objects, [])
        state = wifi.state()
        self.assertEqual((state["adapter"], state["powered"], state["networks"]), (True, False, []))
        self.assertEqual(calls, [])
        only_ap = {path: ifaces for path, ifaces in objects.items() if not path.endswith("/3")}
        wifi, _ = fake_wifi(only_ap, [])
        self.assertFalse(wifi.state()["adapter"])

    def test_with_the_agent_iwd_gets_the_passphrase_and_no_file_is_written(self):
        with tempfile.TemporaryDirectory() as temp:
            network = {"path": f"{STATION}/a", "name": "Casa", "type": "psk", "known": False}
            wifi, calls = fake_wifi(OBJECTS, [], storage=temp)
            wifi.agent = True
            seen = []
            original = wifi._call

            def call(path, interface, method, args=None, timeout=15000):
                if method == "Connect":
                    seen.append(wifi.pending)
                return original(path, interface, method, args, timeout)

            wifi._call = call
            wifi.connect(network, "giusta123")
            self.assertEqual(seen, [(f"{STATION}/a", "giusta123")])
            self.assertIsNone(wifi.pending)
            self.assertEqual(list(Path(temp).iterdir()), [])
            with self.assertRaises(ValueError):
                wifi.connect(network, "corta")

    def test_signal_bars(self):
        self.assertEqual([run.signal_bars(level) for level in (-40, -60, -70, -80, -90)], [4, 3, 2, 1, 0])


@unittest.skipIf(wizard is None, "GTK 4 is not available")
class Presentation(unittest.TestCase):
    def test_phases_cover_every_bootstrap_stage_once(self):
        stages = [stage for _, group in wizard.PHASES for stage in group]
        self.assertEqual(sorted(stages), sorted(run.STAGES))
        self.assertEqual(len(stages), len(set(stages)))

    def test_pacman_lines(self):
        self.assertEqual(wizard.PACKAGES_TOTAL.match("Packages (247) base-3-2 linux-6.18").group(1), "247")
        self.assertTrue(wizard.PACKAGE_DOWNLOAD.search(" linux-firmware-20251111-1-any downloading..."))
        self.assertFalse(wizard.PACKAGE_DOWNLOAD.search("downloading required keys..."))
        self.assertEqual(wizard.PACKAGE_INSTALL.match("( 12/247) installing linux").group(1), "12")

    def test_sizes_and_contents(self):
        self.assertEqual(wizard.human_size(512_110_190_592, "it"), "512 GB")
        self.assertEqual(wizard.human_size(1_024_209_543_168, "it"), "1 TB")
        self.assertEqual(wizard.human_size(2_500_000_000_000, "it"), "2,5 TB")
        self.assertEqual(wizard.human_size(2_500_000_000_000, "en"), "2.5 TB")
        self.assertEqual(wizard.human_size(None, "it"), "?")
        disk = {"contains_layout": True, "filesystem": None, "encrypted_observed": False,
                "partitions": [{"filesystem": "vfat"}, {"filesystem": "ntfs"}]}
        self.assertEqual(wizard.disk_contents(disk), "disk_windows")
        self.assertEqual(wizard.disk_contents({**disk, "partitions": [{"filesystem": "ext4"}]}), "disk_linux")
        self.assertEqual(wizard.disk_contents({**disk, "partitions": [], "encrypted_observed": True}),
                         "disk_encrypted")
        self.assertEqual(wizard.disk_contents({**disk, "contains_layout": False}), "disk_empty")

    def test_passphrase_strength_is_a_guide(self):
        self.assertEqual(wizard.passphrase_strength("corta"), 0)
        self.assertLess(wizard.passphrase_strength("abcdefgh"), wizard.passphrase_strength("Sfere Custodi 2026!"))
        self.assertEqual(wizard.passphrase_strength("Sfere Custodi 2026!"), 4)

    def test_texts_match_between_languages(self):
        italian, english = wizard.TEXT["it"], wizard.TEXT["en"]
        self.assertEqual(set(italian), set(english))
        self.assertEqual(set(italian["phases"]), set(english["phases"]))
        for key in ("confirm_mismatch", "passphrase_short", "passphrase_ascii", "passphrase_mismatch",
                    "user_invalid", "password_empty", "password_mismatch", "secret_newline",
                    "repository_failed", "repository_missing", "home_missing", "release_failed"):
            self.assertIn(key, italian)


if __name__ == "__main__":
    unittest.main()
