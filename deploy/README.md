# Windows → Android 一键部署系统

把 `LocationMocker` 从 Windows 电脑装到你手机上：**体检 → 构建 → 安装 → 授权 → 设为模拟位置应用 → 启动 → 验证 → 出报告**，全过程一步完成，失败会告诉你是哪一步、为什么、怎么修。

> 本项目仅用于开发、测试和学习。请遵守所在地法律法规及目标应用的服务条款，禁止用于作弊、欺诈或绕过安全机制。

---

## 1. 30 秒上手

1. 手机打开「开发者选项」→ 打开「USB 调试」，用数据线连电脑，手机上点「允许」。
2. 双击 `deploy\一键部署.cmd`（仓库根目录也放了一份同名快捷方式）。
3. 点「刷新设备」→ 选中手机 → 点「一键部署」。

首次使用建议先点「环境体检」：它会告诉你 JDK / Android SDK / adb / 设备哪里没配好，以及怎么修。

```text
deploy\
├── 一键部署.cmd        ← 图形界面入口（推荐）
├── deploy.cmd          ← 命令行入口
├── run-tests.cmd       ← 跑自测（70 项）
├── lmdeploy\           ← 源码
├── logs\               ← 构建日志、GUI 日志
└── reports\            ← 每次部署的 Markdown / JSON 报告
```

---

## 2. 界面说明

| 区域 | 用途 |
|---|---|
| 左上「设备」 | 已连接设备列表；双击某台设备可直接部署到它；支持多选后批量部署 |
| 「刷新设备」「无线连接」「卸载应用」 | 设备管理；无线调试填 `手机IP:5555` |
| 右上「部署步骤」 | 每一步的状态（成功 / 注意 / 失败 / 跳过）、耗时、说明 |
| 右下「运行日志」 | 实时日志，可清空、另存 |
| 底部按钮 | 环境体检、构建 APK、一键部署、仅验证、停止、打开报告目录、保存日志 |

---

## 3. 命令行

```powershell
cd deploy

.\deploy.cmd doctor                 # 环境体检
.\deploy.cmd build                  # 只构建 APK
.\deploy.cmd devices                # 列出设备
.\deploy.cmd connect 192.168.1.23:5555   # 无线调试（已配对过）
.\deploy.cmd pair 192.168.1.23:37831 123456   # Android 11+ 首次配对（配对码用手机上的）
.\deploy.cmd deploy                 # 构建并部署到全部在线设备
.\deploy.cmd deploy --device R58M12345AB        # 只部署到指定设备（可重复）
.\deploy.cmd deploy --skip-build                # 复用上次产物
.\deploy.cmd deploy --apk D:\app-debug.apk      # 直接装指定 APK
.\deploy.cmd deploy --no-launch --no-verify     # 只装不启动、不验证
.\deploy.cmd deploy --uninstall-first           # 先卸载再装
.\deploy.cmd deploy --reinstall                 # 设备上已是同一构建也强制重装
.\deploy.cmd verify                 # 只做部署后验证
.\deploy.cmd uninstall              # 从设备卸载
```

> 同一构建（APK 的 SHA-256 相同）且设备上已安装时，安装步骤会自动跳过，只重做授权/模拟位置/启动/验证，
> 避免国产 ROM 反复弹「安装确认」。要强制重装加 `--reinstall`。

所有子命令都支持 `--json`（供脚本调用）、`--project`（指定仓库路径）、`--java-home` / `--sdk-root` / `--adb`（覆盖自动发现）。

直接用 Python 也行（`python -m lmdeploy ...`，需在 `deploy` 目录或设置 `PYTHONPATH`）。

---

## 4. 部署流水线

| # | 步骤 | 做什么 | 失败时 |
|---|---|---|---|
| 1 | 环境体检 | JDK 17+、SDK 平台、adb、Gradle 缓存、磁盘、中文路径、设备 | 列出 ✗ 项和修复建议，不继续 |
| 2 | 构建 / 定位 APK | 调用项目自带 `gradlew :app:assembleDebug`，读包名/版本/SHA-256 | 转成中文原因：SDK 缺失、JDK 版本、依赖下载失败、Kotlin 编译错误行号 |
| 3 | 选择设备 | `adb devices`，校验在线状态 | 提示 USB 授权 / 离线 / 无线连接方法 |
| 4 | 设备检查 | 型号、Android 版本、API、CPU 架构 | 系统低于 minSdk 26 或架构不支持时直接拦下 |
| 5 | 安装 | `adb install -r -t -g` | 按失败码给建议：签名不一致自动卸载重装、MIUI「USB 安装」、空间不足…… |
| 6 | 授予权限 | 精确定位、粗略定位、通知（Android 13+） | 不可授予的权限自动跳过并标注 |
| 7 | 模拟位置应用 | `appops set <包名> android:mock_location allow` 并回读校验 | 系统忽略时给出手动路径（开发者选项 → 选择模拟位置信息应用） |
| 8 | 启动 | `am start -W`，清空 logcat 后再启动 | 组件找不到时提示 |
| 9 | 部署后验证 | 进程存活 + 崩溃日志扫描 + 截图 | 崩溃时把 logcat 片段写进报告 |

任何一步关键失败，后续步骤标记「跳过」，仍会生成报告——**失败也留证据**。

---

## 5. 报告与日志

- `deploy\reports\deploy-<时间>.md`：给人看，含结论、环境、APK、设备、步骤明细、修复建议、复现命令。
- `deploy\reports\deploy-<时间>.json`：给机器读（`lmdeploy/report/v1`）。
- `deploy\reports\latest.md` / `latest.json`：永远指向最近一次。
- `deploy\reports\screenshots\`：部署后自动截图，确认应用真的起来了。
- `deploy\logs\`：完整 Gradle 构建日志、GUI 日志。

Markdown 带 UTF-8 BOM，双击用记事本打开也不会乱码。

---

## 6. 工具链是怎么找到的

按优先级，找到就用，并在 `doctor` 里显示来源：

| 工具 | 查找顺序 |
|---|---|
| JDK | `--java-home` → `JAVA_HOME` → `<工具根>\jdk\*` → Android Studio JBR → `PATH` |
| SDK | `--sdk-root` → `ANDROID_HOME` → `ANDROID_SDK_ROOT` → `local.properties` 的 `sdk.dir` → `<工具根>\sdk` → `%LOCALAPPDATA%\Android\Sdk` |
| adb | `<SDK>\platform-tools\adb.exe` → `PATH` → `--adb` / `LM_ADB` |
| Gradle | 项目自带 `gradlew`（缓存目录读 `GRADLE_USER_HOME`，否则 `<工具根>\gradle-cache`） |

`<工具根>` 默认 `D:\AndroidDev`，可用环境变量 `LM_TOOL_ROOTS` 覆盖（分号分隔多个）。

---

## 7. 常见问题

**构建报 "Your project path contains non-ASCII characters"**
项目路径含中文（例如 `D:\校园跑定位系统`）。本工具已经内置 `-Pandroid.overridePathCheck=true` 并会在失败时自动重试，无需手工处理。

**安装报 `INSTALL_FAILED_UPDATE_INCOMPATIBLE`**
手机上已有同包名但签名不同的版本。工具会自动卸载后重装；也可以在界面点「卸载应用」。

**安装报 `INSTALL_FAILED_USER_RESTRICTED`**
MIUI/国产系统限制：开发者选项里打开「USB 安装」，关闭「MIUI 优化」后重试。

**安装一直卡住、最后报「安装超时」**
手机上停了「安装确认」界面但屏幕锁着，`adb install` 会一直等到超时（vivo/iQOO 实测）。解锁手机、保持亮屏，
看到确认框点「继续安装」；建议在开发者选项里打开「不锁定屏幕」。同一构建重复部署时工具会自动跳过安装，不会再弹。

**「模拟位置应用」显示为「注意」**
部分系统会忽略 `appops` 设置。手动操作：设置 → 系统 → 开发者选项 → 选择模拟位置信息应用 → 定位模拟器。

**地图不显示 / 搜索失败**
`local.properties` 里 `AMAP_API_KEY` 为空。此项只影响地图功能，不影响构建、安装与定位注入（`doctor` 里显示为警告）。

**无线调试连不上**
手机与电脑要在同一 Wi-Fi。Android 11+ 首次使用要先配对：手机「无线调试」→「使用配对码配对设备」，
记下弹窗里的 `IP:端口` 和 6 位配对码，点界面「配对调试」或执行
`deploy.cmd pair <配对IP:端口> <配对码>`；配对成功后，再用首页显示的 `IP:端口` 点「无线连接」。

---

## 8. 自测

```powershell
cd deploy
.\run-tests.cmd
```

70 项测试，覆盖：编码/超时、工具链发现优先级、adb 输出解析与失败码映射、Gradle 参数与错误诊断、完整部署链路（用假 adb 模拟真机）、重复部署跳过安装、CLI 子命令。`tests\gui_demo.py` 可手工演练界面（虚拟设备）。

> 设计原则：所有外部命令都走 `shell.Runner`，因此测试可以在**没有真机**的情况下验证整条链路；真机验证仍然需要你接上手机跑一次。

---

## 9. 已知限制

- 只覆盖 USB / 无线 adb 部署；不带 USB 驱动安装（Windows 10+ 一般免驱）。
- Release 签名沿用项目现有配置，工具不生成/管理签名证书。
- 模拟位置设置依赖 `appops`，个别定制系统必须手动选一次。
- 首次构建需要联网下载 Gradle 与依赖；缓存命中后约 2 秒。

---

## 10. 验收清单（明早照着点一遍）

- [ ] `deploy\一键部署.cmd` 能打开界面，标题、环境摘要正常显示
- [ ] 「环境体检」显示 JDK / SDK / adb / 设备状态，并给出建议
- [ ] 「构建 APK」成功，日志里出现 APK 路径与 SHA-256
- [ ] 接上手机后「刷新设备」能看到型号与 Android 版本
- [ ] 「一键部署」九步全绿，报告写到 `deploy\reports\latest.md`
- [ ] 手机上应用被自动打开，且「选择模拟位置信息应用」已选中本应用
- [ ] 断开手机再点「一键部署」，报告能说明"没有检测到设备"并给出修复建议
- [ ] `deploy\run-tests.cmd` 全绿
