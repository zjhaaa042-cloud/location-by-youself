# ============================================================
# 给新手机安装：LocationMocker + 改版数智体育
# 用法：
#   pwsh -File install-to-new-phone.ps1                 # 自动选唯一设备
#   pwsh -File install-to-new-phone.ps1 -Serial XXXX    # 指定序列号
# ============================================================
param(
    [string]$Adb = 'D:\AndroidDev\sdk\platform-tools\adb.exe',
    [string]$Serial = '',
    [string]$MockerApk = 'D:\校园跑定位系统\app\build\outputs\apk\debug\app-debug.apk',
    [string]$UniApk    = 'D:\AndroidDev\work\uni\uni-patched.apk',
    [string]$UniPackage = 'uni.UNID654FA4',
    [string]$MockerPackage = 'com.example.locationmocker'
)

$ErrorActionPreference = 'Continue'

function Say($text) { Write-Host $text }

# ---------- 1. 设备 ----------
Say "=== 1. 检测设备"
$raw = & $Adb devices 2>&1
$ready = @($raw | Where-Object { $_ -match '\sdevice$' } | ForEach-Object { ($_ -split '\s+')[0] })
if ($ready.Count -eq 0) {
    Say "  没有处于 device 状态的设备。请插线并在手机上允许 USB 调试。"
    exit 1
}
if ($Serial -eq '') {
    if ($ready.Count -gt 1) {
        Say "  检测到多台设备：$($ready -join ', ')，请用 -Serial 指定"
        exit 1
    }
    $Serial = $ready[0]
}
Say "  使用设备: $Serial"

$model = (& $Adb -s $Serial shell getprop ro.product.model 2>&1) -join ''
$brand = (& $Adb -s $Serial shell getprop ro.product.brand 2>&1) -join ''
$sdk   = (& $Adb -s $Serial shell getprop ro.build.version.sdk 2>&1) -join ''
$rel   = (& $Adb -s $Serial shell getprop ro.build.version.release 2>&1) -join ''
$abis  = (& $Adb -s $Serial shell getprop ro.product.cpu.abilist 2>&1) -join ''
Say "  机型: $brand $model   Android $rel (SDK $sdk)"
Say "  ABI : $abis"

$supported = ($abis -match 'arm64-v8a') -or ($abis -match 'armeabi-v7a')
if (-not $supported) {
    Say "  注意：该机 ABI 不含 arm64-v8a / armeabi-v7a，APK 可能装不上"
}

# ---------- 2. 检查 APK ----------
Say "`n=== 2. 检查安装包"
foreach ($pair in @(@('LocationMocker', $MockerApk), @('改版数智体育', $UniApk))) {
    if (-not (Test-Path $pair[1])) {
        Say "  缺失: $($pair[0]) -> $($pair[1])"
        exit 1
    }
    $h = (Get-FileHash $pair[1] -Algorithm SHA256).Hash
    Say ("  {0,-12} {1,12:N0} bytes  sha256={2}" -f $pair[0], (Get-Item $pair[1]).Length, $h.Substring(0,16))
}

# ---------- 3. 卸载官方版数智体育 ----------
Say "`n=== 3. 处理已装的数智体育"
$installedUni = (& $Adb -s $Serial shell "pm list packages $UniPackage" 2>&1) -join ''
if ($installedUni -match [regex]::Escape($UniPackage)) {
    $sig = (& $Adb -s $Serial shell "dumpsys package $UniPackage | grep -m1 'lastUpdateTime'" 2>&1) -join ''
    Say "  已安装 $UniPackage（$sig）"
    Say "  改版签名与官方不同，必须先卸载。卸载会清空该机的登录态。"
    $r = & $Adb -s $Serial uninstall $UniPackage 2>&1
    Say "  卸载结果: $r"
} else {
    Say "  未安装 $UniPackage，可直接装"
}

# ---------- 4. 安装 ----------
Say "`n=== 4. 安装"
foreach ($pair in @(@($MockerPackage, $MockerApk), @($UniPackage, $UniApk))) {
    $pkg = $pair[0]; $apk = $pair[1]
    Say "  安装 $pkg ..."
    $out = & $Adb -s $Serial install -r -d $apk 2>&1
    Say ("    " + (($out | Select-Object -Last 2) -join ' '))
    $chk = (& $Adb -s $Serial shell "pm list packages $pkg" 2>&1) -join ''
    if ($chk -match [regex]::Escape($pkg)) {
        Say "    ✓ 已安装"
    } else {
        Say "    ✗ 未检测到，安装失败"
    }
}

# ---------- 5. 权限与后台策略 ----------
Say "`n=== 5. 授予模拟定位权限"
& $Adb -s $Serial shell "appops set $MockerPackage android:mock_location allow" 2>&1 | Out-Null
$op = (& $Adb -s $Serial shell "appops get $MockerPackage android:mock_location" 2>&1) -join ' '
Say "  mock_location: $($op.Trim())"

Say "`n=== 6. 电池优化白名单"
foreach ($pkg in @($MockerPackage, $UniPackage)) {
    & $Adb -s $Serial shell "dumpsys deviceidle whitelist +$pkg" 2>&1 | Out-Null
}
$wl = (& $Adb -s $Serial shell "dumpsys deviceidle whitelist" 2>&1) | Select-String -Pattern "$MockerPackage|$UniPackage"
Say (($wl | ForEach-Object { "  " + $_.ToString().Trim() }) -join "`n")

# ---------- 7. 汇总 ----------
Say "`n=== 7. 手机端还需手动完成"
Say "  1) 设置 → 开发者选项 → 选择模拟位置信息应用 → 选「定位模拟器」"
Say "  2) 设置 → 电池 → 定位模拟器 → 允许后台高耗电"
Say "  3) 设置 → 电池 → 数智体育 → 允许后台高耗电"
Say "  4) 打开数智体育，用学校账号登录（改版签名需重新登录）"
Say "  5) 首次运行数智体育时，授予定位权限（精确位置 + 允许后台）"
Say "`n完成。"
