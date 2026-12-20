#!/usr/bin/env python3
"""wda-doctor - diagnose why a Mac cannot drive a USB iPhone through WebDriverAgent.

Checks, in order:
  1. Xcode & xcode-select
  2. USB device visibility through `xcrun devicectl` (Xcode 26 and 27 JSON shapes)
  3. iPhone Use state directory configuration (read-only; no secrets printed)
  4. Local WebDriverAgent status endpoints (default 127.0.0.1:18100 and :8100)
  5. Known error strings in a log file passed with --log

Stdlib only. Read-only: never modifies the phone, Xcode or your configuration.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

VERSION = "0.1.0"
DEFAULT_PORTS = (18100, 8100)
DEFAULT_STATE = Path.home() / ".local" / "share" / "iphone-use"

# ---- log knowledge base -------------------------------------------------
# Each entry: (id, regex, cause, remedy). Kept close to the real messages
# reported in zhongerxin/iPhone-use issues and WebDriverAgent logs.
LOG_PATTERNS: Sequence[tuple] = (
    (
        "device-not-registered",
        re.compile(r"isn't registered in your developer account|isn.t registered in your developer account", re.I),
        "The iPhone is not in this team's device list yet; -allowProvisioningUpdates alone does not register it.",
        "Use a build that passes -allowProvisioningDeviceRegistration (fixed in iPhone-use PR #71), "
        "or build once in Xcode > Devices and Simulators with the same team.",
    ),
    (
        "no-provisioning-profile",
        re.compile(r"No profiles for|couldn.t find any iOS App Development provisioning profiles", re.I),
        "No provisioning profile matches this bundle identifier / team / device.",
        "Check DEVELOPMENT_TEAM and PRODUCT_BUNDLE_IDENTIFIER are unique to you, and that Xcode is signed in with that Apple ID.",
    ),
    (
        "ui-testing-not-authorized",
        re.compile(r"Not authorized for performing UI testing actions", re.I),
        "The phone is locked, auto-locked, or has not trusted this computer.",
        "Unlock the phone, accept Trust, keep the screen awake, then run pua_setup(action=\"start\") again.",
    ),
    (
        "invalid-session",
        re.compile(r"Invalid session id|Session does not exist|invalid session id", re.I),
        "A cached WebDriverAgent session id is stale after a runner restart.",
        "Restart the WDA session: pua_setup(action=\"start\") or remove the cached session.json in the state directory, then pua_ready().",
    ),
    (
        "phone-locked",
        re.compile(r"phone_locked|Unlock the iPhone yourself", re.I),
        "The iPhone is locked; WebDriverAgent refuses input while locked.",
        "Unlock the phone and disable Auto-Lock for the session (Settings > Display & Brightness > Auto-Lock > Never).",
    ),
    (
        "no-device",
        re.compile(r"Unable to find a device|Could not find a device|No matching devices", re.I),
        "macOS cannot see a paired iPhone over USB.",
        "Reconnect the USB cable, unlock the phone, accept Trust, and confirm \"xcrun devicectl list devices\" shows it as paired.",
    ),
    (
        "authentication-canceled",
        re.compile(r"Authentication canceled|XCTDaemonErrorDomain Code=41", re.I),
        "Xcode cancelled the UI-testing authorization handshake.",
        "Unlock the phone, keep it awake, and use the owned start flow (pua_setup action=start) instead of killing/restarting WDA manually.",
    ),
)


@dataclass
class Check:
    level: str  # PASS | WARN | FAIL | INFO
    title: str
    detail: str = ""
    fix: Optional[str] = None


@dataclass
class Report:
    checks: List[Check] = field(default_factory=list)

    def add(self, level: str, title: str, detail: str = "", fix: Optional[str] = None) -> None:
        self.checks.append(Check(level, title, detail, fix))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": VERSION,
            "checks": [{"level": c.level, "title": c.title, "detail": c.detail, "fix": c.fix} for c in self.checks],
            "summary": self.summary(),
        }

    def summary(self) -> Dict[str, int]:
        counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "INFO": 0}
        for c in self.checks:
            counts[c.level] = counts.get(c.level, 0) + 1
        return counts


def run(cmd: Sequence[str], timeout: float = 12.0) -> tuple:
    try:
        proc = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "command not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out after %.0fs" % timeout


def mask_udid(udid: str) -> str:
    if not isinstance(udid, str) or len(udid) < 12:
        return udid or "?"
    return udid[:8] + "..." + udid[-4:]


def parse_devicectl(document: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Parse both CoreDevice JSON shapes (properties.* and *Properties).

    Returns every iPhone/iPad entry without filtering anything out, and records
    whether the entry carried the 'reality' field. Xcode 27.1 stopped emitting
    'reality'; code that compares it to 'physical' filters out every real device.
    """
    devices: List[Dict[str, Any]] = []
    for item in document.get("result", {}).get("devices", []):
        props = item.get("properties", {})
        hardware = props.get("hardware", item.get("hardwareProperties", {}))
        state = props.get("state", item.get("deviceProperties", {}))
        connection = props.get("connection", item.get("connectionProperties", {}))
        software = props.get("software", item.get("deviceProperties", {}))
        if hardware.get("deviceType") not in {"iPhone", "iPad"}:
            continue
        version = software.get("osVersionNumber", "unknown")
        if isinstance(version, dict):
            version = version.get("stringValue", "unknown")
        developer = state.get("developerModeStatus", "unknown")
        if isinstance(developer, dict):
            developer = "enabled" if "enabled" in developer else "disabled" if "disabled" in developer else "unknown"
        devices.append({
            "name": state.get("name", "iPhone"),
            "model": hardware.get("marketingName") or hardware.get("productType"),
            "device_type": hardware.get("deviceType"),
            "ios_version": version,
            "pairing_state": connection.get("pairingState", "unknown"),
            "transport": connection.get("transportType", "unknown"),
            "developer_mode": developer,
            "udid": hardware.get("udid", item.get("identifier")),
            "has_reality": "reality" in hardware,
            "reality": hardware.get("reality"),
        })
    return devices


def scan_log(text: str) -> List[Dict[str, str]]:
    hits: List[Dict[str, str]] = []
    lines = text.splitlines()
    for key, pattern, cause, remedy in LOG_PATTERNS:
        for line in lines:
            if pattern.search(line):
                hits.append({"id": key, "line": line.strip()[:300], "cause": cause, "remedy": remedy})
                break
    return hits


def check_xcode(report: Report) -> None:
    code, out, _ = run(["xcodebuild", "-version"], timeout=15)
    if code != 0 or not out.strip():
        report.add("FAIL", "Xcode", "xcodebuild -version failed - is full Xcode installed?",
                   "Install Xcode from the App Store and run: sudo xcode-select -s /Applications/Xcode.app")
        return
    first = " ".join(out.strip().splitlines()[:2])
    report.add("PASS", "Xcode", first)
    code, path, _ = run(["xcode-select", "-p"])
    if code == 0:
        selected = path.strip()
        if "CommandLineTools" in selected:
            report.add("FAIL", "xcode-select", selected,
                       "Select full Xcode: sudo xcode-select -s /Applications/Xcode.app")
        else:
            report.add("PASS", "xcode-select", selected)
    code, vout, _ = run(["sw_vers", "-productVersion"])
    if code == 0:
        report.add("INFO", "macOS", vout.strip())


def check_devices(report: Report) -> List[Dict[str, Any]]:
    fd, name = tempfile.mkstemp(prefix="wda-doctor-", suffix=".json")
    os.close(fd)
    try:
        code, _, err = run(["xcrun", "devicectl", "list", "devices", "--json-output", name, "--timeout", "8"], timeout=14)
        if code != 0:
            report.add("FAIL", "devicectl", (err or "devicectl failed").strip()[:200],
                       "Make sure Xcode and its command line tools are installed.")
            return []
        try:
            document = json.loads(Path(name).read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            report.add("FAIL", "devicectl JSON", "could not parse devicectl output: %s" % exc)
            return []
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    devices = parse_devicectl(document)
    if not devices:
        report.add("WARN", "USB devices", "devicectl reports no iPhone/iPad",
                   "Connect the iPhone with a data USB cable, unlock it and tap Trust; then re-run.")
        return []
    for device in devices:
        detail = "%s (%s, iOS %s) transport=%s pairing=%s developer_mode=%s udid=%s" % (
            device["name"], device["model"], device["ios_version"], device["transport"],
            device["pairing_state"], device["developer_mode"], mask_udid(str(device["udid"])))
        if device["pairing_state"] != "paired":
            report.add("FAIL", "USB device", detail, "Unlock the iPhone, accept Trust, then pair it in Xcode > Devices and Simulators.")
        elif device["developer_mode"] == "disabled":
            report.add("FAIL", "USB device", detail, "Enable Developer Mode: Settings > Privacy & Security > Developer Mode, then restart the phone.")
        else:
            report.add("PASS", "USB device", detail)
    if devices and not all(d["has_reality"] for d in devices):
        report.add(
            "WARN", "Xcode 27 devicectl shape",
            "devicectl did not emit the 'reality' field. Tools that require reality == \"physical\" will hide this device (iPhone Use #37, fixed in #71).",
            "Update iPhone Use to a build with PR #71, or patch the check to treat a missing 'reality' as physical.",
        )
    return devices


def check_state_dir(report: Report, explicit: Optional[str]) -> Optional[Dict[str, Any]]:
    base = Path(explicit).expanduser() if explicit else (Path(os.environ.get("IPHONE_USE_STATE_DIR", "")) if os.environ.get("IPHONE_USE_STATE_DIR") else DEFAULT_STATE)
    config_path = base / "config.json"
    if not config_path.is_file():
        report.add("INFO", "iPhone Use state", "no config.json at %s" % config_path)
        return None
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        report.add("WARN", "iPhone Use state", "config.json unreadable: %s" % exc)
        return None
    report.add("PASS", "iPhone Use state",
               "configured: udid=%s team_id=%s bundle_id=%s" % (mask_udid(str(config.get("udid", "?"))),
                                                              config.get("team_id", "?"), config.get("bundle_id", "?")))
    session_path = base / "session.json"
    if session_path.is_file():
        try:
            session = json.loads(session_path.read_text(encoding="utf-8"))
            report.add("INFO", "cached WDA session", "session.json present (url=%s). Delete it if /status works but commands fail with Invalid session id." % session.get("url", "?"))
        except Exception:  # noqa: BLE001
            report.add("INFO", "cached WDA session", "session.json present but unreadable")
    return config


def probe_wda(url: str, timeout: float) -> Dict[str, Any]:
    try:
        request = urllib.request.Request(url.rstrip("/") + "/status", headers={"Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        value = payload.get("value", payload) if isinstance(payload, dict) else {}
        return {"ok": True, "ready": bool(value.get("ready")), "state": value.get("state"),
                "message": value.get("message"), "wda_version": (value.get("build") or {}).get("version"),
                "ios_version": (value.get("os") or {}).get("version")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:160]}


def port_open(port: int, timeout: float = 0.4) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def check_wda(report: Report, urls: Sequence[int], host: str, timeout: float, extra_url: Optional[str]) -> None:
    candidates = [("http://%s:%d" % (host, port)) for port in urls]
    if extra_url:
        candidates.insert(0, extra_url)
    any_ready = False
    for base in candidates:
        result = probe_wda(base, timeout)
        port = int(base.rsplit(":", 1)[1].split("/")[0]) if ":" in base else 0
        listening = port_open(port) if port else False
        if result.get("ok"):
            if result.get("ready"):
                any_ready = True
                report.add("PASS", "WDA %s" % base,
                           "ready (WDA %s, iOS %s)" % (result.get("wda_version"), result.get("ios_version")))
            else:
                report.add("WARN", "WDA %s" % base,
                           "responded but ready=%s state=%s message=%s" % (result.get("ready"), result.get("state"), result.get("message")),
                           "Unlock the phone and restart the session: pua_setup(action=\"start\").")
        elif listening:
            report.add("WARN", "WDA %s" % base, "port is listening but /status failed: %s" % result.get("error"),
                       "The forwarder is up but WebDriverAgent is not answering; restart WDA.")
        else:
            report.add("INFO", "WDA %s" % base, "nothing listening (%s)" % result.get("error"))
    if not any_ready:
        report.add("WARN", "WDA summary", "no ready WebDriverAgent endpoint found",
                   "Start the device session first: pua_setup(action=\"start\"), then re-run wda-doctor.")


def check_log(report: Report, path: str) -> None:
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        report.add("FAIL", "log file", "cannot read %s: %s" % (path, exc))
        return
    hits = scan_log(text)
    if not hits:
        report.add("PASS", "log scan", "no known failure signature found in %s" % path)
        return
    for hit in hits:
        report.add("FAIL", "log: %s" % hit["id"], hit["line"], "%s Remedy: %s" % (hit["cause"], hit["remedy"]))


def render(report: Report, color: bool = True) -> str:
    palette = {"PASS": "\033[32m", "WARN": "\033[33m", "FAIL": "\033[31m", "INFO": "\033[36m"}
    reset = "\033[0m"
    lines = ["wda-doctor %s — is this Mac ready to drive a USB iPhone via WebDriverAgent?" % VERSION, ""]
    for check in report.checks:
        tag = "[%s]" % check.level
        if color and sys.stdout.isatty():
            tag = palette.get(check.level, "") + tag + reset
        lines.append("%s %s%s" % (tag, check.title, (": " + check.detail) if check.detail else ""))
        if check.fix:
            lines.append("       fix: %s" % check.fix)
    counts = report.summary()
    lines.append("")
    lines.append("Result: %d passed, %d warnings, %d failed" % (counts["PASS"], counts["WARN"], counts["FAIL"]))
    return "\n".join(lines)


def build_report(args: argparse.Namespace) -> Report:
    report = Report()
    check_xcode(report)
    devices = check_devices(report)
    config = check_state_dir(report, args.state_dir)
    if config and config.get("udid"):
        configured = str(config.get("udid"))
        if devices and not any(str(d.get("udid")) == configured for d in devices):
            report.add("WARN", "configured device", "configured udid %s is not in the devicectl list" % mask_udid(configured),
                       "Reconnect that iPhone or re-run pua_setup(action=\"configure\") for the connected device.")
    check_wda(report, args.port or DEFAULT_PORTS, args.host, args.timeout, args.wda_url)
    if args.log:
        check_log(report, args.log)
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="wda-doctor", description="Diagnose Mac -> USB iPhone WebDriverAgent readiness.")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--no-color", action="store_true", help="disable ANSI colors")
    parser.add_argument("--log", metavar="PATH", help="scan a build/WDA log file for known failure signatures")
    parser.add_argument("--state-dir", metavar="PATH", help="iPhone Use state dir (default ~/.local/share/iphone-use)")
    parser.add_argument("--wda-url", metavar="URL", help="extra WDA base URL to probe, e.g. http://127.0.0.1:8100")
    parser.add_argument("--host", default="127.0.0.1", help="host for WDA probes (default 127.0.0.1)")
    parser.add_argument("--port", type=int, action="append", help="port(s) to probe (repeatable; default 18100 and 8100)")
    parser.add_argument("--timeout", type=float, default=2.5, help="HTTP probe timeout in seconds (default 2.5)")
    parser.add_argument("--version", action="version", version="wda-doctor " + VERSION)
    args = parser.parse_args(argv)
    report = build_report(args)
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(render(report, color=not args.no_color))
    return 1 if report.summary().get("FAIL", 0) else 0


if __name__ == "__main__":
    sys.exit(main())
