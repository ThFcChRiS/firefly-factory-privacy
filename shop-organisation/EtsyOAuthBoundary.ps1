# Dot-sourced only by the local read bridge. Resource requests stay on its GET guard.
function Reset-EtsyAuthBoundary {
    $script:authFile = $null
    $script:authOriginal = $null
    $script:authDigest = $null
    $script:authAccessToken = $null
    $script:authRefreshToken = $null
    $script:authRefreshAttempted = $false
}

function Get-EtsyStoreFile([string]$Path) {
    $file = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if ($file -isnot [IO.FileInfo] -or $file.FullName.StartsWith('\\') -or $file.Length -gt 65536) {
        throw 'The OAuth store is not a bounded existing filesystem file.'
    }
    $entry = $file
    while ($null -ne $entry) {
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'The OAuth store uses a redirected path.'
        }
        $entry = if ($entry -is [IO.FileInfo]) { $entry.Directory } else { $entry.Parent }
    }
    $file
}

function Get-Content {
    [CmdletBinding(DefaultParameterSetName='Path')]
    param(
        [Parameter(Mandatory,Position=0,ParameterSetName='Path')][string]$Path,
        [Parameter(Mandatory,ParameterSetName='LiteralPath')][string]$LiteralPath,
        [switch]$Raw, [string]$Encoding
    )
    if (-not $script:expectedEtsyRequest) {
        Microsoft.PowerShell.Management\Get-Content @PSBoundParameters
        return
    }
    $script:etsyPhase = 'read-existing-credential'
    $file = Get-EtsyStoreFile $(if ($LiteralPath) { $LiteralPath } else { $Path })
    if ($script:authFile -and $file.FullName -ine $script:authFile) {
        throw 'The GET function attempted to use another credential file.'
    }
    $arguments = @{LiteralPath=$file.FullName; Raw=$true}
    if ($Encoding) { $arguments.Encoding = $Encoding }
    $digest = (Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath $file.FullName).Hash
    $rawText = Microsoft.PowerShell.Management\Get-Content @arguments
    if ((Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath $file.FullName).Hash -ne $digest) {
        throw 'The credential file changed during the read.'
    }
    $parsed = ConvertFrom-Json -InputObject $rawText
    if (-not ($parsed.refresh_token -is [string] -and $parsed.refresh_token) -or
        -not ($parsed.access_token -is [string] -and $parsed.access_token)) {
        throw 'The existing credential store does not expose the expected OAuth JSON fields.'
    }
    $script:authFile = $file.FullName
    $script:authDigest = $digest
    $script:authOriginal = $parsed
    if ($Raw) { $rawText } else { $rawText -split '\r?\n' }
}

function Assert-EtsyRefresh([uri]$Uri, $Body, [string]$ContentType) {
    if (-not $script:expectedEtsyRequest -or -not $script:authFile -or $script:authRefreshAttempted -or
        $Uri.Scheme -cne 'https' -or $Uri.Host -notin @('api.etsy.com','openapi.etsy.com') -or
        -not $Uri.IsDefaultPort -or $Uri.UserInfo -or $Uri.Query -or $Uri.Fragment -or
        $Uri.AbsolutePath -cne '/v3/public/oauth/token' -or
        ($ContentType -and $ContentType -notmatch '^application/x-www-form-urlencoded(?:\s*;\s*charset=[a-z0-9-]+)?$')) {
        throw 'Blocked OAuth refresh outside the approved request boundary.'
    }
    $form = $Body
    if ($Body -is [string]) {
        $form = @{}
        foreach ($pair in ($Body -split '&')) {
            $parts = $pair -split '=',2
            if ($parts.Count -ne 2 -or $form.ContainsKey($parts[0])) { throw 'Invalid OAuth refresh form.' }
            $form[$parts[0]] = [uri]::UnescapeDataString($parts[1].Replace('+',' '))
        }
    }
    if ($form -isnot [Collections.IDictionary] -or $form.Count -ne 3 -or
        $form.grant_type -cne 'refresh_token' -or -not ($form.client_id -is [string] -and $form.client_id) -or
        $form.refresh_token -cne $script:authOriginal.refresh_token) {
        throw 'OAuth refresh must use the existing stored refresh token and the standard three-field form.'
    }
    if ((Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath $script:authFile).Hash -ne $script:authDigest) {
        throw 'The credential file changed before refresh.'
    }
    $script:authRefreshAttempted = $true
}

function Save-EtsyRefreshProof($Response) {
    if (-not ($Response.access_token -is [string] -and $Response.access_token) -or
        -not ($Response.refresh_token -is [string] -and $Response.refresh_token)) {
        throw 'The OAuth endpoint did not return a refreshable token pair.'
    }
    $script:authAccessToken = $Response.access_token
    $script:authRefreshToken = $Response.refresh_token
}

function Add-Member {
    [CmdletBinding(DefaultParameterSetName='Typed')]
    param(
        [Parameter(Mandatory,ValueFromPipeline)][object]$InputObject,
        [Parameter(Mandatory,Position=0,ParameterSetName='Typed')][ValidateSet('NoteProperty')][string]$MemberType,
        [Parameter(Mandatory,Position=1,ParameterSetName='Typed')][string]$Name,
        [Parameter(Mandatory,Position=2,ParameterSetName='Typed')][AllowNull()][object]$Value,
        [Parameter(Mandatory,ParameterSetName='Note')][string]$NotePropertyName,
        [Parameter(Mandatory,ParameterSetName='Note')][AllowNull()][object]$NotePropertyValue,
        [switch]$Force, [switch]$PassThru
    )
    process {
        if (-not $script:authAccessToken -or $InputObject.access_token -cne $script:authAccessToken -or
            $InputObject.refresh_token -cne $script:authRefreshToken) {
            throw 'OAuth note properties may only be added to the verified refresh response.'
        }
        Microsoft.PowerShell.Utility\Add-Member @PSBoundParameters
    }
}

function Set-Content {
    [CmdletBinding(DefaultParameterSetName='Path')]
    param(
        [Parameter(Mandatory,Position=0,ParameterSetName='Path')][string]$Path,
        [Parameter(Mandatory,ParameterSetName='LiteralPath')][string]$LiteralPath,
        [Parameter(Mandatory,Position=1,ValueFromPipeline)][string]$Value,
        [ValidateSet('Default','Unicode','BigEndianUnicode','UTF8','UTF7','UTF32','Ascii','OEM')][string]$Encoding,
        [switch]$NoNewline, [switch]$Force
    )
    process {
        $script:etsyPhase = 'persist-refreshed-credential'
        if (-not $script:authFile -or -not $script:authAccessToken) {
            throw 'Credential persistence requires a verified refresh in this request.'
        }
        $file = Get-EtsyStoreFile $(if ($LiteralPath) { $LiteralPath } else { $Path })
        if ($file.FullName -ine $script:authFile -or
            (Microsoft.PowerShell.Utility\Get-FileHash -LiteralPath $file.FullName).Hash -ne $script:authDigest) {
            throw 'Blocked a write outside the unchanged existing credential file.'
        }
        $parsed = ConvertFrom-Json -InputObject $Value
        if ($parsed.access_token -cne $script:authAccessToken -or $parsed.refresh_token -cne $script:authRefreshToken) {
            throw 'Credential JSON does not contain the token pair from the verified refresh response.'
        }
        # Preserve the original client serialization and options, forcing only the path to be literal.
        $arguments = @{LiteralPath=$file.FullName; Value=$Value}
        foreach ($key in @('Encoding','NoNewline','Force')) {
            if ($PSBoundParameters.ContainsKey($key)) { $arguments[$key] = $PSBoundParameters[$key] }
        }
        Microsoft.PowerShell.Management\Set-Content @arguments
        $script:authAccessToken = $null
        $script:authRefreshToken = $null
        [Console]::Error.WriteLine('Etsy OAuth refresh saved to the existing local credential store.')
    }
}
