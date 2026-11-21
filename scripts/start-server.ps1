param([switch]$Lan, [int]$Port = 8765)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
& (Join-Path $PSScriptRoot 'check-storage.ps1')
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path $python)) { throw 'Create .venv and install requirements.txt first; see README.' }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { throw "Port $Port already has a listener. Reuse the existing receiver or choose another port." }
$data = Join-Path $root 'data'
New-Item -ItemType Directory -Force $data | Out-Null
$tokenFile = Join-Path $data '.token'
if (!(Test-Path $tokenFile)) {
    $token = & $python -c 'import secrets; print(secrets.token_urlsafe(32))'
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate pairing token.' }
    Set-Content -LiteralPath $tokenFile -Value $token -NoNewline
}
$env:WALKMAP_TOKEN = (Get-Content -LiteralPath $tokenFile -Raw).Trim()
$env:WALKMAP_DATA = $data
$bindAddress = if ($Lan) { '0.0.0.0' } else { '127.0.0.1' }
if ($Lan) { Write-Warning 'Trusted local network only: this prototype uses HTTP. Do not expose it to the internet.' }
$process = Start-Process -FilePath $python -ArgumentList @('-m','server','--host',$bindAddress,'--port',"$Port") -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $data 'server.stdout.log') -RedirectStandardError (Join-Path $data 'server.stderr.log') -PassThru
$process.Id | Set-Content -LiteralPath (Join-Path $data 'server.pid')
Remove-Item Env:WALKMAP_TOKEN
Write-Output "Receiver process: $($process.Id). Dashboard: http://127.0.0.1:$Port"
Write-Output 'Pair via scripts/connect-phone.ps1. Dashboard token is in ignored data/.token.'
