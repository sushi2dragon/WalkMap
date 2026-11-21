$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
& (Join-Path $PSScriptRoot 'check-storage.ps1')
$gradle = Join-Path $root '.tools\gradle-8.10.2\bin\gradle.bat'
$sdk = Join-Path $root '.tools\android-sdk'
if (!(Test-Path $gradle) -or !(Test-Path (Join-Path $sdk 'platforms\android-35\android.jar'))) { throw 'Install Gradle 8.10.2 and Android SDK 35 under .tools; see planning/SETUP.md.' }
$env:JAVA_HOME = 'C:\Program Files\Android\Android Studio\jbr'
$env:GRADLE_USER_HOME = Join-Path $root '.tools\gradle-cache'
$env:ANDROID_HOME = $sdk
$env:ANDROID_SDK_ROOT = $sdk
$sdkPath = $sdk.Replace('\','/')
Set-Content -LiteralPath (Join-Path $root 'android\local.properties') -Value "sdk.dir=$sdkPath"
& $gradle -p (Join-Path $root 'android') --no-daemon --console=plain assembleDebug
if ($LASTEXITCODE -ne 0) { throw 'Android build failed.' }
$apk = Join-Path $root 'android\build\outputs\apk\debug\WalkMap-debug.apk'
if (!(Test-Path $apk)) { throw 'Gradle returned without the expected APK.' }
Get-Item -LiteralPath $apk | Select-Object FullName,Length
