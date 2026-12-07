# 交付证据（2026-11-02 凌晨，Windows 本机实测）

> 说明：本机**没有连接真实手机**。设备侧链路用 `tests/fake_adb.*`（协议级模拟）验证，
> 真实机型上的安装/授权/模拟位置设置仍需接手机跑一次；下文"未验证项"已单列。

## 1 环境

| 项目 | 值 |
|---|---|
| 系统 | Windows（PowerShell 5.1，显示缩放 150%，屏幕 2560×1600） |
| Python | 3.13.15（Tk 8.6） |
| JDK | Temurin 17.0.20.1（`D:\AndroidDev\jdk`） |
| Android SDK | `D:\AndroidDev\sdk`（platform 36 / build-tools 36.0.0） |
| adb | 1.0.41（platform-tools） |
| Gradle | 9.4.1，缓存命中 |

```
> deploy\deploy.cmd doctor
  ✓ 项目结构       已识别 D:\校园跑定位系统
  ✓ JDK 17+        JDK 17.0.20.1（D:\AndroidDev\jdk\jdk-17.0.20.1+1）
  ✓ Android SDK    D:\AndroidDev\sdk（source: local.properties 的 sdk.dir）
  ✓ build-tools    36.0.0
  ✓ adb            Android Debug Bridge version 1.0.41
  ! 已连接设备     未检测到设备
  ✓ Gradle 发行版  gradle-9.4.1-bin，已缓存
  ✓ local.properties  sdk.dir = D:/AndroidDev/sdk
  ! 高德地图 Key   AMAP_API_KEY 为空
  ! 项目路径       D:\校园跑定位系统（含中文，构建时自动加 android.overridePathCheck）
  ✓ 磁盘空间       113.3 GB 可用
结论：环境就绪（8 项通过，3 项警告，0 项失败）
```

## 2 自测：70 项全部通过

```
> deploy\run-tests.cmd
Ran 70 tests in 24.4s
OK
```

覆盖范围：编码/超时/流式输出、工具链发现优先级、APK 元信息、失败诊断、
adb 输出解析（设备状态、失败码、appops、授权）、完整部署链路（9 步）、CLI 子命令。

## 3 真实构建（两种）

| 场景 | 命令 | 耗时 | 结果 |
|---|---|---|---|
| 干净构建 | `deploy.cmd build --clean` | 28.5 s | 成功，`app-debug.apk` 71.9 MB |
| 增量构建 | `deploy.cmd build` | 1.6 s | 成功，同上 |

SHA-256 两次一致：`5B290F00502B0DA54A13C6A1F806F2A8C8AD76E601ED7D3EA2EF3B363E7F2855`

- 首次全量构建（不经过工具、直接 `gradlew`）耗时 3 分 05 秒，说明工具没有额外开销。
- 中文路径问题由工具自带 `-Pandroid.overridePathCheck=true` 解决。

## 4 失败路径（未接手机）

```
> deploy\deploy.cmd deploy --skip-build
  ! 环境体检  (201 ms)
  ✓ 构建 / 定位 APK  (115 ms)  复用已有产物：app-debug.apk · 71.9 MB
  ✗ 选择设备  (32 ms)  没有检测到已连接的 Android 设备
      ↳ USB 连接手机 → 开启开发者选项与 USB 调试 → 手机上点「允许」。
      ↳ 无线调试：手机与电脑同一 Wi-Fi，在 GUI 里填 IP:端口 后点「无线连接」。
  ✓ 生成部署报告  (3 ms)
部署失败：选择设备 —— 没有检测到已连接的 Android 设备
报告：deploy\reports\deploy-20261102-002459.md
```

结论：失败不吞错、不停在半路，报告照样落盘（`deploy\reports\latest.md`）。

## 5 全链路（虚拟设备）

`tests/fake_adb.cmd` 模拟了一台 Pixel 7（Android 14/API 34/arm64），
GUI 点「一键部署」后的实际步骤：

| 步骤 | 状态 | 耗时 | 说明 |
|---|---|---|---|
| 环境体检 | 注意 | 0.2s | 9 通过 / 2 警告 / 0 失败 |
| 构建 / 定位 APK | 成功 | 1.7s | app-debug.apk · 71.9 MB |
| 选择设备 | 成功 | 0.1s | Pixel 7（FAKE123456789） |
| 设备检查 | 成功 | 0.1s | Android 14 (API 34) · arm64-v8a |
| 安装 | 成功 | 0.2s | 版本 1 |
| 授予权限 | 成功 | 0.2s | 精确定位、粗略定位、通知 |
| 模拟位置应用 | 成功 | 0.1s | appops 回读 allow |
| 启动应用 | 成功 | 2.1s | `am start -W` → Status: ok |
| 部署后验证 | 成功 | 0.2s | 进程 12345 运行中，已截图 |

报告：`deploy\logs\demo-reports\latest.md`（含截图 `screenshots/FAKE123456789-*.png`）。

## 6 界面

见 `deploy\docs\images\gui.png`（虚拟设备演练截图；真机界面一致，只是型号不同）。

## 7 真机验收（2026-11-05，iQOO Z5）

设备：`3409272562000SW` · V2148A · Android 13（API 33）· arm64-v8a

```
> deploy\deploy.cmd deploy --skip-build
  ! 环境体检  (212 ms)  9 项通过，2 项警告，0 项失败
  ✓ 构建 / 定位 APK  (118 ms)  复用已有产物：app-debug.apk · v1.0.0(1) · 71.9 MB
  ✓ 选择设备  (35 ms)  共 1 台：V2148A（3409272562000SW）
  ✓ [V2148A] 设备检查  (179 ms)  V2148A · Android 13 (API 33) · arm64-v8a
  ✓ [V2148A] 安装  (123 ms)  设备上已是同一构建，跳过安装（要强制重装加 --reinstall）
  ✓ [V2148A] 授予权限  (352 ms)  已授权：精确定位、粗略定位、通知（Android 13+）
  ✓ [V2148A] 模拟位置应用  (234 ms)  已设为模拟位置应用
  ✓ [V2148A] 启动应用  (2.5 s)  应用已启动
  ✓ [V2148A] 部署后验证  (832 ms)  进程 28334 运行中，已截图
  ✓ 生成部署报告  (3 ms)
部署成功 · 1 台设备 · 用时 5 秒
```

首次安装（09:49）为完整流程：`安装 31.8 s → 授权 → 模拟位置 → 启动 → 验证`，同样九步全绿。

真机上额外确认的事实：

- `adb pull` 设备上的 `base.apk`，SHA-256 与本地构建产物**完全一致**
  （`5B290F00…F2855`），证明设备上跑的就是这个构建，不是别的包。
- `appops get com.example.locationmocker android:mock_location` 在 vivo 上输出
  `MOCK_LOCATION: allow`（全大写、无 `android:` 前缀），与 AOSP 格式不同 →
  已修解析并补测试，否则会把"已设置"误判成"没生效"。
- 覆盖安装时 vivo 会弹「安装确认」；屏幕锁着时 `adb install` 一直挂到超时 →
  已加超时诊断（识别 `PackageInterceptActivity` / 锁屏并给出提示），
  并让同一构建重复部署自动跳过安装。

## 8 仍未验证

- 其他厂商 ROM（小米 / 华为 / OPPO）的安装限制与 appops 行为。
- vivo 锁屏时的自动安装（目前只能提示用户解锁，没有绕过手段）。
- 无线调试配对码流程（代码已支持 `deploy.cmd pair`，尚未真机验证）。

