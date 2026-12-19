# ContextBridge PowerShell integration. Logs accepted command text only when it passes a basic secret filter.
# Command output, keystrokes, and terminal screen contents are never captured.
$script:CBApi = if ($env:CONTEXTBRIDGE_LOCAL_API) { $env:CONTEXTBRIDGE_LOCAL_API } else { 'http://127.0.0.1:8765' }
$script:CBProject = $env:CONTEXTBRIDGE_PROJECT
if (-not $script:CBProject) { Write-Warning 'Set $env:CONTEXTBRIDGE_PROJECT to a ContextBridge project ID to enable terminal capture.' }

function Send-ContextBridgeTerminalEvent {
    param([string]$CommandLine)
    if (-not $script:CBProject -or [string]::IsNullOrWhiteSpace($CommandLine)) { return }
    if ($CommandLine.Length -gt 1200 -or $CommandLine -match '(?i)(password|passwd|token|secret|api[_-]?key|authorization|bearer|private[_-]?key)\s*[:=]|\bsk-[A-Za-z0-9_-]{12,}|-----BEGIN .*PRIVATE KEY-----') { return }
    if ($CommandLine -match '(?i)^\s*(clear|cls|exit|quit|history|Get-History)\s*$') { return }
    $normalized = $CommandLine -replace '\s+', ' '
    $titleText = $normalized.Substring(0, [Math]::Min(100, $normalized.Length))
    $payload = @{
        project = $script:CBProject
        source = 'powershell'
        title = 'Terminal: ' + $titleText
        body = "Shell: PowerShell`nWorking directory: $((Get-Location).Path)`nCommand: $CommandLine"
        tags = 'terminal,powershell,command'
    } | ConvertTo-Json -Depth 4
    try { Invoke-RestMethod -Uri "$script:CBApi/api/activity" -Method Post -ContentType 'application/json' -Body $payload -TimeoutSec 2 | Out-Null } catch { }
}

if (Get-Module -ListAvailable -Name PSReadLine) {
    Import-Module PSReadLine -ErrorAction SilentlyContinue
    Set-PSReadLineOption -CommandValidationHandler {
        param([string]$commandLine)
        Send-ContextBridgeTerminalEvent -CommandLine $commandLine
        return $true
    }
}
Write-Host 'ContextBridge terminal capture enabled (command text only; sensitive-looking commands are skipped).' -ForegroundColor Cyan
