$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot 'contextbridge\powershell\ContextBridge.ps1'
$profileDir = Split-Path -Parent $PROFILE
if (-not (Test-Path $profileDir)) { New-Item -ItemType Directory -Path $profileDir -Force | Out-Null }
if (-not (Test-Path $PROFILE)) { New-Item -ItemType File -Path $PROFILE -Force | Out-Null }
$marker = '# ContextBridge terminal integration'
$content = Get-Content $PROFILE -Raw
if ($content -notmatch [regex]::Escape($marker)) { Add-Content -Path $PROFILE -Value "`n$marker`n. '$source'`n" }
Write-Host "Installed. Restart PowerShell, then set `$env:CONTEXTBRIDGE_PROJECT to your project ID." -ForegroundColor Green
