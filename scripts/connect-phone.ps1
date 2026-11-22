<#
.SYNOPSIS
Pairs WalkMap while capture and upload are idle.
.DESCRIPTION
USB uses adb reverse. Wireless pairs over adb once, then uses the laptop LAN address.
#>
param(
    [ValidateRange(1, 65535)][int]$Port = 8765,
    [switch]$Install,
    [switch]$Wireless,
    [string]$Address,
    [string]$AdbPath,
    [string]$DataDirectory
)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (!$AdbPath) { $AdbPath = Join-Path $root '.tools\platform-tools\adb.exe' }
if (!$DataDirectory) { $DataDirectory = Join-Path $root 'data' }

if ($Wireless) {
    $octet = '(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])'
    if ($Address -notmatch "^(?:10\.$octet|172\.(?:1[6-9]|2[0-9]|3[01])|192\.168)\.$octet\.$octet\z") {
        throw 'Specify the laptop private IPv4 address with -Wireless -Address (10/8, 172.16/12 or 192.168/16).'
    }
    if (!(Get-NetIPAddress -AddressFamily IPv4 -IPAddress $Address -ErrorAction SilentlyContinue |
            Where-Object AddressState -eq Preferred)) {
        throw "IPv4 address $Address is not currently assigned to the laptop."
    }
    $endpoint = "http://$($Address):$Port"
} else {
    if ($PSBoundParameters.ContainsKey('Address')) { throw '-Address requires -Wireless.' }
    $endpoint = "http://127.0.0.1:$Port"
}

if (!(Test-Path -LiteralPath $AdbPath -PathType Leaf)) { throw 'Google adb platform tools missing.' }
$token = (Get-Content -LiteralPath (Join-Path $DataDirectory '.token') -Raw).Trim()
# start-server.ps1 generates shell-safe URL tokens for the adb intent.
if ($token -notmatch '\A[A-Za-z0-9_-]{16,}\z') {
    throw 'The receiver token file must contain a URL-safe pairing token of at least 16 characters.'
}

if ($Wireless) {
    # Use a direct request and prohibit redirects before sending the pairing token.
    $request = [System.Net.WebRequest]::Create("$endpoint/api/sessions")
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = 5000
    $request.Headers['Authorization'] = "Bearer $token"
    try {
        $response = $request.GetResponse()
        try {
            if ($response.StatusCode -ne [System.Net.HttpStatusCode]::OK) {
                throw 'Unexpected status from the receiver.'
            }
        } finally {
            $response.Dispose()
        }
    } catch {
        throw "Authenticated receiver check failed at $endpoint. Check that the receiver is listening on the LAN with this data directory."
    }
}

$devices = & $AdbPath devices
$authorized = @($devices | Where-Object { $_ -match '^\S+\s+device\s*$' })
if ($LASTEXITCODE -ne 0 -or $authorized.Count -ne 1) {
    throw 'Connect one authorized Android phone with adb before pairing.'
}
$serial = ($authorized[0] -split '\s+')[0]

if ($Install) {
    $apk = Join-Path $root 'android\build\outputs\apk\debug\WalkMap-debug.apk'
    if (!(Test-Path -LiteralPath $apk -PathType Leaf)) { throw 'Build debug APK first: scripts/build-android.ps1.' }
    & $AdbPath -s $serial install -r $apk
    if ($LASTEXITCODE -ne 0) { throw 'APK installation failed.' }
}

if ($Wireless) {
    # Remove only the mapping for this receiver, if it exists.
    $reverse = & $AdbPath -s $serial reverse --list
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect USB reverse mappings.' }
    if ($reverse -match "(?:^|\s)tcp:$Port\s+\S+\s*$") {
        & $AdbPath -s $serial reverse --remove "tcp:$Port"
        if ($LASTEXITCODE -ne 0) { throw 'Could not remove the USB reverse mapping.' }
    }
} else {
    & $AdbPath -s $serial reverse "tcp:$Port" "tcp:$Port"
    if ($LASTEXITCODE -ne 0) { throw 'USB reverse tunnel failed.' }
}

# The installed debug app reads these extras when creating its Activity.
$launchOutput = & $AdbPath -s $serial shell am start -n com.walkmap.app/.MainActivity --es server_url $endpoint --es auth_token $token 2>$null
if ($LASTEXITCODE -ne 0 -or $launchOutput -match '^\s*(?:Error|Exception)\b') {
    throw 'Could not open WalkMap.'
}
if ($Wireless) {
    Write-Output "On the phone, confirm Receiver URL is $endpoint. If WalkMap was already open, enter the URL and receiver token manually."
    Write-Output 'Enable Allow cleartext on trusted LAN, unplug USB, and tap Check receiver on the phone.'
} else {
    Write-Output 'WalkMap opened. Confirm the Receiver URL and token before you start a capture.'
}
