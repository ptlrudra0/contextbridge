$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (Test-Path .env) { Get-Content .env | Where-Object { $_ -match '^\s*[^#][^=]+=.*$' } | ForEach-Object { $k,$v=$_.Split('=',2); [Environment]::SetEnvironmentVariable($k.Trim(),$v.Trim(),'Process') } }
if (-not $env:CONTEXTBRIDGE_PROJECT) { throw 'Set CONTEXTBRIDGE_PROJECT to the project ID shown in the dashboard.' }
& .\.venv\Scripts\python.exe -m contextbridge.agent
