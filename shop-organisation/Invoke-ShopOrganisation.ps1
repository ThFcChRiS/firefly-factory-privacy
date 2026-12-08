Set-Location -LiteralPath 'H:\OG Downloads\Firefly-Factory-GitHub-Work'
$ErrorActionPreference = 'Stop'
$env:PINTEREST_PRODUCTION = 'HOLD'
$env:ETSY_PRODUCTION = 'HOLD'
$clock = [Diagnostics.Stopwatch]::StartNew()
$work = Join-Path $env:LOCALAPPDATA ('Firefly-Shop-Audit\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$null = New-Item -ItemType Directory -Force -Path $work
$log = if ($env:FIREFLY_BOOTSTRAP_TRANSCRIPT) { $env:FIREFLY_BOOTSTRAP_TRANSCRIPT } else { Join-Path $work 'transcript.txt' }

function Report([string]$Message) {
    Write-Host ('[{0:hh\:mm\:ss}] {1}' -f $clock.Elapsed, $Message)
}

function Run-AuditStep([string]$Name, [string]$Executable, [string[]]$CommandArguments) {
    Report $Name
    $payload = @{Program = $Executable; Arguments = $CommandArguments; Directory = (Get-Location).Path}
    $job = Start-Job -ArgumentList $payload -ScriptBlock {
        param($payload)
        $ErrorActionPreference = 'Continue'
        Set-Location -LiteralPath $payload.Directory -ErrorAction Stop
        $nativeArguments = @($payload.Arguments)
        & $payload.Program @nativeArguments 2>&1 | ForEach-Object { [string]$_ }
        if ($LASTEXITCODE -ne 0) { throw "Command exited with code $LASTEXITCODE." }
    }
    try {
        $heartbeat = $clock.Elapsed.TotalSeconds + 10
        do {
            Receive-Job -Job $job *>&1 | ForEach-Object { Write-Host ([string]$_) }
            if ($clock.Elapsed.TotalSeconds -ge $heartbeat) {
                Report "Still running: $Name"
                $heartbeat = $clock.Elapsed.TotalSeconds + 10
            }
            if ($job.State -in @('NotStarted','Running')) { Start-Sleep -Milliseconds 350 }
        } while ($job.State -in @('NotStarted','Running'))
        Receive-Job -Job $job *>&1 | ForEach-Object { Write-Host ([string]$_) }
        if ($job.State -ne 'Completed') { throw "$Name failed. See $log." }
    } finally {
        Remove-Job -Job $job -Force
    }
}

Start-Transcript -LiteralPath $log -Append | Out-Null
try {
    $python = (Get-Command python.exe -ErrorAction Stop).Source
    $probe = & $python -c "import importlib.util, sys; from zoneinfo import available_timezones; print('ready' if sys.version_info >= (3, 10) and importlib.util.find_spec('PIL') and 'Europe/London' in available_timezones() else 'missing')"
    Report "Pillow: $probe"
    if ($probe -ne 'ready') {
        Run-AuditStep 'Prepare local virtual environment' $python @('-m','venv',(Join-Path $work 'venv'))
        $python = Join-Path $work 'venv\Scripts\python.exe'
        Run-AuditStep 'Install the existing showcase dependencies' $python @('-m','pip','--disable-pip-version-check','--no-input','install','Pillow','tzdata')
    }
    if ($env:FIREFLY_LOCAL_INTEGRATION -eq '1') {
        $inputs = Join-Path $work 'inputs'
        $acquire = @('-u',(Join-Path $PSScriptRoot 'local_integration.py'),
            '--firefly-root',(Get-Location).Path,'--output',$inputs,
            '--powershell',(Join-Path $PSHOME 'powershell.exe'),
            '--checkpoint',(Join-Path $env:LOCALAPPDATA 'Firefly-Shop-Audit\catalogue-checkpoint.json'))
        Run-AuditStep 'Acquire and enrich the current read-only Etsy catalogue' $python $acquire
    }
    if ($env:FIREFLY_SECTION_DECISIONS -and $env:FIREFLY_LOCAL_INTEGRATION -ne '1') {
        $audit = $env:FIREFLY_SECTION_AUDIT
        if (-not $audit) { throw 'Set FIREFLY_SECTION_AUDIT to the matching audit.json.' }
        $checklist = Join-Path $work 'manual-bulk-edit.csv'
        Run-AuditStep 'Validate owner decisions and generate the exact manual checklist' $python @(
            '-u',(Join-Path $PSScriptRoot 'assign.py'),'--audit',$audit,'--decisions',$env:FIREFLY_SECTION_DECISIONS,
            '--manual',$checklist
        )
        Report "Checklist: $checklist"
    } else {
        $catalogue = if ($env:FIREFLY_LOCAL_INTEGRATION -eq '1') {
            Join-Path $inputs 'catalogue.json'
        } else { $env:FIREFLY_CATALOGUE }
        if (-not $catalogue -and $env:FIREFLY_LOCAL_INTEGRATION -ne '1') {
            $drive = 'G:\My Drive\Firefly Factory\Cloud Handover\Pinterest'
            $candidate = Get-ChildItem -LiteralPath $drive -Directory -ErrorAction SilentlyContinue |
                Where-Object {
                    (Test-Path -LiteralPath (Join-Path $_.FullName 'COMPLETE.json')) -and
                    (Test-Path -LiteralPath (Join-Path $_.FullName 'catalogue.json'))
                } | Sort-Object Name -Descending | Select-Object -First 1
            if ($candidate) { $catalogue = $candidate.FullName }
        }
        if (-not $catalogue) { $catalogue = Read-Host 'Path to the verified catalogue or completed Firefly export' }
        $details = $env:FIREFLY_LISTING_DETAILS
        $adapter = $env:FIREFLY_READ_ADAPTER
        if ($env:FIREFLY_LOCAL_INTEGRATION -eq '1') {
            $details = Join-Path $inputs 'listing-details.json'
            $adapter = $null
        }
        if (-not $details -and -not $adapter) { $details = Read-Host 'Path to the existing Firefly read-only listing-detail JSON' }
        if ([bool]$details -eq [bool]$adapter) { throw 'Provide exactly one listing-detail JSON or existing Firefly read adapter.' }
        $review = Join-Path $work 'owner-review'
        $auditArguments = @('-u',(Join-Path $PSScriptRoot 'audit.py'),'--catalogue',$catalogue,'--output',$review)
        if ($details) { $auditArguments += @('--details',$details) }
        if ($adapter) { $auditArguments += @('--read-adapter',$adapter) }
        if ($env:FIREFLY_PRIOR_403) { $auditArguments += @('--prior-403',$env:FIREFLY_PRIOR_403) }
        Run-AuditStep 'Build the private 148-listing owner audit' $python $auditArguments
        Report "Owner approval gate. Open $(Join-Path $review 'index.html') in a browser."
        Report "Mapping and commercial findings: $(Join-Path $review 'proposed-mapping.csv')"
        if ($env:FIREFLY_LOCAL_INTEGRATION -eq '1') {
            try {
                . (Join-Path $PSScriptRoot 'Publish-PrivateReview.ps1')
                Publish-PrivateReview $python (Join-Path $review 'index.html') $work
            } catch {
                Report "Local gallery is complete. Phone access could not be verified: $($_.Exception.Message)"
                throw
            }
        }
    }
} catch {
    Report $_.Exception.Message
    throw
} finally {
    Report "Transcript: $log"
    Stop-Transcript | Out-Null
    try { Set-Clipboard -Value (Get-Content -LiteralPath $log -Raw) }
    catch { Write-Warning "Clipboard unavailable. Transcript saved at $log." }
}
