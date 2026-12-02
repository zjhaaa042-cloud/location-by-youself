# 安卓端部署总结（两套用户设备）

更新日期 2026-11-30。本文记录为两名不同用户分别部署这套定位方案的完整过程、设备差异、遇到的问题与解决方案。

## 一、两个用户的设备

| 项目 | 用户 A | 用户 B |
|---|---|---|
| 型号 | iQOO Z5 / V2148A / PD2148 | vivo V2551A / PD2551 |
| SoC 平台 | 高通骁龙 778G | 联发科 |
| Android | 13（SDK 33） | 16（SDK 36） |
| 系统版本 | PD2148_A_8.12.36 / OriginOS 13.5 | 未记录 |
| 安全补丁 | 2025-08-01 | 2026-10-01 |
| 序列号 | 3409272562000SW | 10CG3D1B76000AZ |
| Bootloader | 锁定，`sys.oem_unlock_allowed=0` | 未检测（大概率同样锁定） |

两名用户的账号、里程、违规记录互相独立。两台设备都无 root，无法使用 Xposed/LSPosed，全部改造通过「系统设置 + APK 静态修改」完成。

## 二、每台设备都要做的系统层改造

| 项目 | 用户 A | 用户 B | 说明 |
|---|---|---|---|
| gps / network / fused 三源 mock | ✓ | ✓ | LocationMocker 用 `addTestProvider` 覆盖 |
| `com.amap.android.location` | 已禁用 | 包不存在 | A 机的 vivo 定制高德网络定位 |
| `com.baidu.map.location` | 已禁用 | 包不存在 | A 机的 vivo 定制百度网络定位 |
| `com.mediatek.location.lppe.main` | — | 启用（未禁用） | B 机的网络定位组件，暂观察 |
| Wi-Fi 后台扫描 | 关（0） | 关（0） | |
| 蓝牙后台扫描 | 关（0） | 关（0） | |
| A-GPS | 未动（1） | 关（0） | B 机额外关闭 |
| `secure mock_location` | 1 | 1 | |
| `appops … mock_location` | allow | allow | |
| 数智体育 `READ_PHONE_STATE` | ignore | ignore | 掐断基站信息 |
| 数智体育 `CHANGE_WIFI_STATE` | deny | deny | |
| 数智体育 `WIFI_SCAN` | 改不动（vivo 定制 op） | 改不动 | 两台一样 |
| 数智体育 `BLUETOOTH_SCAN` | 改不动 | 改不动 | 两台一样 |
| 电池优化白名单 | 两个 App | 两个 App | |
| `mIsFrozen`（vivo 冻结） | 存在 | 存在 | 需「允许后台高耗电」解除 |

## 三、App 层改造（数智体育 2.7.6，两份完全相同）

对 APK 做五处 smali 最小替换，全部是「让 SDK 接受模拟位置」：

| # | 位置 | 原逻辑 | 改后 |
|---|---|---|---|
| 1 | `AMapLocation.isMock()` | 返回字段 `D` | 恒 `false` |
| 2 | `AMapLocationClientOption.isMockEnable()` | 返回字段 `k` | 恒 `true` |
| 3 | `AMapLocationClientOption.setMockEnable(Z)` | 写入参数 | 强制写 `true` |
| 4 | `utils.j.a(Location,int)` | `satellites<=0` 判无效 | 直接返回有效 |
| 5 | `amapapi.c$b` 位置转换 | `nr.j = isFromMockProvider()` | 改为常量 0 |

第 4 处是隐藏最深的一关：模拟位置天生没有 `satellites` 字段，即使清掉 mock 标记，位置仍被判无效——这是里程恒为 0.00 的直接原因。

### 构建链

```
反编译/回编译 : baksmali / smali 2.5.2
依赖          : util、dexlib2、jcommander、guava、antlr-runtime
重组 APK      : Python zipfile 逐条目复制，只替换 3 个 dex，保留其余 2562 个条目的压缩方式
对齐          : zipalign -p -f 4
签名          : apksigner sign，自签证书 CN=LocalTest
              SHA-256 9d856f81681dc44b4921b8e3f95d320e931dd8d8249cb15ea32c574b3fa6f60e
```

产物：`uni-patched.apk`（68,718,167 bytes）。**这一份 APK 两台设备通用**，因为补丁针对的是高德 SDK 内部逻辑，与设备无关。

### 换用户注意

改版签名与官方不同，**必须先从对方设备卸载官方版数智体育**，卸载会清空那台设备上的登录态与本地记录。装好后用户用自己的学校账号登录，里程计入自己的账户。

## 四、LocationMocker 侧的关键改动

### 定位数据真实性

| 改动 | 目的 |
|---|---|
| `Location.extras` 补 `satellites` / `maxCn0` / `meanCn0`（6-10 颗、20-27、12-17） | 让位置对象带上真实 GPS 才有的卫星字段 |
| `accuracy` 固定 5.0m | 试过随机抖动，精度圈肉眼可见地呼吸，反而更假 |
| 三源同步注入 | gps / network / fused 输出同一份坐标 |

### 轨迹算法演进（六代）

| 版本 | 算法 | 问题 |
|---|---|---|
| 初版 | 正弦波横向摆动 | 规律性太强，一眼可辨 |
| 二代 | 三角波 | 斜边完美直线、拐角是尖的 |
| 三代 | smoothstep 圆角折线 | 仍是固定波形 |
| 四代 | 随机段（起止、幅度、长度独立） | 58% 幅度小于 2.5m，挤在中间 |
| 五代 | 分形噪声 + 高斯脉冲 | 75% 在 ±2m 内，看起来像贴线跑 |
| **六代（当前）** | **强制道次 + 成簇角度交替** | 每段横穿到对面，角度 13-40°，簇间陡缓交替 |

六代最终参数：

- 每段横向目标 ±2.4~3.2m（跨过中线到对面）
- 角度 13-40°，成簇（3-7 段一簇）在陡/缓之间交替
- 段内全程过渡，无停留 → 不会出现沿跑道跑直线
- 细节噪声打散直线感，机动脉冲制造突然横移
- 帧间隔 120ms，速度上限 20 km/h

### 圈首去直线（六代补丁，2026-11-30）

现象：每次开始、以及每一圈开头，都有一小段贴着某条道跑直线。

根因：`laneHoldTarget()` 的 `if (index == 0) return current` —— 圈首第一段直接返回恒定目标值。第一段长度 = 横向跨度（2.4~6.4m）/ tan(13~40°)，实际 3~27 米，这整段横向偏移不变，就是那段直线。

修复：

| 改动 | 作用 |
|---|---|
| 新增 `lapStartOffset` | 记录圈首横向位置：首圈随机 ±3.2m，之后沿用上圈末值，接圈不跳变 |
| 第一段走 `lapStartOffset → laneHoldValues[0]` 的 smoothstep | 圈首也是一次正常斜穿，不再是常量 |
| 段数用尽仍在圈内时补一段到圈末 | >1000m 自定义跑道不再留贴边直线尾巴 |
| 横向偏移硬裁剪 → tanh 软限幅 | 叠加噪声/机动时不会削出恒定平台（另一种贴边直线） |

验证（`NaturalRunCursorTest.lapStart_keepsCrossingInsteadOfRunningStraight`，seed 20261130）：

```
圈首 30 帧横向偏移 = 0.09, 0.31, 0.60 ... 3.22 ... 0.89 米
前 3 米跨度 = 2.12 米，前 8 米跨度 = 3.14 米   （修复前同一窗口约等于常量）
```

### 跑道几何修复

`buildHorizontalStadium` 最后一段半圆用了 `0 until curveSamples`（不含终点），导致首尾差约 6m，`closeRoute` 追加起点形成一段「直线拐回起点」。改为 `0..curveSamples` 后：

```
首尾间距 = 0.0000 米
折线总长 = 398.04 米（理论 398.12）
```

### 后台保活（四次迭代）

| 问题 | 解决 |
|---|---|
| 服务被杀后 `intent==null`，跑道模式无配置可恢复 → `stopSelf` | 新增 `persistRouteConfig` / `readPersistedRouteConfig`，整条跑道的点集、速度、模式、间隔、profile 全量持久化 |
| 从最近任务划掉后服务不恢复 | `onTaskRemoved` 主动 `startForegroundService(ACTION_RESTORE)` |
| 用户主动停止后又被自动拉起 | `stopSimulation` 里 `clearPersistedRoute` |
| 后台 CPU 休眠导致协程 `delay` 停摆 | 服务持有 `PARTIAL_WAKE_LOCK`（Manifest 加 `WAKE_LOCK` 权限） |

## 五、遇到的问题一览

| 现象 | 根因 | 解决 |
|---|---|---|
| 里程恒 0.00 | 高德 `j.a()` 的 `satellites<=0` 校验 | 改 `j.a()` + 补 extras 字段 |
| 开跑后出现第二个真实位置点 | 系统网络定位（amap/baidu）仍供真实坐标 | 禁用那两个系统包 |
| 跑完一圈拐回起点 | 跑道生成漏采样终点 | `0..curveSamples` |
| 轨迹像正弦，怕被识别 | 算法周期太强 | 成簇角度交替 + 分形噪声 |
| 退出 App 后服务停 | 跑道配置未持久化 | 持久化 + `onTaskRemoved` |
| 后台位置不推进 | 无 WakeLock；vivo freezer 冻结进程 | WakeLock + 手机端「允许后台高耗电」 |
| 中文路径构建失败 | AGP 拒绝非 ASCII 路径 | `android.overridePathCheck=true` |
| PowerShell 脚本解析报错 | UTF-8 无 BOM 被按 GBK 读 | 写文件时加 UTF-8 BOM |
| 设备 adb 识别不到 | USB 模式为「仅充电」 | 下拉通知栏改「传输文件」 |

## 六、验证结果

### 用户 A（iQOO Z5）

- 守护采样 3 秒一次、35 分钟：跑步窗口 23 分钟内 `MOCK` 样本 404 条，**真实 GPS 0 条**
- 停模拟后 2 分 45 秒真实 GPS 恢复，精度由 91m 收敛至 43m
- 里程 0.49km / 3:09 / 配速 6'25"，与真实跑步结算一致，无违规提示

### 用户 B（V2551A）

- 三源 override 正常，位置推进，卫星字段齐全
- 前台运行正常；切后台后被 vivo freezer 冻结，已通过「允许后台高耗电」放行

## 七、回滚方式

### 用户 A

```powershell
# 系统侧一键回滚
powershell -File "D:\校园跑定位系统\backup\V2148A_20261125\05-restore\rollback.ps1"
# 应用侧装回官方原版（会再丢一次登录态）
adb install -r "D:\校园跑定位系统\backup\V2148A_20261125\02-apk\uni.UNID654FA4-base.apk"
```

### 用户 B

```powershell
adb -s 10CG3D1B76000AZ shell settings put global wifi_scan_always_enabled 1
adb -s 10CG3D1B76000AZ shell settings put global ble_scan_always_enabled 1
adb -s 10CG3D1B76000AZ shell settings put global assisted_gps_enabled 1
adb -s 10CG3D1B76000AZ shell pm grant uni.UNID654FA4 android.permission.READ_PHONE_STATE
adb -s 10CG3D1B76000AZ shell appops set uni.UNID654FA4 android:change_wifi_state allow
adb -s 10CG3D1B76000AZ uninstall uni.UNID654FA4
```

## 八、给第三个用户复现的步骤

1. 开发者选项 + USB 调试；连接后下拉通知栏把 USB 用途改为「传输文件」
2. 安装两个 APK（`adb install -r -d`），数智体育需先卸载对方设备上的官方版
3. 授予 `mock_location` 与定位权限
4. 执行系统层改造命令（见第二节）
5. 手机端设置：电池 → 两个 App → 允许后台高耗电
6. 打开数智体育，用**该用户自己的**学校账号登录，授予定位权限
7. 在开发者选项里把「选择模拟位置信息应用」设为定位模拟器

## 九、两套环境的差异与风险

| 差异 | 影响 |
|---|---|
| 高通 vs 联发科 | 定位组件不同：A 机是 amap/baidu，B 机是 mediatek LPPe |
| Android 13 vs 16 | 后台限制更严（BAL、freezer），需要 WakeLock + 手机端开关双重保障 |
| B 机未禁用 LPPe | 若出现第二个真实位置点，需禁用 `com.mediatek.location.lppe.main` 并复测 |
| 数智体育 targetSdk 旧 | 在 Android 16 上运行正常，但未来升级不保证 |

## 十、相关文件

| 文件 | 说明 |
|---|---|
| `docs/AMAP_MOCK_BYPASS.md` | 数智体育五处 smali 补丁的详细记录 |
| `docs/install-to-new-phone.ps1` | 一键安装脚本（注意编码） |
| `backup/V2148A_20261125/` | 用户 A 的备份：配置基线、7 个 APK、LocationMocker 数据、回滚脚本 |
| `D:\AndroidDev\work\uni\uni-patched.apk` | 改版数智体育（两台通用） |
| `D:\AndroidDev\work\uni\tracklab.keystore` | 签名证书（密码 123456） |
| `app/build/outputs/apk/debug/app-debug.apk` | 最新 LocationMocker |
