param([int]$Port = 8765, [switch]$Install)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$adb = Join-Path $root '.tools\platform-tools\adb.exe'
if (!(Test-Path $adb)) { throw 'Google adb platform tools missing.' }
& $adb get-state
if ($LASTEXITCODE -ne 0) { throw 'Connect one Android phone and accept USB debugging.' }
if ($Install) {
    $apk = Join-Path $root 'android\build\outputs\apk\debug\WalkMap-debug.apk'
    if (!(Test-Path $apk)) { throw 'Build debug APK first: scripts/build-android.ps1.' }
    & $adb install -r $apk
    if ($LASTEXITCODE -ne 0) { throw 'APK installation failed.' }
}
& $adb reverse "tcp:$Port" "tcp:$Port"
if ($LASTEXITCODE -ne 0) { throw 'USB reverse tunnel failed.' }
$token = (Get-Content -LiteralPath (Join-Path $root 'data\.token') -Raw).Trim()
& $adb shell am start -n com.walkmap.app/.MainActivity --es server_url "http://127.0.0.1:$Port" --es auth_token $token | Where-Object { $_ -notmatch 'auth_token' }
if ($LASTEXITCODE -ne 0) { throw 'Could not open WalkMap.' }
Write-Output 'WalkMap opened with local pairing details. Select Radio survey and press Start when ready.'
