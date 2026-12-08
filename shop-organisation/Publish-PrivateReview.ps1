function Publish-PrivateReview([string]$Python, [string]$Gallery, [string]$Work) {
    $tail = Get-Command tailscale.exe -ErrorAction SilentlyContinue
    $ts = if ($tail) { $tail.Source } else { Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe' }
    if (-not (Test-Path -LiteralPath $ts -PathType Leaf)) { throw 'Tailscale CLI is unavailable.' }
    $status = (& $ts status --json | Out-String) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $status.BackendState -ne 'Running' -or -not $status.Self.DNSName) {
        throw 'Tailscale is not connected on this computer.'
    }
    $dns = $status.Self.DNSName.TrimEnd('.')
    if ($dns -notmatch '^[a-z0-9][a-z0-9.-]*\.ts\.net$') { throw 'Could not verify a tailnet HTTPS hostname.' }
    $before = (& $ts serve status --json | Out-String) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Cannot verify the existing Serve configuration.' }
    $port = @('10000','8443') | Where-Object {
        $candidate = $_
        (-not $before.TCP -or -not $before.TCP.PSObject.Properties[$candidate]) -and
        (-not $before.AllowFunnel -or -not @($before.AllowFunnel.PSObject.Properties |
            Where-Object { $_.Name -like "*:${candidate}" -and $_.Value }).Count)
    } | Select-Object -First 1
    if (-not $port) { throw 'No free private Serve port. Existing Tailscale routes were preserved.' }

    $readyFile = Join-Path $Work 'gallery-server.json'
    $serverScript = Join-Path $PSScriptRoot 'serve_review.py'
    $serverErr = Join-Path $Work 'gallery-stderr.txt'
    $serverOut = Join-Path $Work 'gallery-stdout.txt'
    $server = Start-Process -FilePath $Python -ArgumentList ('-u "{0}" "{1}" "{2}"' -f $serverScript,$Gallery,$readyFile) `
        -RedirectStandardOutput $serverOut -RedirectStandardError $serverErr -WindowStyle Hidden -PassThru
    $configured = $false
    $verified = $false
    try {
        for ($i = 0; $i -lt 40 -and -not (Test-Path -LiteralPath $readyFile); $i++) {
            if ($server.HasExited) { throw 'The local gallery server exited.' }
            if ($i % 20 -eq 0) { Report 'Waiting for the loopback gallery server' }
            Start-Sleep -Milliseconds 250
        }
        $ready = Get-Content -LiteralPath $readyFile -Raw | ConvertFrom-Json
        $backend = "http://127.0.0.1:$($ready.port)"
        $local = Invoke-WebRequest -UseBasicParsing -Uri ($backend + $ready.route) -TimeoutSec 10
        if ($local.StatusCode -ne 200 -or $local.Content -notmatch 'Shop section review') {
            throw 'Local gallery readback failed.'
        }
        Run-AuditStep 'Configure private Tailscale Serve' $ts @('serve','--bg',"--https=$port",$backend)
        $configured = $true
        $state = (& $ts serve status --json | Out-String) | ConvertFrom-Json
        $endpoint = "${dns}:$port"
        if ($LASTEXITCODE -ne 0 -or -not $state.Web -or -not $state.Web.PSObject.Properties[$endpoint] -or
            ($state.AllowFunnel -and @($state.AllowFunnel.PSObject.Properties |
                Where-Object { $_.Name -like "*:$port" -and $_.Value }).Count)) {
            throw 'Private Serve route or Funnel state could not be verified.'
        }
        $link = "https://$endpoint$($ready.route)"
        $publicRoot = "https://$endpoint/"
        try {
            $null = Invoke-WebRequest -UseBasicParsing -Uri $publicRoot -TimeoutSec 10 -ErrorAction Stop
            throw 'The gallery endpoint unexpectedly answered without the private link.'
        } catch {
            if (-not $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 404) { throw }
        }
        $remote = Invoke-WebRequest -UseBasicParsing -Uri $link -TimeoutSec 15
        if ($remote.StatusCode -ne 200 -or $remote.Content -cne $local.Content) { throw 'Tailscale HTTPS readback failed.' }
        $verified = $true
        Report "Private phone link: $link"
        Report "Verified HTTPS readback, no Funnel on port $port, and 404 without the private link. Keep the link private."
        Report "To close later: & '$ts' serve --https=$port off; Stop-Process -Id $($server.Id)"
    } finally {
        if (-not $verified) {
            if ($configured) {
                try { Run-AuditStep 'Remove the Serve route created by this run' $ts @('serve',"--https=$port",'off') }
                catch { Report "Could not remove this run's route: $($_.Exception.Message)" }
            }
            if (-not $server.HasExited) { Stop-Process -Id $server.Id -ErrorAction SilentlyContinue }
        }
        foreach ($file in @($serverOut,$serverErr)) {
            if (Test-Path -LiteralPath $file) { Get-Content -LiteralPath $file | ForEach-Object { Write-Host $_ } }
        }
    }
}
