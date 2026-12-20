import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import wda_doctor


CORE27 = {"result": {"devices": [
    {"identifier": "CORE-1", "hardwareProperties": {"deviceType": "iPhone", "platform": "iOS", "productType": "iPhone12,1",
                                                     "udid": "00008030-0001111122222222"},
     "deviceProperties": {"name": "Test iPhone", "osVersionNumber": "18.7.2", "bootState": "booted"},
     "connectionProperties": {"pairingState": "paired", "transportType": "wired", "tunnelState": "disconnected"}},
    {"identifier": "CORE-2", "hardwareProperties": {"deviceType": "Apple TV", "platform": "tvOS", "udid": "TV-UDID"},
     "deviceProperties": {"name": "Living Room"},
     "connectionProperties": {"pairingState": "paired", "transportType": "wired"}},
]}}

CORE26 = {"result": {"devices": [
    {"identifier": "DEV-1", "properties": {
        "hardware": {"reality": "physical", "deviceType": "iPhone", "udid": "UDID-REAL-000000000001", "marketingName": "iPhone 15"},
        "state": {"name": "Phone", "developerModeStatus": {"enabled": {"mode": 1}}},
        "connection": {"pairingState": "paired", "state": "connected", "transportType": "wired"},
        "software": {"osVersionNumber": {"stringValue": "26.7.1"}}}},
    {"identifier": "SIM-1", "properties": {"hardware": {"reality": "simulated", "deviceType": "iPhone"}}},
]}}


class ParseDevicectlTests(unittest.TestCase):
    def test_xcode27_shape_without_reality(self):
        devices = wda_doctor.parse_devicectl(CORE27)
        self.assertEqual(len(devices), 1)
        device = devices[0]
        self.assertEqual(device["device_type"], "iPhone")
        self.assertEqual(device["ios_version"], "18.7.2")
        self.assertEqual(device["pairing_state"], "paired")
        self.assertEqual(device["transport"], "wired")
        self.assertFalse(device["has_reality"])

    def test_xcode26_shape_with_reality(self):
        devices = wda_doctor.parse_devicectl(CORE26)
        self.assertEqual(len(devices), 2)
        self.assertTrue(devices[0]["has_reality"])
        self.assertEqual(devices[0]["reality"], "physical")
        self.assertEqual(devices[0]["developer_mode"], "enabled")
        self.assertEqual(devices[0]["ios_version"], "26.7.1")
        self.assertTrue(devices[1]["has_reality"])
        self.assertEqual(devices[1]["reality"], "simulated")

    def test_mask_udid(self):
        self.assertEqual(wda_doctor.mask_udid("00008030-0001111122222222"), "00008030...2222")
        self.assertEqual(wda_doctor.mask_udid("short"), "short")


class LogScanTests(unittest.TestCase):
    def test_registration_and_profile(self):
        text = (
            "error: Device \"iPhone\" isn't registered in your developer account.\n"
            "error: No profiles for 'com.example.wda' were found\n"
        )
        ids = [hit["id"] for hit in wda_doctor.scan_log(text)]
        self.assertEqual(ids, ["device-not-registered", "no-provisioning-profile"])

    def test_locked_and_session(self):
        text = "Not authorized for performing UI testing actions\n{\"code\":\"invalid session id\"} (Invalid session id)\n"
        ids = [hit["id"] for hit in wda_doctor.scan_log(text)]
        self.assertEqual(ids, ["ui-testing-not-authorized", "invalid-session"])

    def test_clean_log(self):
        self.assertEqual(wda_doctor.scan_log("all good\nTEST SUCCEEDED\n"), [])


class RenderTests(unittest.TestCase):
    def test_exit_code_and_json_shape(self):
        report = wda_doctor.Report()
        report.add("PASS", "Xcode", "Xcode 26.4")
        report.add("WARN", "USB", "no device")
        self.assertEqual(report.summary(), {"PASS": 1, "WARN": 1, "FAIL": 0, "INFO": 0})
        payload = report.to_dict()
        self.assertEqual(payload["version"], wda_doctor.VERSION)
        self.assertEqual(len(payload["checks"]), 2)
        text = wda_doctor.render(report, color=False)
        self.assertIn("[PASS] Xcode: Xcode 26.4", text)
        self.assertIn("Result: 1 passed, 1 warnings, 0 failed", text)

    def test_failed_check_exit_code(self):
        report = wda_doctor.Report()
        report.add("FAIL", "Xcode", "missing")
        self.assertEqual(report.summary()["FAIL"], 1)


if __name__ == "__main__":
    unittest.main()
