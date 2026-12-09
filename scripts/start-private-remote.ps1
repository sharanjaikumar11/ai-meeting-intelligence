param(
    [Parameter(Mandatory=$true)][string]$EnvironmentFile
)
$ErrorActionPreference = 'Stop'
$vpn = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
if (-not (Test-Path -LiteralPath $vpn)) { throw 'Install and sign in to Tailscale first.' }
$vpnState = (& $vpn status --json | ConvertFrom-Json)
if ($LASTEXITCODE -ne 0 -or $vpnState.BackendState -ne 'Running') { throw 'Sign in to Tailscale first.' }
$dns = $vpnState.Self.DNSName.TrimEnd('.')
if (-not $dns.EndsWith('.ts.net')) { throw 'Expected a Tailscale HTTPS DNS name.' }
$env:MEETING_PUBLIC_ORIGIN = "https://$dns"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    docker compose --env-file $EnvironmentFile -f compose.yaml -f compose.remote.yaml up -d --build
    if ($LASTEXITCODE -ne 0) { throw 'Authenticated deployment startup failed.' }
    & $vpn serve --bg http://127.0.0.1:8001
    if ($LASTEXITCODE -ne 0) { throw 'Tailscale Serve needs attention; remote access is not confirmed.' }
    Write-Host "Private address: $env:MEETING_PUBLIC_ORIGIN"
    Write-Host 'Use your individual app login. Users also need authorized Tailscale access.'
}
finally { Pop-Location }
