$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$adb = Join-Path $root '.tools\platform-tools\adb.exe'
if (!(Test-Path $adb)) { throw 'Install Google platform-tools in .tools first.' }
& $adb get-state
if ($LASTEXITCODE -ne 0) { throw 'Connect exactly one phone and approve USB debugging.' }
Write-Output 'Model and Android version:'
& $adb shell getprop ro.product.model
& $adb shell getprop ro.build.version.release
& $adb shell getprop ro.build.version.sdk
Write-Output 'Advertised mapping-related features:'
& $adb shell pm list features | Select-String 'wifi|uwb|bluetooth|sensor.accelerometer|sensor.gyroscope|sensor.compass|camera.ar'
Write-Output 'ARCore package:'
& $adb shell pm list packages com.google.ar.core
