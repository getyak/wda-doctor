# wda-doctor

[English](README.md) | 简体中文

一条只读命令，查清为什么你的 Agent / 工具连不上 USB iPhone（WebDriverAgent 环节）：Xcode、`devicectl`、配置的设备、本地 WDA 端口和常见报错签名，一次看全。

零第三方依赖：Python 3.9+ 与 Xcode 自带命令行工具即可。全程只读，不修改手机、Xcode 或任何配置。

```bash
python3 wda_doctor.py
```

## 本机真实输出（2026-12-21）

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

## 检查什么

| 检查项 | 为什么重要 |
|---|---|
| Xcode 与 `xcode-select` | WebDriverAgent 需要完整 Xcode，只有 Command Line Tools 不够 |
| `xcrun devicectl list devices` | 看配对、连接方式与开发者模式；同时识别 Xcode 27.1 输出缺少 `reality` 字段的情况（见下） |
| iPhone Use 状态目录 | 确认配置的 UDID 与当前连接的 iPhone 一致（UDID 做掩码） |
| WDA 端口 | 探测 `127.0.0.1:18100` 与 `:8100` 的 `/status`，报告 WDA 是否就绪 |
| `--log PATH` | 扫描构建/WDA 日志里的已知失败签名，给出原因与修法 |

常用参数：`--json`、`--wda-url URL`、`--port N`（可重复）、`--state-dir PATH`、`--log PATH`、`--no-color`。

### 能识别的日志签名

- `Device ... isn't registered in your developer account` → 需要 `-allowProvisioningDeviceRegistration`（见 [zhongerxin/iPhone-use#38](https://github.com/zhongerxin/iPhone-use/issues/38)，已在 [#71](https://github.com/zhongerxin/iPhone-use/pull/71) 修复）
- `No profiles for ...` → Team / Bundle ID / 签名问题
- `Not authorized for performing UI testing actions` → 手机锁屏或未信任这台电脑
- `Invalid session id` → runner 重启后残留的过期 WDA 会话
- `phone_locked` → 先解锁，并在本次会话关闭自动锁定
- `Unable to find a device` → 数据线、信任、配对
- `Authentication canceled` / `XCTDaemonErrorDomain Code=41` → UI 测试授权握手失败

## Xcode 27.1 的坑

Xcode 27.1 的 `xcrun devicectl list devices --json-output` 不再输出 `reality` 字段。用 `hardware.get("reality") == "physical"` 过滤设备的工具会把所有真机悄悄丢光（iPhone Use issue [#37](https://github.com/zhongerxin/iPhone-use/issues/37)）。`wda-doctor` 同时兼容两种 JSON，并在缺少 `reality` 时给出警告，让你在折腾签名之前先知道看的是哪个 bug。

## 测试

```bash
python3 -m unittest discover -s tests
```

8 个单测覆盖两种 devicectl JSON、日志签名、渲染与汇总计数。实机环境：macOS 26.7.3、Xcode 26.4、iPhone 15 / iOS 27.2、iPhone Use 0.3.16。缺 `reality` 的分支由 fixture 覆盖，不是在 Xcode 27.1 真机上复现。

## 限制

- 只读且基于启发式：它告诉你机器处在什么状态，不执行点击，也不验证 App 流程。
- 日志扫描只认上面列出的签名，不是通用日志分析器。
- iPhone Use 状态解析是可选的：没装 iPhone Use 就跳过这一项。

## 相关

- [TapAcross](https://github.com/getyak/tapacross) — 一个菜单栏应用同时操控 Mac 与 USB iPhone。
- [iPhone Use](https://github.com/zhongerxin/iPhone-use) — TapAcross 复用的 USB 桥接与 WebDriverAgent runner。

## License

MIT
