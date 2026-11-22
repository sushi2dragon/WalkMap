# Run with pwsh -NoProfile -File tests/test_connect_phone.ps1 on a Windows laptop with a private IPv4.
$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot '../scripts/connect-phone.ps1'
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
    $_.AddressState -eq 'Preferred' -and
        $_.IPAddress -match '^(?:10\.|172\.(?:1[6-9]|2\d|3[01])\.|192\.168\.)'
} | Select-Object -First 1).IPAddress
if (!$ip) { throw 'The fixture needs a preferred private IPv4 address on this Windows host.' }

function Assert-Condition($condition, $message) {
    if (!$condition) { throw $message }
}

$scratch = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
$tokenPath = Join-Path $scratch '.token'
$record = Join-Path $scratch 'calls.txt'
$adb = Join-Path $scratch 'adb.ps1'
$token = 'synthetic_pairing_token_1234'
$http = $null
$fixtureAdbLog = $record
$fixtureToken = $token
$fixturePort = $null
$common = @{ AdbPath = $adb; DataDirectory = $scratch }
try {
    New-Item -ItemType Directory $scratch | Out-Null
    Set-Content -LiteralPath $tokenPath -Value $token -NoNewline
    @'
Add-Content -LiteralPath $fixtureAdbLog -Value (($args | ForEach-Object {
    if ($_ -ceq $fixtureToken) { '<fixture-token>' } else { $_ }
}) -join ' ')
$global:LASTEXITCODE = 0
switch ($args -join ' ') {
    'devices' { 'List of devices attached'; 'fixture device'; 'other unauthorized' }
    '-s fixture reverse --list' { 'usb tcp:1 tcp:2'; "usb tcp:$fixturePort tcp:$fixturePort" }
    { $_ -like '* shell am start *' } { "fixture simulates echoing $fixtureToken" }
}
'@ | Set-Content -LiteralPath $adb

    foreach ($invalid in '8.8.8.8', '127.0.0.1', '192.168.1.256', '172.32.0.1', '192.168.01.1', '::1') {
        $caught = try { & $scriptPath @common -Wireless -Address $invalid; '' } catch { $_.ToString() }
        Assert-Condition ($caught -like 'Specify the laptop private IPv4 address*') "Invalid address accepted: $invalid"
    }
    Assert-Condition (!(Test-Path -LiteralPath $record)) 'ADB ran before address validation.'

    $output = & $scriptPath @common
    $usb = Get-Content -LiteralPath $record
    Assert-Condition (!(($output -join ' ') -match $token)) 'USB output included the fixture token.'
    Assert-Condition ($usb -contains '-s fixture reverse tcp:8765 tcp:8765') 'USB did not set up reverse.'
    Assert-Condition ($usb -contains '-s fixture shell am start -n com.walkmap.app/.MainActivity --es server_url http://127.0.0.1:8765 --es auth_token <fixture-token>') 'USB launch arguments differ.'
    Clear-Content -LiteralPath $record

    $http = Start-Job -ArgumentList $ip, $token -ScriptBlock {
        param($ip, $expected)
        $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Parse($ip), 0)
        $listener.Start()
        try {
            $listener.LocalEndpoint.Port
            for ($index = 0; $index -lt 2; $index++) {
                $client = $listener.AcceptTcpClient()
                try {
                    $client.ReceiveTimeout = 5000
                    $stream = $client.GetStream()
                    $reader = [IO.StreamReader]::new($stream)
                    $target = $reader.ReadLine()
                    $authenticated = $false
                    while ($header = $reader.ReadLine()) {
                        if ($header -ceq "Authorization: Bearer $expected") { $authenticated = $true }
                    }
                    $status = if ($target -eq 'GET /api/sessions HTTP/1.1' -and $authenticated) {
                        '200 OK'
                    } else {
                        '401 Unauthorized'
                    }
                    $data = [Text.Encoding]::ASCII.GetBytes("HTTP/1.1 $status`r`nContent-Length: 0`r`nConnection: close`r`n`r`n")
                    $stream.Write($data, 0, $data.Length)
                } finally {
                    $client.Dispose()
                }
            }
        } finally {
            $listener.Stop()
        }
    }

    for ($index = 0; !$fixturePort -and $index -lt 50; $index++) {
        $fixturePort = Receive-Job $http
        if (!$fixturePort) { Start-Sleep -Milliseconds 200 }
    }
    Assert-Condition ([bool]$fixturePort) 'The fixture receiver did not start.'
    Set-Content -LiteralPath $tokenPath -Value 'wrong_fixture_token_1234' -NoNewline
    $caught = try { & $scriptPath @common -Wireless -Address $ip -Port $fixturePort; '' } catch { $_.ToString() }
    Assert-Condition ($caught -like 'Authenticated receiver check failed*') 'Wireless accepted wrong credentials.'
    Assert-Condition (!(Get-Content -LiteralPath $record)) 'Wireless called adb before authenticating.'

    Set-Content -LiteralPath $tokenPath -Value $token -NoNewline
    $output = & $scriptPath @common -Wireless -Address $ip -Port $fixturePort
    $wireless = Get-Content -LiteralPath $record
    Assert-Condition (!(($output -join ' ') -match $token)) 'Wireless output included the fixture token.'
    Assert-Condition ($wireless -contains "-s fixture reverse --remove tcp:$fixturePort") 'Wireless did not remove reverse.'
    Assert-Condition ($wireless -notcontains "-s fixture reverse tcp:$fixturePort tcp:$fixturePort") 'Wireless added reverse.'
    Assert-Condition ($wireless -contains "-s fixture shell am start -n com.walkmap.app/.MainActivity --es server_url http://$($ip):$fixturePort --es auth_token <fixture-token>") 'Wireless launch arguments differ.'
    Write-Output 'Pairing tests passed.'
} finally {
    if ($http) { Remove-Job $http -Force }
    foreach ($file in $tokenPath, $adb, $record) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
    if (Test-Path -LiteralPath $scratch) { Remove-Item -LiteralPath $scratch }
}
