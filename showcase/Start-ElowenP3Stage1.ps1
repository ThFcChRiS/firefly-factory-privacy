[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Bundle,
    [Parameter(Mandatory)][string]$Revision,
    [string[]]$SearchRoot = @(),
    [string]$Evidence,
    [string]$Candidates,
    [string]$SourceImages
)

$ErrorActionPreference = 'Stop'
$env:PINTEREST_PRODUCTION = 'HOLD'
$env:ETSY_PRODUCTION = 'HOLD'
$clock = [Diagnostics.Stopwatch]::StartNew()
$work = Join-Path (Join-Path $env:LOCALAPPDATA 'Elowen-P3') (Get-Date -Format 'yyyyMMdd-HHmmss-fff')
$null = New-Item -ItemType Directory -Path $work -Force
$log = Join-Path $work 'stage1-transcript.txt'
$repo = Join-Path $work 'firefly-factory-privacy'
$server = $null
$served = $false
$ready = $false
$tailPort = 8443

function Write-Stage([string]$Message) {
    Write-Host ('[{0:hh\:mm\:ss}] {1}' -f $clock.Elapsed, $Message)
}

function Invoke-Stage([string]$Name, [scriptblock]$Command, [object[]]$Arguments) {
    Write-Stage $Name
    $job = Start-Job -ScriptBlock $Command -ArgumentList $Arguments
    try {
        $next = $clock.Elapsed.TotalSeconds + 10
        do {
            Receive-Job -Job $job *>&1 | ForEach-Object { Write-Host ([string]$_) }
            if ($clock.Elapsed.TotalSeconds -ge $next) {
                Write-Stage "Still running: $Name"
                $next = $clock.Elapsed.TotalSeconds + 10
            }
            if ($job.State -in @('NotStarted', 'Running')) { Start-Sleep -Milliseconds 350 }
        } while ($job.State -in @('NotStarted', 'Running'))
        Receive-Job -Job $job *>&1 | ForEach-Object { Write-Host ([string]$_) }
        if ($job.State -ne 'Completed') { throw "$Name failed. See $log." }
    } finally {
        Remove-Job -Job $job -Force
    }
}

$native = {
    param($payload)
    $ErrorActionPreference = 'Continue'
    $commandArgs = @($payload.Arguments)
    & $payload.Executable @commandArgs 2>&1 | ForEach-Object { [string]$_ }
    if ($LASTEXITCODE -ne 0) { throw "Command exited with code $LASTEXITCODE." }
}

function Invoke-NativeStage([string]$Name, [string]$Executable, [string[]]$CommandArgs) {
    Invoke-Stage $Name $native @(@{Executable = $Executable; Arguments = $CommandArgs})
}

Start-Transcript -LiteralPath $log | Out-Null
try {
    $git = (Get-Command git.exe -ErrorAction Stop).Source
    $bundlePath = (Resolve-Path -LiteralPath $Bundle).Path
    Invoke-NativeStage 'Retrieve the exact P3 revision from the supplied Git bundle' $git @(
        'clone', '--quiet', '--branch', 'feat/elowen-pinterest-rss', '--', $bundlePath, $repo
    )
    Set-Location -LiteralPath $repo
    $actual = (& $git rev-parse HEAD 2>&1 | ForEach-Object { [string]$_ }) -join ''
    if ($LASTEXITCODE -ne 0 -or $actual.Trim() -cne $Revision) { throw "Unexpected checkout revision: $actual" }
    Write-Stage "Repository: $repo"
    Write-Stage "Verified revision: $Revision"

    $python = (Get-Command python.exe -ErrorAction Stop).Source
    $tsCommand = Get-Command tailscale.exe -ErrorAction SilentlyContinue
    $ts = if ($tsCommand) { $tsCommand.Source } else { Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe' }
    if (-not (Test-Path -LiteralPath $ts -PathType Leaf)) { throw 'Tailscale CLI was not found.' }

    Invoke-NativeStage 'Check Python 3.10 or newer' $python @('-c','import sys; assert sys.version_info >= (3, 10)')
    $py = $python
    $dependency = & $python -c "import importlib.util as u; from zoneinfo import available_timezones; print('ready' if u.find_spec('PIL') and 'Europe/London' in available_timezones() else 'missing')"
    Write-Stage "Existing gallery dependencies: $dependency"
    if ($LASTEXITCODE -ne 0 -or $dependency -ne 'ready') {
        $py = Join-Path $work '.venv\Scripts\python.exe'
        Invoke-NativeStage 'Prepare a local Python environment' $python @('-m','venv',(Join-Path $work '.venv'))
        Invoke-NativeStage 'Install the gallery dependencies' $py @('-m','pip','--disable-pip-version-check','--no-input','install','Pillow','tzdata')
    }
    $roots = @($SearchRoot) + @(
        'G:\My Drive\Firefly Factory\Cloud Handover\Pinterest',
        'G:\My Drive\Firefly Factory\Cloud Handover',
        'H:\Firefly Factory', 'C:\Firefly Factory', 'C:\Elowen',
        (Join-Path $env:USERPROFILE 'Downloads'),
        (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Firefly Factory'),
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Firefly Factory')
    )
    $inputArgs = @('-u', (Join-Path $repo 'showcase\stage1_inputs.py'), '--output', $work)
    foreach ($root in ($roots | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Container) } | Select-Object -Unique)) {
        $inputArgs += @('--root', (Resolve-Path -LiteralPath $root).Path)
    }
    if ($Evidence) { $inputArgs += @('--evidence', (Resolve-Path -LiteralPath $Evidence).Path) }
    if ($Candidates) { $inputArgs += @('--candidates', (Resolve-Path -LiteralPath $Candidates).Path) }
    if ($SourceImages) { $inputArgs += @('--images', (Resolve-Path -LiteralPath $SourceImages).Path) }
    Invoke-NativeStage 'Locate fresh Firefly evidence and match local listing images' $py $inputArgs
    $inputs = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $work 'stage1-inputs.json') | ConvertFrom-Json
    $review = Join-Path $work 'owner-review'
    Invoke-NativeStage 'Generate the owner approval gallery' $py @(
        '-u', (Join-Path $repo 'showcase\launch_p3.py'), 'review',
        '--catalogue', (Join-Path $work 'stage1-catalogue.json'),
        '--candidates', (Join-Path $work 'stage1-candidates.json'),
        '--source', $inputs.images, '--review', $review
    )

    Write-Stage 'Check the existing Tailscale connection and private Serve slot'
    $status = (& $ts status --json | Out-String) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $status.BackendState -ne 'Running' -or -not $status.Self.DNSName) {
        throw 'Connect Tailscale on this Windows computer before serving the gallery.'
    }
    $dns = $status.Self.DNSName.TrimEnd('.')
    $serveStatus = (& $ts serve status --json | Out-String) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Unable to verify the Tailscale Serve configuration.' }
    $portKey = [string]$tailPort
    if (($serveStatus.TCP -and $serveStatus.TCP.PSObject.Properties[$portKey]) -or
        ($serveStatus.AllowFunnel -and @($serveStatus.AllowFunnel.PSObject.Properties | Where-Object {
            $_.Name -like "*:${tailPort}" -and $_.Value
        }).Count)) { throw "Tailscale port $tailPort is already configured. Use another free port in this launcher or remove the existing mapping deliberately." }

    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    $web = Join-Path $work 'gallery-web'
    $null = New-Item -ItemType Directory -Path $web
    Copy-Item -LiteralPath (Join-Path $review 'index.html') -Destination $web
    Copy-Item -LiteralPath (Join-Path $review 'assets') -Destination $web -Recurse
    $serverOut = Join-Path $work 'gallery.stdout.txt'
    $serverErr = Join-Path $work 'gallery.stderr.txt'
    $server = Start-Process -FilePath $py -ArgumentList "-u -m http.server $port --bind 127.0.0.1" `
        -WorkingDirectory $web -RedirectStandardOutput $serverOut -RedirectStandardError $serverErr -WindowStyle Hidden -PassThru
    $url = "https://${dns}:${tailPort}/index.html"
    $local = "http://127.0.0.1:$port"
    $localReady = $false
    for ($attempt = 0; $attempt -lt 25; $attempt++) {
        if ($server.HasExited) { break }
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "$local/index.html" -TimeoutSec 2
            if ($response.StatusCode -eq 200 -and $response.Content -match 'Pinterest launch review') {
                $localReady = $true
                break
            }
        } catch { Start-Sleep -Milliseconds 400 }
    }
    if (-not $localReady) { throw 'The loopback gallery did not start.' }
    Invoke-NativeStage 'Enable tailnet-only HTTPS via Tailscale Serve' $ts @('serve','--bg',"--https=$tailPort",$local)
    $served = $true
    $serveStatus = (& $ts serve status --json | Out-String) | ConvertFrom-Json
    $authority = "${dns}:${tailPort}"
    if ($LASTEXITCODE -ne 0 -or -not $serveStatus.Web -or
        -not $serveStatus.Web.PSObject.Properties[$authority] -or
        ($serveStatus.AllowFunnel -and $serveStatus.AllowFunnel.PSObject.Properties[$authority] -and
        $serveStatus.AllowFunnel.PSObject.Properties[$authority].Value)) {
        throw 'The private Tailscale Serve route could not be confirmed.'
    }
    $response = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 15
    if ($response.StatusCode -ne 200 -or $response.Content -notmatch 'Pinterest launch review') {
        throw 'The Tailscale URL did not return the approval gallery.'
    }
    $ready = $true
    Write-Stage "Owner approval gate. On your Tailscale-connected phone open $url"
    Write-Stage "Choose images for 20 listings, confirm the batch, and keep the downloaded decision JSON."
    Write-Stage "Local working folder: $work"
    Write-Stage "To close the gallery later: & '$ts' serve --https=$tailPort off; Stop-Process -Id $($server.Id)"
} catch {
    Write-Stage "Stage 1 stopped: $($_.Exception.Message)"
    throw
} finally {
    if (-not $ready) {
        if ($served) { & $ts serve "--https=$tailPort" off 2>&1 | ForEach-Object { Write-Host ([string]$_) } }
        if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id -ErrorAction SilentlyContinue }
    }
    foreach ($file in @($serverOut, $serverErr)) {
        if ($file -and (Test-Path -LiteralPath $file)) {
            Write-Host "Gallery server log: $file"
            Get-Content -LiteralPath $file | ForEach-Object { Write-Host $_ }
        }
    }
    Write-Stage "Transcript will be copied to the clipboard and saved at $log"
    Stop-Transcript | Out-Null
    try { Set-Clipboard -Value (Get-Content -LiteralPath $log -Raw) }
    catch { Write-Warning "Clipboard unavailable. Transcript saved at $log." }
}
