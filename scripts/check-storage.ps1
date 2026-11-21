param([double]$LimitGB = 30, [double]$WarnGB = 25)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$bytes = (Get-ChildItem -LiteralPath $root -Recurse -File -Force -ErrorAction Stop | Measure-Object -Property Length -Sum).Sum
$size = [math]::Round($bytes / 1000000000, 3)
Write-Output "WalkMap total (source, tools, caches, captures): $size GB (decimal)"
if ($bytes -ge $LimitGB * 1000000000) { throw '30 GB project threshold reached. Stop growth and move to the operator-provided SSD.' }
if ($bytes -ge $WarnGB * 1000000000) { Write-Warning 'Approaching 30 GB. Arrange SSD relocation before larger captures or downloads.' }
