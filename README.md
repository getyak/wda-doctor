# wda-doctor

English | [简体中文](README.zh-CN.md)

[![tests](https://github.com/getyak/wda-doctor/actions/workflows/test.yml/badge.svg)](https://github.com/getyak/wda-doctor/actions/workflows/test.yml)
Stop guessing why your agent can't drive a USB iPhone. `wda-doctor` is a read-only CLI that checks the usual suspects behind WebDriverAgent setups (iPhone Use, TapAcross, Appium): Xcode, `devicectl`, the configured device, the local WDA endpoint and known error strings.

No dependencies beyond Python 3.9+ and Xcode's command line tools. It never modifies your phone, Xcode or configuration.

```bash
python3 wda_doctor.py
```

## Sample output (real run, 2026-12-21)

```text
wda-doctor 0.1.0 — is this Mac ready to drive a USB iPhone via WebDriverAgent?

[PASS] Xcode: Xcode 26.4 Build version 17E192
[PASS] xcode-select: /Applications/Xcode.app/Contents/Developer
[INFO] macOS: 26.7.3
[PASS] USB device: iPhone (iPhone 15, iOS 27.2) transport=wired pairing=paired developer_mode=enabled udid=00008120...A01E
[PASS] iPhone Use state: configured: udid=00008120...A01E team_id=6RG2F8YY59 bundle_id=com.cubxxw.iphoneuse.runner
[INFO] cached WDA session: session.json present (url=http://127.0.0.1:18100)
[PASS] WDA http://127.0.0.1:18100: ready (WDA 16.14.0, iOS 27.2)
[INFO] WDA http://127.0.0.1:8100: nothing listening (timed out)

Result: 5 passed, 0 warnings, 0 failed
```

## What it checks

| Check | Why it matters |
|---|---|
| Xcode and `xcode-select` | WebDriverAgent needs full Xcode, not only Command Line Tools |
| `xcrun devicectl list devices` | Shows pairing, transport and Developer Mode. Also flags the Xcode 27.1 JSON shape where `reality` is missing (see below) |
| iPhone Use state dir | Confirms the configured UDID matches a connected iPhone (UDID is masked) |
| WDA endpoints | Probes `/status` on `127.0.0.1:18100` and `:8100` and reports whether WDA is ready |
| `--log PATH` | Scans a build/WDA log for known failure signatures and prints the cause + remedy |

Useful flags: `--json`, `--wda-url URL`, `--port N` (repeatable), `--state-dir PATH`, `--log PATH`, `--no-color`.

### Log signatures it knows

- `Device ... isn't registered in your developer account` → needs `-allowProvisioningDeviceRegistration` (see [zhongerxin/iPhone-use#38](https://github.com/zhongerxin/iPhone-use/issues/38), fixed in [#71](https://github.com/zhongerxin/iPhone-use/pull/71))
- `No profiles for ...` → team / bundle identifier / signing
- `Not authorized for performing UI testing actions` → locked phone or untrusted computer
- `Invalid session id` → stale cached WDA session after a runner restart
- `phone_locked` → unlock and disable Auto-Lock for the session
- `Unable to find a device` → USB cable, Trust, pairing
- `Authentication canceled` / `XCTDaemonErrorDomain Code=41` → UI-testing authorization handshake

## The Xcode 27.1 trap

`xcrun devicectl list devices --json-output` on Xcode 27.1 stopped emitting the `reality` field. Tooling that filters with `hardware.get("reality") == "physical"` then drops every physical iPhone (iPhone Use issue [#37](https://github.com/zhongerxin/iPhone-use/issues/37)). `wda-doctor` reads both JSON shapes and warns when `reality` is absent, so you know which bug you are looking at before debugging signing.

## Tests

```bash
python3 -m unittest discover -s tests
```

8 tests cover both devicectl JSON shapes, log signatures, rendering and summary counts. Tested live on macOS 26.7.3, Xcode 26.4, iPhone 15 / iOS 27.2 with iPhone Use 0.3.16. The missing-`reality` path is covered by a fixture, not a live Xcode 27.1 machine.

## Limits

- Read-only and heuristic: it tells you what state the machine is in, it does not perform taps or verify an app flow.
- The log scanner only recognises the signatures listed above; it is not a general log analyser.
- iPhone Use state parsing is optional: without iPhone Use the check is simply skipped.

## Related

- [TapAcross](https://github.com/getyak/tapacross) — control the Mac and a USB iPhone from one menu bar app.
- [iPhone Use](https://github.com/zhongerxin/iPhone-use) — the USB bridge and WebDriverAgent runner TapAcross reuses.

## License

MIT
