[CmdletBinding(DefaultParameterSetName = 'Review')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Review')]
    [string]$Candidates,

    [Parameter(Mandatory, ParameterSetName = 'Review')]
    [string]$SourceImages,

    [Parameter(Mandatory, ParameterSetName = 'Finish')]
    [string]$Decisions,

    [Parameter(Mandatory)]
    [string]$WorkDirectory,

    [string]$Catalogue,
    [string]$Phase33,
    [string]$CompletedExport,
    [string]$Python = 'python',

    [Parameter(ParameterSetName = 'Finish')]
    [string]$Drive = 'G:\My Drive\Firefly Factory\Cloud Handover\Pinterest',

    [Parameter(Mandatory, ParameterSetName = 'Finish')]
    [string]$PagesBase,

    [Parameter(ParameterSetName = 'Finish')]
    [string]$VerificationToken
)

$ErrorActionPreference = 'Stop'
if (@($Catalogue, $Phase33, $CompletedExport).Where({ $_ }).Count -ne 1) {
    throw 'Pass exactly one of -Catalogue, -Phase33 or -CompletedExport.'
}
$env:PINTEREST_PRODUCTION = 'HOLD'
$env:ETSY_PRODUCTION = 'HOLD'
$work = (New-Item -ItemType Directory -Force -Path $WorkDirectory).FullName
$review = Join-Path $work 'owner-review'
$command = Join-Path $PSScriptRoot 'launch_p3.py'
$pythonExe = $Python
$dependencyCheck = "import sys; assert sys.version_info >= (3, 10); import PIL; from zoneinfo import ZoneInfo; ZoneInfo('Europe/London')"
& $pythonExe -c "import sys; assert sys.version_info >= (3, 10)"
if ($LASTEXITCODE -ne 0) { throw 'Python 3.10 or newer is required.' }

& $pythonExe -c $dependencyCheck
if ($LASTEXITCODE -ne 0) {
    $venv = Join-Path $work '.venv'
    $pythonExe = Join-Path $venv 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
        & $Python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw 'Python virtual environment setup failed.' }
    }
    & $pythonExe -c $dependencyCheck
    if ($LASTEXITCODE -ne 0) {
        & $pythonExe -m pip --disable-pip-version-check --no-input install Pillow tzdata
        if ($LASTEXITCODE -ne 0) { throw 'Pillow and tzdata installation failed.' }
        & $pythonExe -c $dependencyCheck
        if ($LASTEXITCODE -ne 0) { throw 'Python dependency validation failed.' }
    }
}

$launchArgs = if ($Catalogue) {
    @('--catalogue', $Catalogue)
} elseif ($Phase33) {
    @('--phase33', $Phase33)
} else {
    @('--completed-export', $CompletedExport)
}

if ($PSCmdlet.ParameterSetName -eq 'Review') {
    & $pythonExe $command review @launchArgs --candidates $Candidates --source $SourceImages --review $review
} else {
    $zip = Join-Path $work 'elowen-p3-pages.zip'
    $finishArgs = @('--decisions', $Decisions, '--drive', $Drive, '--base', $PagesBase, '--output', $zip)
    if ($VerificationToken) { $finishArgs += @('--verification-token', $VerificationToken) }
    & $pythonExe $command finish @launchArgs --review $review @finishArgs
}
if ($LASTEXITCODE -ne 0) { throw "Elowen P3 failed with exit code $LASTEXITCODE." }
