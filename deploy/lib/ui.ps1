# UI 自动化辅助函数（供 deploy.ps1 调用）
# 依赖：全局变量 $Adb、$Serial 已设置

function Get-UiDump {
    <# 抓取当前界面层级，返回 XmlDocument；失败返回 $null #>
    $remote = '/data/local/tmp/ui_dump.xml'
    $local = Join-Path $env:TEMP 'dsh_ui_dump.xml'
    & $Adb -s $Serial shell "uiautomator dump $remote" 2>&1 | Out-Null
    if (Test-Path $local) { Remove-Item $local -Force -EA SilentlyContinue }
    & $Adb -s $Serial pull $remote $local 2>&1 | Out-Null
    & $Adb -s $Serial shell "rm -f $remote" 2>&1 | Out-Null
    if (-not (Test-Path $local)) { return $null }
    try {
        $txt = [System.IO.File]::ReadAllText($local, [System.Text.Encoding]::UTF8) -replace "`r?`n", ''
        $doc = New-Object System.Xml.XmlDocument
        $doc.LoadXml($txt)
        return $doc
    } catch { return $null }
}

function Get-BoundsCenter {
    <# 把 "[x1,y1][x2,y2]" 转成中心坐标 #>
    param([string]$Bounds)
    if ($Bounds -match '\[(\d+),(\d+)\]\[(\d+),(\d+)\]') {
        $x1 = [int]$matches[1]; $y1 = [int]$matches[2]
        $x2 = [int]$matches[3]; $y2 = [int]$matches[4]
        return @{ X = [int](($x1 + $x2) / 2); Y = [int](($y1 + $y2) / 2); Bounds = $Bounds }
    }
    return $null
}

function Find-UiNode {
    <# 按文本或 content-desc 查找节点，返回 @{X;Y;Bounds;Text} 或 $null #>
    param(
        [string]$Pattern,
        $Doc = $null
    )
    if (-not $Doc) { $Doc = Get-UiDump }
    if (-not $Doc) { return $null }
    foreach ($n in $Doc.SelectNodes('//node')) {
        $t = "$($n.text) $($n.GetAttribute('content-desc'))"
        if ($t -match $Pattern) {
            $c = Get-BoundsCenter -Bounds $n.bounds
            if ($c) { $c.Text = $t.Trim(); return $c }
        }
    }
    return $null
}

function Tap-UiNode {
    <# 点击匹配到的节点，成功返回 $true #>
    param([string]$Pattern, $Doc = $null, [int]$SettleMs = 800)
    $hit = Find-UiNode -Pattern $Pattern -Doc $Doc
    if (-not $hit) { return $false }
    & $Adb -s $Serial shell "input tap $($hit.X) $($hit.Y)" 2>&1 | Out-Null
    Start-Sleep -Milliseconds $SettleMs
    return $true
}

function Scroll-Search {
    <# 在当前页面反复下滚查找文本，找到就点击；最多滚 $MaxScrolls 次 #>
    param(
        [string]$Pattern,
        [int]$MaxScrolls = 6,
        [int]$SettleMs = 700
    )
    for ($i = 0; $i -le $MaxScrolls; $i++) {
        $doc = Get-UiDump
        if ($doc) {
            $hit = Find-UiNode -Pattern $Pattern -Doc $doc
            if ($hit) {
                & $Adb -s $Serial shell "input tap $($hit.X) $($hit.Y)" 2>&1 | Out-Null
                Start-Sleep -Milliseconds $SettleMs
                return $true
            }
        }
        # 向下滚动一屏（从 3/4 处滑到 1/4 处）
        $size = (& $Adb -s $Serial shell "wm size" 2>&1) -join ''
        if ($size -match '(\d+)x(\d+)') {
            $w = [int]$matches[1]; $h = [int]$matches[2]
        } else { $w = 1080; $h = 2400 }
        $cx = [int]($w / 2)
        & $Adb -s $Serial shell "input swipe $cx $([int]($h*0.75)) $cx $([int]($h*0.25)) 350" 2>&1 | Out-Null
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Wait-UiText {
    <# 等待某段文本出现，最多 $TimeoutSec 秒 #>
    param([string]$Pattern, [int]$TimeoutSec = 10)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $doc = Get-UiDump
        if ($doc) {
            $hit = Find-UiNode -Pattern $Pattern -Doc $doc
            if ($hit) { return $hit }
        }
        Start-Sleep -Milliseconds 600
    }
    return $null
}

function Get-DeviceSize {
    $size = (& $Adb -s $Serial shell "wm size" 2>&1) -join ''
    if ($size -match '(\d+)x(\d+)') { return @{ W = [int]$matches[1]; H = [int]$matches[2] } }
    return @{ W = 1080; H = 2400 }
}

function Back-Until {
    <# 连按返回直到匹配到目标页面，最多 $Max 次 #>
    param([string]$Pattern, [int]$Max = 6)
    for ($i = 0; $i -lt $Max; $i++) {
        $doc = Get-UiDump
        if ($doc -and (Find-UiNode -Pattern $Pattern -Doc $doc)) { return $true }
        & $Adb -s $Serial shell "input keyevent KEYCODE_BACK" 2>&1 | Out-Null
        Start-Sleep -Milliseconds 600
    }
    return $false
}
