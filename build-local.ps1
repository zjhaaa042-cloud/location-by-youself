$ErrorActionPreference = 'Stop'
$env:JAVA_HOME = (Get-ChildItem D:\AndroidDev\jdk -Directory | Select-Object -First 1).FullName
$env:ANDROID_HOME = 'D:\AndroidDev\sdk'
$env:GRADLE_USER_HOME = 'D:\AndroidDev\gradle-cache'
$env:PATH = "$env:JAVA_HOME\bin;$env:ANDROID_HOME\platform-tools;$env:PATH"
New-Item -ItemType Directory -Force D:\AndroidDev\tmp | Out-Null
$env:TEMP = 'D:\AndroidDev\tmp'
$env:TMP = $env:TEMP
$env:JAVA_TOOL_OPTIONS = '-Djdk.net.unixdomain.tmpdir=D:/AndroidDev/tmp'
Set-Location $PSScriptRoot
& .\gradlew.bat :app:assembleDebug @args
exit $LASTEXITCODE

