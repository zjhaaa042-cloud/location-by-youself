# ============================================================
# 校园跑模拟定位：一键部署
#
# 用法（在仓库根目录执行）：
#   pwsh -File deploy\deploy.ps1
#   pwsh -File deploy\deploy.ps1 -Serial XXXX
#   pwsh -File deploy\deploy.ps1 -SkipUi      # 只做能自动做的，设置全部交给用户
#
# 脚本会尽量自动完成全部配置；遇到系统限制（如 Android 17 禁止 adb 改 appops）
# 会自动改用界面点击方式补上，仍不行才提示用户手动点。
# ============================================================
param(
    [string]$Adb = '',
    [string]$Serial = '',
    [switch]$SkipUi,
    [switch]$Reinstall
)

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'lib\ui.ps1')

function Say($t, $color = 'Gray') { Write-Host $t -ForegroundColor $color }
function Step($n, $t) { Write-Host "`n=== $n. $t" -ForegroundColor Cyan }
function Ok($t) { Write-Host "  [OK] $t" -ForegroundColor Green }
function Warn($t) { Write-Host "  [!] $t" -ForegroundColor Yellow }
function Fail($t) { Write-Host "  [X] $t" -ForegroundColor Red }

# ---------- 定位 adb ----------
if (-not $Adb) {
    $candidates = @(
        "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe",
        "$env:ANDROID_HOME\platform-tools\adb.exe",
        'D:\AndroidDev\sdk\platform-tools\adb.exe',
        'C:\Android\platform-tools\adb.exe'
    )
    foreach ($c in $candidates) { if (Test-Path $c) { $Adb = $c; break } }
    if (-not $Adb) {
        $cmd = Get-Command adb -ErrorAction SilentlyContinue
        if ($cmd) { $Adb = $cmd.Source }
    }
}
if (-not $Adb -or -not (Test-Path $Adb)) {
    Fail '没找到 adb.exe。请安装 Android SDK Platform-Tools，或加参数 -Adb "路径\adb.exe"'
    exit 1
}
Say "adb: $Adb"

# ---------- 1. 设备 ----------
Step 1 '检测设备'
& $Adb start-server 2>&1 | Out-Null
$ready = @(); $unauth = @()
for ($i = 0; $i -lt 90; $i++) {
    $raw = & $Adb devices 2>&1
    $ready  = @($raw | Where-Object { $_ -match '\sdevice$' } | ForEach-Object { ($_ -split '\s+')[0] })
    $unauth = @($raw | Where-Object { $_ -match '\sunauthorized$' } | ForEach-Object { ($_ -split '\s+')[0] })
    if ($ready.Count -gt 0) { break }
    if ($i -eq 0) {
        if ($unauth.Count -gt 0) { Warn "检测到未授权设备 $($unauth -join ',') —— 请在手机上点「允许 USB 调试」" }
        else { Warn '等待手机连接…请插 USB，并在手机上把 USB 用途改成「传输文件」' }
    }
    Start-Sleep -Seconds 2
}
if ($ready.Count -eq 0) {
    Fail '设备未连接或未授权。请在手机上：1) 下拉通知栏把 USB 用途改成「传输文件」 2) 确认「USB 调试」已开 3) 弹出的授权框点「允许」'
    exit 1
}
if ($Serial -eq '') {
    if ($ready.Count -gt 1) {
        Fail "检测到多台设备：$($ready -join ', ')。请用 -Serial 指定序列号"
        exit 1
    }
    $Serial = $ready[0]
}
if ($ready -notcontains $Serial) {
    Fail "指定设备 $Serial 不在线。当前在线: $($ready -join ', ')"
    exit 1
}
Ok "设备: $Serial"

$script:Adb = $Adb
$script:Serial = $Serial

$brand = (& $Adb -s $Serial shell getprop ro.product.brand 2>&1) -join ''
$model = (& $Adb -s $Serial shell getprop ro.product.model 2>&1) -join ''
$rel   = (& $Adb -s $Serial shell getprop ro.build.version.release 2>&1) -join ''
$sdk   = (& $Adb -s $Serial shell getprop ro.build.version.sdk 2>&1) -join ''
$abis  = (& $Adb -s $Serial shell getprop ro.product.cpu.abilist 2>&1) -join ''
$rom   = ((& $Adb -s $Serial shell getprop ro.miui.ui.version.name 2>&1) -join '').Trim()
if (-not $rom) { $rom = ((& $Adb -s $Serial shell getprop ro.build.version.oplusrom 2>&1) -join '').Trim() }
if (-not $rom) { $rom = ((& $Adb -s $Serial shell getprop ro.vivo.os.version 2>&1) -join '').Trim() }
if (-not $rom) { $rom = 'stock' }

Say "  机型: $brand $model   Android $rel (SDK $sdk)   ROM: $rom"
Say "  ABI : $abis"
if ($abis -notmatch 'arm64-v8a') { Warn '这台不是 arm64，安装包可能装不上' }

# ---------- 2. 安装 ----------
Step 2 '安装应用'
$apks = @(
    @{ Pkg = 'com.example.locationmocker'; Path = (Join-Path $Root 'apk\LocationMocker-1.0.0.apk'); Name = '定位模拟器' },
    @{ Pkg = 'uni.UNID654FA4';             Path = (Join-Path $Root 'apk\uni-2.7.6-patched.apk');  Name = '数智体育（改版）' }
)
foreach ($a in $apks) {
    if (-not (Test-Path $a.Path)) { Fail "缺少安装包: $($a.Path)"; continue }
    $installed = ((& $Adb -s $Serial shell "pm list packages $($a.Pkg)" 2>&1) -join '')
    if ($installed -match [regex]::Escape($a.Pkg) -and -not $Reinstall) {
        Ok "$($a.Name) 已安装"
        continue
    }
    if ($Reinstall -and $installed -match [regex]::Escape($a.Pkg)) {
        & $Adb -s $Serial uninstall $a.Pkg 2>&1 | Out-Null
    }
    # 数智体育签名与官方不同，已装官方版必须先卸
    $out = (& $Adb -s $Serial install -r -d $a.Path 2>&1) -join ' '
    if ($out -match 'Success') { Ok "$($a.Name) 安装完成" }
    elseif ($out -match 'INSTALL_FAILED_UPDATE_INCOMPATIBLE|signatures do not match') {
        Warn "$($a.Name) 与本机已装版本签名冲突，卸载旧版后重装"
        & $Adb -s $Serial uninstall $a.Pkg 2>&1 | Out-Null
        $out2 = (& $Adb -s $Serial install -r -d $a.Path 2>&1) -join ' '
        if ($out2 -match 'Success') { Ok "$($a.Name) 安装完成（已替换旧版）" }
        else { Fail "$($a.Name) 安装失败: $out2" }
    }
    else { Fail "$($a.Name) 安装失败: $out" }
}

# ---------- 3. 系统设置（不需要特殊权限的部分） ----------
Step 3 '系统设置'
foreach ($kv in @(
    @('wifi_scan_always_enabled', '0'),
    @('ble_scan_always_enabled', '0'),
    @('assisted_gps_enabled', '0')
)) {
    & $Adb -s $Serial shell "settings put global $($kv[0]) $($kv[1])" 2>&1 | Out-Null
}
$w = ((& $Adb -s $Serial shell "settings get global wifi_scan_always_enabled" 2>&1) -join '').Trim()
$b = ((& $Adb -s $Serial shell "settings get global ble_scan_always_enabled" 2>&1) -join '').Trim()
$g = ((& $Adb -s $Serial shell "settings get global assisted_gps_enabled" 2>&1) -join '').Trim()
Ok "Wi-Fi 扫描=$w  蓝牙扫描=$b  A-GPS=$g"
& $Adb -s $Serial shell "settings put secure mock_location 1" 2>&1 | Out-Null

# ---------- 4. 电池白名单 ----------
Step 4 '电池优化白名单'
foreach ($pkg in 'com.example.locationmocker', 'uni.UNID654FA4') {
    & $Adb -s $Serial shell "dumpsys deviceidle whitelist +$pkg" 2>&1 | Out-Null
}
$wl = (& $Adb -s $Serial shell "dumpsys deviceidle whitelist" 2>&1) | Select-String -Pattern 'locationmocker|UNID654FA4'
if ($wl) { Ok '已加入系统电池白名单' } else { Warn '系统白名单未生效，稍后用界面补' }

# ---------- 5. 运行时权限（先试 adb，失败走界面） ----------
Step 5 '运行时权限'
$grantOk = $true
foreach ($perm in 'ACCESS_FINE_LOCATION', 'ACCESS_COARSE_LOCATION', 'POST_NOTIFICATIONS') {
    $r = (& $Adb -s $Serial shell "pm grant com.example.locationmocker android.permission.$perm" 2>&1) -join ' '
    if ($r -match 'SecurityException|Exception') { $grantOk = $false; break }
}
if ($grantOk) { Ok '定位/通知权限已通过 adb 授予' }
else { Warn 'adb 无法授予运行时权限（新系统限制），改用界面授权' }

# ---------- 6. mock 位置（先试 adb，失败走界面） ----------
Step 6 '模拟位置授权'
$mockOk = $false
$r = (& $Adb -s $Serial shell "appops set com.example.locationmocker android:mock_location allow" 2>&1) -join ' '
if ($r -notmatch 'SecurityException|Exception') {
    $chk = ((& $Adb -s $Serial shell "appops get com.example.locationmocker android:mock_location" 2>&1) -join ' ')
    if ($chk -match 'allow') { $mockOk = $true; Ok '模拟位置权限已通过 adb 授予' }
}
if (-not $mockOk) { Warn 'adb 无法改 appops（Android 17+ 限制），改用开发者选项界面设置' }

# ---------- 7. 界面自动化补全 ----------
if (-not $SkipUi -and (-not $mockOk -or -not $grantOk)) {
    Step 7 '界面自动化补全设置'
    Say '  提示：期间请不要操作手机，让脚本自己点'

    # 7.1 打开开发者选项，找「选择模拟位置应用」
    if (-not $mockOk) {
        & $Adb -s $Serial shell "am start -a android.settings.APPLICATION_DEVELOPMENT_SETTINGS" 2>&1 | Out-Null
        Start-Sleep -Seconds 2
        $found = Scroll-Search -Pattern '选择模拟位置|Select mock location|模拟位置信息应用' -MaxScrolls 8
        if ($found) {
            Ok '已打开「选择模拟位置」列表'
            Start-Sleep -Milliseconds 800
            $picked = Scroll-Search -Pattern '定位模拟器|LocationMocker' -MaxScrolls 4
            if ($picked) {
                Ok '已选择「定位模拟器」'
                $mockOk = $true
            } else { Warn '列表里没找到「定位模拟器」，请手动选一下' }
        } else {
            Warn '开发者选项里没找到该条目（可能被 ROM 改名）'
            Say  '  请手动：设置 → 系统/更多设置 → 开发者选项 → 选择模拟位置 → 定位模拟器'
        }
        & $Adb -s $Serial shell "input keyevent KEYCODE_BACK" 2>&1 | Out-Null
        Start-Sleep -Milliseconds 500
    }

    # 7.2 拉起 App，处理权限弹窗
    if (-not $grantOk) {
        & $Adb -s $Serial shell "monkey -p com.example.locationmocker -c android.intent.category.LAUNCHER 1" 2>&1 | Out-Null
        Start-Sleep -Seconds 4
        $allowed = 0
        for ($i = 0; $i -lt 6; $i++) {
            $doc = Get-UiDump
            if (-not $doc) { break }
            $hit = Find-UiNode -Pattern '^允许$|^Allow$|使用应用时允许|仅在使用中允许|精确位置' -Doc $doc
            if ($hit) {
                & $Adb -s $Serial shell "input tap $($hit.X) $($hit.Y)" 2>&1 | Out-Null
                $allowed++
                Start-Sleep -Milliseconds 900
            } else { break }
        }
        if ($allowed -gt 0) { Ok "已自动点掉 $allowed 个权限弹窗" }
        else { Warn '没检测到权限弹窗，可能已授权或需手动' }

        # 再验一次 adb 是否已经能读到权限状态
        $doc = Get-UiDump
        if ($doc) {
            $zero = Find-UiNode -Pattern '0\.000000, 0\.000000' -Doc $doc
            if ($zero) { Warn 'App 仍显示 0,0 坐标 —— 定位权限可能还没给全' }
        }
    }
}

# ---------- 8. 厂商后台策略（尽量自动化） ----------
Step 8 '后台保活检查'
$pkg = 'com.example.locationmocker'
# 打开应用详情页，能点到的都点一遍
& $Adb -s $Serial shell "am start -a android.settings.APPLICATION_DETAILS_SETTINGS -d package:$pkg" 2>&1 | Out-Null
Start-Sleep -Seconds 2
$batteryClicked = $false
foreach ($p in '电池|耗电|省电|电量') {
    if (Scroll-Search -Pattern $p -MaxScrolls 2) { $batteryClicked = $true; break }
}
if ($batteryClicked) {
    Start-Sleep -Seconds 1
    foreach ($p in '不限制|无限制|允许后台|允许后台活动|Unrestricted') {
        if (Scroll-Search -Pattern $p -MaxScrolls 2) { Ok '已尝试设置省电策略为「不限制」'; break }
    }
} else { Warn '没进入电池设置页，请手动：设置 → 电池 → 定位模拟器 → 不限制' }
& $Adb -s $Serial shell "input keyevent KEYCODE_BACK" 2>&1 | Out-Null

# ---------- 9. 验证 ----------
Step 9 '验证'
$override = (& $Adb -s $Serial shell "dumpsys location | grep 'mock provider override' | tail -3" 2>&1) -join "`n"
$mockVal = ((& $Adb -s $Serial shell "appops get com.example.locationmocker android:mock_location" 2>&1) -join ' ') -replace '\s+', ' '
Say "  mock_location : $mockVal"
if ($override.Trim()) { Say "  provider override:`n$override" } else { Warn '还没有 mock provider override（需要 App 里点开始模拟后才会出现）' }

$realCount = ((& $Adb -s $Serial shell "dumpsys location | grep 'Location\[' | grep 'satellites=' | grep -v 'mock'" 2>&1) | Measure-Object -Line).Lines
if ($realCount -eq 0) { Ok '真实位置 0 条' } else { Warn "检测到 $realCount 条非 mock 位置，可能有真实定位源" }

# ---------- 10. 汇总 ----------
Write-Host @"

============================================================
部署完成
============================================================
设备    : $brand $model  (Android $rel)
序列号  : $Serial
模拟位置: $(if ($mockOk) { '已授权' } else { '待手动设置' })
定位权限: $(if ($grantOk) { '已授予' } else { '已尝试通过界面授权' })

接下来在手机上：
  1. 打开「定位模拟器」→ 选「跑道」→ 点「开始模拟」
  2. 打开「数智体育」→ 用学校账号登录 → 课外锻炼 → 跑步
  3. 跑步过程中不要停止定位模拟器，否则会出现第二个真实位置点

常见问题：
  - 数智体育提示更新 → 一律点「下次再说」，更新会覆盖改版
  - 里程一直 0.00 → 检查定位模拟器是否在跑、数智体育定位权限是否允许
  - 出现两个位置点 → 说明有真实定位源没堵住，回到第 3/8 步复查
============================================================
"@ -ForegroundColor Cyan
