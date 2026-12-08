param(
    [Parameter(Mandatory)][string]$FireflyRoot,
    [switch]$InspectOnly
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$env:PINTEREST_PRODUCTION = 'HOLD'
$env:ETSY_PRODUCTION = 'HOLD'
Set-Location -LiteralPath $FireflyRoot
$decoder = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $decoder
[Console]::OutputEncoding = $decoder

function Read-SourceAst([string]$Path) {
    $tokens = $null
    $problems = $null
    $tree = [System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$tokens, [ref]$problems)
    if ($problems.Count) { throw "Cannot parse $Path; first error is at line $($problems[0].Extent.StartLineNumber)." }
    $tree
}

function Get-NamedArgument($Command, [string[]]$Names) {
    for ($i = 1; $i -lt $Command.CommandElements.Count; $i++) {
        $element = $Command.CommandElements[$i]
        if ($element -is [System.Management.Automation.Language.CommandParameterAst] -and
            $element.ParameterName -in $Names) {
            if ($element.Argument) { return $element.Argument }
            if ($i + 1 -lt $Command.CommandElements.Count) { return $Command.CommandElements[$i + 1] }
        }
    }
}

function Get-StorageArgument($Command) {
    $path = Get-NamedArgument $Command @('Path','LiteralPath')
    if ($path) { return $path }
    if ($Command.CommandElements.Count -gt 1 -and
        $Command.CommandElements[1] -isnot [System.Management.Automation.Language.CommandParameterAst]) {
        return $Command.CommandElements[1]
    }
}

function Get-OAuthShapeIssues($Definition) {
    $commands = @($Definition.FindAll({
        param($x) $x -is [System.Management.Automation.Language.CommandAst]
    }, $true))
    $reads = @($commands | Where-Object { $_.GetCommandName() -eq 'Get-Content' })
    $writes = @($commands | Where-Object { $_.GetCommandName() -eq 'Set-Content' })
    $posts = @()
    foreach ($command in ($commands | Where-Object { $_.GetCommandName() -in @('Invoke-RestMethod','Invoke-WebRequest') })) {
        $method = Get-NamedArgument $command @('Method')
        $uri = Get-NamedArgument $command @('Uri')
        if (-not $uri) { $uri = Get-StorageArgument $command }
        $line = $command.Extent.StartLineNumber
        if ($method -and ($method -isnot [System.Management.Automation.Language.StringConstantExpressionAst] -or
            $method.Value -notin @('GET','POST'))) {
            "Unsupported HTTP method at source line $line; use the original explicit GET or OAuth POST."
            continue
        }
        if ($method.Value -eq 'POST') {
            $posts += $command
            if ($command.GetCommandName() -ne 'Invoke-RestMethod' -or
                -not (Get-NamedArgument $command @('Body')) -or
                ($uri -is [System.Management.Automation.Language.StringConstantExpressionAst] -and
                 $uri.Value -cnotmatch '^https://(?:api|openapi)\.etsy\.com/v3/public/oauth/token$')) {
                "Unsupported OAuth POST endpoint or form at source line $line."
            }
            [Console]::Error.WriteLine("Line ${line}: OAuth POST, limited to the Etsy token endpoint and refresh form.")
        } else {
            if ($uri -is [System.Management.Automation.Language.StringConstantExpressionAst] -and
                $uri.Value -cmatch '^https?://' -and
                $uri.Value -cnotmatch '^https://(?:api|openapi)\.etsy\.com/v3/application/') {
                "Unsupported Etsy resource URI at source line $line."
            }
            [Console]::Error.WriteLine("Line ${line}: resource GET, limited to the requested Etsy API route.")
        }
    }
    if ($posts.Count -or $writes.Count) {
        $readPaths = @($reads | ForEach-Object { Get-StorageArgument $_ } | ForEach-Object { $_.Extent.Text })
        if ($posts.Count -ne 1 -or $writes.Count -ne 1 -or $readPaths.Count -eq 0) {
            'Unsupported OAuth sequence: expected one refresh POST and one JSON write with an existing store read.'
        }
        foreach ($write in $writes) {
            $target = Get-StorageArgument $write
            if (-not $target -or $target.Extent.Text -cnotin $readPaths) {
                "Unsupported credential destination at source line $($write.Extent.StartLineNumber): the read and write must use the same path expression."
            } else {
                [Console]::Error.WriteLine("Line $($write.Extent.StartLineNumber): credential write uses the same path expression as its read.")
            }
        }
    }
}

function Get-CompatibilityIssues($Node, [switch]$OAuthFunction) {
    $allowed = @('Join-Path','Split-Path','Resolve-Path','Test-Path','Get-Item','Get-Content',
        'ConvertFrom-Json','ConvertTo-Json','Import-Clixml','ConvertTo-SecureString','ConvertFrom-SecureString',
        'Start-Sleep','Get-Date','Write-Output','Write-Verbose','Write-Warning','Write-Debug','Write-Host','Out-Null',
        'Invoke-RestMethod','Invoke-WebRequest')
    if ($OAuthFunction) { $allowed += @('Add-Member','Set-Content') }
    $methods = @('Trim','TrimStart','TrimEnd','StartsWith','EndsWith','Contains','ContainsKey','Replace',
        'ToString','ToLowerInvariant','ToUpperInvariant','ReadAllText','ReadAllBytes','GetEnvironmentVariable',
        'EscapeDataString','UnescapeDataString','FromBase64String','GetString','GetBytes','Min','Max','Pow',
        'SecureStringToBSTR','PtrToStringBSTR','ZeroFreeBSTR')
    foreach ($part in $Node.FindAll({
        param($x)
        $x -is [System.Management.Automation.Language.CommandAst] -or
        $x -is [System.Management.Automation.Language.InvokeMemberExpressionAst] -or
        $x -is [System.Management.Automation.Language.FileRedirectionAst] -or
        $x -is [System.Management.Automation.Language.TypeExpressionAst]
    }, $true)) {
        $line = $part.Extent.StartLineNumber
        if ($part -is [System.Management.Automation.Language.FileRedirectionAst]) {
            "File redirection is outside the GET bridge at source line $line."
        }
        if ($part -is [System.Management.Automation.Language.CommandAst]) {
            $name = $part.GetCommandName()
            if ($part.InvocationOperator -ne 'Unknown' -or $name -notin $allowed) {
                "Unsupported command in the local GET bootstrap or function at source line $line."
            }
        }
        if ($part -is [System.Management.Automation.Language.TypeExpressionAst] -and
            $part.TypeName.FullName -notin @('IO.File','System.IO.File','Environment','System.Environment',
                'Uri','System.Uri','Convert','System.Convert','Math','System.Math',
                'Text.Encoding','System.Text.Encoding','Runtime.InteropServices.Marshal',
                'System.Runtime.InteropServices.Marshal')) {
            "Unsupported static type in the local GET bridge at source line $line."
        }
        if ($part -is [System.Management.Automation.Language.InvokeMemberExpressionAst] -and
            ($part.Member -isnot [System.Management.Automation.Language.StringConstantExpressionAst] -or
             $part.Member.Value -notin $methods)) {
            "Unsupported method in the local GET bootstrap or function at source line $line."
        }
    }
}

function RootVariable($Node) {
    if ($Node -is [System.Management.Automation.Language.IndexExpressionAst]) {
        return (RootVariable $Node.Target)
    }
    if ($Node -is [System.Management.Automation.Language.VariableExpressionAst]) {
        $Node.VariablePath.UserPath -replace '^(script|local|global):',''
    }
}

function Assert-ApprovedGet([uri]$Uri, [string]$Method) {
    $shopPath = '/v3/application/shops/67777227'
    $approved = ($Uri.AbsolutePath -ceq "$shopPath/sections" -and -not $Uri.Query) -or
        ($Uri.AbsolutePath -ceq "$shopPath/listings/active" -and $Uri.Query -match '^\?limit=100&offset=[0-9]{1,3}$') -or
        ($Uri.AbsolutePath -cmatch '^/v3/application/listings/[1-9][0-9]*(?:/images|/inventory)?$' -and -not $Uri.Query)
    if ($Uri.PathAndQuery -cne $script:expectedEtsyRequest -or $Method -ne 'GET' -or $Uri.Scheme -cne 'https' -or
        $Uri.Host -notin @('openapi.etsy.com','api.etsy.com') -or -not $Uri.IsDefaultPort -or
        $Uri.UserInfo -or $Uri.Fragment -or -not $approved) {
        throw 'Blocked an Etsy request outside the approved GET routes.'
    }
}

function Invoke-RestMethod {
    [CmdletBinding()]
    param([Parameter(Mandatory,Position=0)][uri]$Uri, [string]$Method='Get', [hashtable]$Headers,
          [int]$TimeoutSec=0, [string]$ContentType, [string]$UserAgent, [switch]$UseBasicParsing, $Body)
    if ($Method -eq 'POST') {
        Assert-EtsyRefresh $Uri $Body $ContentType
        $response = Microsoft.PowerShell.Utility\Invoke-RestMethod @PSBoundParameters -MaximumRedirection 0
        Save-EtsyRefreshProof $response
        return $response
    }
    Assert-ApprovedGet $Uri $Method
    if ($PSBoundParameters.ContainsKey('Body')) { throw 'Etsy resource GET requests cannot carry a body.' }
    Microsoft.PowerShell.Utility\Invoke-RestMethod @PSBoundParameters -MaximumRedirection 0
}

function Invoke-WebRequest {
    [CmdletBinding()]
    param([Parameter(Mandatory)][uri]$Uri, [string]$Method='Get', [hashtable]$Headers,
          [int]$TimeoutSec=0, [string]$ContentType, [string]$UserAgent, [switch]$UseBasicParsing)
    Assert-ApprovedGet $Uri $Method
    $PSBoundParameters['UseBasicParsing'] = $true
    Microsoft.PowerShell.Utility\Invoke-WebRequest @PSBoundParameters -MaximumRedirection 0
}

. (Join-Path $PSScriptRoot 'EtsyOAuthBoundary.ps1')
$script:expectedEtsyRequest = $null
Reset-EtsyAuthBoundary
try {
    $activePath = Join-Path $FireflyRoot 'batches\pinterest-p2-20261206\read_active.ps1'
    $originalPath = Join-Path $FireflyRoot 'scripts\Christmas-Prepublication-Audit.ps1'
    $active = Read-SourceAst $activePath
    $original = Read-SourceAst $originalPath
    $defs = @($original.FindAll({
        param($x)
        $x -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $x.Name -eq 'EtsyGet'
    }, $true))
    if ($defs.Count -ne 1) { throw 'Expected one EtsyGet function in the original script.' }
    $definition = $defs[0]
    $calls = @($active.FindAll({
        param($x)
        $x -is [System.Management.Automation.Language.CommandAst] -and $x.GetCommandName() -eq 'EtsyGet'
    }, $true))
    $params = if ($definition.Parameters) { $definition.Parameters } else { $definition.Body.ParamBlock.Parameters }
    $paramNames = @($params | ForEach-Object { $_.Name.VariablePath.UserPath })
    [Console]::Error.WriteLine("Inspected read_active.ps1 (EtsyGet call lines: $($calls.Extent.StartLineNumber -join ', ')); original EtsyGet starts at line $($definition.Extent.StartLineNumber); parameters: $($paramNames -join ', ').")
    $issues = @(Get-CompatibilityIssues $definition -OAuthFunction)
    $issues += @(Get-OAuthShapeIssues $definition)
    $nested = @($definition.Body.FindAll({
        param($x) $x -is [System.Management.Automation.Language.FunctionDefinitionAst]
    }, $true))
    foreach ($helper in $nested) {
        $issues += "Unsupported nested function at source line $($helper.Extent.StartLineNumber)."
    }
    $style = $env:FIREFLY_ETSY_PATH_STYLE
    $arguments = @($calls | ForEach-Object { $_.CommandElements | Select-Object -Skip 1 } |
        ForEach-Object { $_.Extent.Text })
    $apiOrigin = if ($arguments -match 'https://api\.etsy\.com/v3/application/') {
        'https://api.etsy.com'
    } else { 'https://openapi.etsy.com' }
    if (-not $style) {
        if ($arguments -match 'https://(?:openapi|api)\.etsy\.com/v3/application/') { $style = 'full' }
        elseif ($arguments -match '/v3/application/shops/') { $style = 'application' }
        elseif ($arguments -match '/shops/') { $style = 'relative' }
        else { $issues += 'The December 6 call does not show a literal route shape. Set FIREFLY_ETSY_PATH_STYLE after reviewing the local call.' }
    }
    if ($style -notin @('full','application','relative') -or $paramNames.Count -ne 1) {
        $issues += 'The locally inspected EtsyGet signature or route style is unsupported.'
    }

    # Select only top-level assignments that EtsyGet reads, plus their dependencies.
    # The acquisition loop and unrelated Christmas script body are never executed.
    $localNames = @($paramNames) + @($definition.FindAll({
        param($x) $x -is [System.Management.Automation.Language.AssignmentStatementAst]
    }, $true) | ForEach-Object { RootVariable $_.Left })
    $needed = @($definition.FindAll({
        param($x) $x -is [System.Management.Automation.Language.VariableExpressionAst]
    }, $true) | ForEach-Object { RootVariable $_ } | Where-Object { $_ -and $_ -notin $localNames })
    $firstCall = if ($calls.Count) { ($calls | Select-Object -First 1).Extent.StartOffset } else { 0 }
    $bootstrap = if ($env:FIREFLY_ETSY_BOOTSTRAP) {
        (Read-SourceAst $env:FIREFLY_ETSY_BOOTSTRAP).EndBlock.Statements
    } else {
        @($original.EndBlock.Statements | Where-Object { $_.Extent.EndOffset -le $definition.Extent.StartOffset }) +
            @($active.EndBlock.Statements | Where-Object { $_.Extent.EndOffset -le $firstCall })
    }
    $assignments = @($bootstrap | Where-Object {
        $_ -is [System.Management.Automation.Language.AssignmentStatementAst] -and (RootVariable $_.Left)
    })
    $selected = @()
    for ($i = $assignments.Count - 1; $i -ge 0; $i--) {
        $statement = $assignments[$i]
        $name = RootVariable $statement.Left
        if ($name -notin $needed) { continue }
        $issues += @(Get-CompatibilityIssues $statement)
        $selected = @($statement) + $selected
        $needed += @($statement.Right.FindAll({
            param($x) $x -is [System.Management.Automation.Language.VariableExpressionAst]
        }, $true) | ForEach-Object { RootVariable $_ })
    }

    if ($issues.Count) {
        foreach ($issue in ($issues | Select-Object -Unique)) { [Console]::Error.WriteLine($issue) }
        throw 'Blocked local EtsyGet preflight; no provider calls or credential writes were made.'
    }
    [Console]::Error.WriteLine('Validated the entire EtsyGet function and selected setup assignments. Runtime guards verify GET destinations, the OAuth token endpoint and the existing credential file.')
    if ($InspectOnly) { exit 0 }

    # Preserve script-relative paths used by the reviewed bootstrap assignments.
    if ($env:FIREFLY_ETSY_BOOTSTRAP) { $bootstrapPath = $env:FIREFLY_ETSY_BOOTSTRAP } else { $bootstrapPath = $activePath }
    foreach ($statement in $selected) {
        $PSCommandPath = $statement.Extent.File
        if (-not $PSCommandPath) { $PSCommandPath = $bootstrapPath }
        $PSScriptRoot = Split-Path -Parent $PSCommandPath
        $null = . ([scriptblock]::Create($statement.Extent.Text))
    }
    $null = . ([scriptblock]::Create($definition.Extent.Text))
    [Console]::Error.WriteLine("Loaded EtsyGet and $($selected.Count) read-only setup assignments. No audit script was executed.")
    [Console]::Out.WriteLine('{"ready":true}')

    while ($null -ne ($request = [Console]::ReadLine())) {
        if ($request -notmatch '^/v3/application/(?:shops/67777227/(?:sections|listings/active\?limit=100&offset=[0-9]{1,3})|listings/[1-9][0-9]*(?:/images|/inventory)?)$') {
            throw 'Blocked a request outside the shop audit GET routes.'
        }
        $route = switch ($style) {
            'full' { "$apiOrigin$request" }
            'relative' { $request.Substring('/v3/application'.Length) }
            default { $request }
        }
        Reset-EtsyAuthBoundary
        $script:expectedEtsyRequest = $request
        try {
            $reply = EtsyGet $route 3>$null 4>$null 5>$null 6>$null
            if ($reply -is [Microsoft.PowerShell.Commands.WebResponseObject]) { $reply = $reply.Content }
            if ($reply -is [string]) { $reply = $reply | ConvertFrom-Json }
            if ($null -eq $reply -or $reply -is [array]) { throw 'Expected one JSON object.' }
            [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{result=$reply} -Depth 60 -Compress))
        } catch {
            $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
            $reason = $_.Exception.Message
            if ($reason -match '^(Blocked (OAuth refresh|an Etsy request|a write)|The OAuth store|The existing credential store|The credential file changed|OAuth refresh must|Credential persistence requires|Credential JSON does not|OAuth note properties)') {
                [Console]::Error.WriteLine($reason)
            }
            [Console]::Error.WriteLine("Existing EtsyGet failed on $request (HTTP $code; $($_.Exception.GetType().Name)).")
            exit 3
        }
    }
} catch {
    # Never print source excerpts, headers or credentials to the transcript.
    $message = $_.Exception.Message
    if ($message -match '^(Cannot parse|Expected one|Unsupported|File redirection|The December|The locally|Blocked)') {
        [Console]::Error.WriteLine($message)
    } else {
        [Console]::Error.WriteLine("Could not initialise the existing local EtsyGet ($($_.Exception.GetType().Name), line $($_.InvocationInfo.ScriptLineNumber)).")
    }
    exit 2
}
