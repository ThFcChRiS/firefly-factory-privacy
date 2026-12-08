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

function Get-CompatibilityIssues($Node, [switch]$OAuthFunction, [switch]$NativeSetup) {
    $allowed = @('Join-Path','Split-Path','Resolve-Path','Test-Path','Get-Item','Get-Content',
        'ConvertFrom-Json','ConvertTo-Json','Import-Clixml','ConvertTo-SecureString','ConvertFrom-SecureString',
        'Start-Sleep','Get-Date','Write-Output','Write-Verbose','Write-Warning','Write-Debug','Write-Host','Out-Null')
    if ($OAuthFunction) { $allowed += @('Invoke-RestMethod','Invoke-WebRequest','Add-Member','Set-Content') }
    if ($NativeSetup) {
        $allowed += @('Confirm-NativeEtsyImport','Get-Variable','Get-ChildItem','Select-Object','Where-Object','ForEach-Object')
    }
    $methods = @('Trim','TrimStart','TrimEnd','StartsWith','EndsWith','Contains','ContainsKey','Replace',
        'ToString','ToLowerInvariant','ToUpperInvariant','ReadAllText','ReadAllBytes','GetEnvironmentVariable',
        'EscapeDataString','UnescapeDataString','FromBase64String','GetString','GetBytes','Min','Max','Pow',
        'SecureStringToBSTR','PtrToStringBSTR','ZeroFreeBSTR')
    if ($NativeSetup) { $methods += @('Create','Match','Matches','Substring','IndexOf','Split','Join','IsNullOrWhiteSpace','IsNullOrEmpty') }
    $types = @('IO.File','System.IO.File','Environment','System.Environment',
        'Uri','System.Uri','Convert','System.Convert','Math','System.Math',
        'Text.Encoding','System.Text.Encoding','Runtime.InteropServices.Marshal',
        'System.Runtime.InteropServices.Marshal')
    if ($NativeSetup) { $types += @('scriptblock','regex','System.Text.RegularExpressions.Regex','string','System.String','array','System.Array') }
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
            $validatedImport = $NativeSetup -and $part.InvocationOperator -eq 'Dot' -and
                $part.CommandElements.Count -eq 1 -and
                $part.CommandElements[0].Extent.Text -match '^\(Confirm-NativeEtsyImport '
            if (-not $validatedImport -and ($part.InvocationOperator -ne 'Unknown' -or $name -notin $allowed)) {
                "Unsupported command in the local GET bootstrap or function at source line $line."
            }
        }
        if ($part -is [System.Management.Automation.Language.TypeExpressionAst] -and
            $part.TypeName.FullName -notin $types) {
            "Unsupported static type in the local GET bridge at source line $line."
        }
        if ($part -is [System.Management.Automation.Language.InvokeMemberExpressionAst] -and
            ($part.Member -isnot [System.Management.Automation.Language.StringConstantExpressionAst] -or
             $part.Member.Value -notin $methods)) {
            "Unsupported method in the local GET bootstrap or function at source line $line."
        }
    }
}

function Confirm-NativeEtsyImport([Parameter(Mandatory)][object]$Command) {
    if ($Command -isnot [string] -and $Command -isnot [scriptblock]) {
        throw 'Blocked native import: expected only the original EtsyGet function.'
    }
    $candidate = [scriptblock]::Create([string]$Command)
    $statements = @($candidate.Ast.EndBlock.Statements)
    if (-not $statements.Count -or $candidate.Ast.ParamBlock -or $candidate.Ast.BeginBlock -or
        $candidate.Ast.ProcessBlock -or $candidate.Ast.UsingStatements.Count) {
        throw 'Blocked native import: expected only the original EtsyGet setup and function.'
    }
    $function = $statements[-1]
    if ($function -isnot [System.Management.Automation.Language.FunctionDefinitionAst] -or
        $function.Name -cne 'EtsyGet' -or
        ($function.Extent.Text -replace '\r\n', "`n").Trim() -cne $script:fireflyNativeDefinition) {
        throw 'Blocked native import: it must end with the verified Christmas EtsyGet function.'
    }
    for ($i = 0; $i -lt $statements.Count - 1; $i++) {
        $setupStatement = $statements[$i]
        if ($setupStatement -isnot [System.Management.Automation.Language.AssignmentStatementAst] -or
            ($setupStatement.Extent.Text -replace '\r\n', "`n").Trim() -cnotin $script:fireflyOriginalSetup -or
            @(Get-CompatibilityIssues $setupStatement -NativeSetup).Count) {
            throw 'Blocked native import: setup must be a read-only assignment from the original source.'
        }
    }
    $candidate
}

function Get-NativeSetup($Acquisition, $FirstCall) {
    # Use the proven launcher's setup as written. AST marks only the stop point
    # and guards the original loader. It does not infer variables or scope.
    $networkStatement = $Acquisition.EndBlock.Statements | Where-Object {
        $_.Extent.StartOffset -le $FirstCall.Extent.StartOffset -and
        $_.Extent.EndOffset -ge $FirstCall.Extent.EndOffset
    } | Select-Object -First 1
    if (-not $networkStatement) { throw 'Blocked native acquisition: cannot isolate its first EtsyGet statement.' }

    $prefix = $Acquisition.Extent.Text.Substring(0, $networkStatement.Extent.StartOffset)
    $setup = [scriptblock]::Create($prefix)
    $imports = @($setup.Ast.FindAll({
        param($x)
        $x -is [System.Management.Automation.Language.CommandAst] -and
            ($x.InvocationOperator -eq 'Dot' -or $x.GetCommandName() -eq 'Invoke-Expression')
    }, $true) | Sort-Object { $_.Extent.StartOffset } -Descending)
    foreach ($command in $imports) {
        if ($command.InvocationOperator -eq 'Dot' -and $command.CommandElements.Count -ne 1) {
            throw 'Blocked native acquisition: unexpected dot-source arguments.'
        }
        $argument = if ($command.InvocationOperator -eq 'Dot') {
            $command.CommandElements[0].Extent.Text
        } else {
            $command.Extent.Text.Substring($command.CommandElements[0].Extent.Text.Length).Trim()
        }
        if (-not $argument) { throw 'Blocked native acquisition: empty import expression.' }
        $prefix = $prefix.Remove($command.Extent.StartOffset,
            $command.Extent.EndOffset - $command.Extent.StartOffset).Insert(
                $command.Extent.StartOffset, ". (Confirm-NativeEtsyImport $argument)")
    }
    [scriptblock]::Create($prefix)
}

function Get-LocalFailureClass([string]$Message) {
    switch -Regex ($Message) {
        '^Blocked an Etsy request' { return 'resource-route-guard' }
        '^Blocked OAuth refresh' { return 'oauth-endpoint-guard' }
        '^OAuth refresh must|^Invalid OAuth refresh form' { return 'oauth-form-guard' }
        '^The OAuth store|^The existing credential store|^The credential file changed' { return 'credential-read-guard' }
        '^Credential persistence|^Blocked a write|^Credential JSON|^OAuth note properties' { return 'credential-write-guard' }
        '^The OAuth endpoint did not return' { return 'oauth-response-shape' }
        '^Expected one JSON object' { return 'resource-response-shape' }
        'cannot bind parameter|parameter cannot be found|positional parameter|parameter set cannot be resolved' { return 'parameter-binding' }
        'property .+ cannot be found|property .+ is not found' { return 'missing-property' }
        'null-valued expression|cannot call a method on a null' { return 'null-expression' }
        'cannot be retrieved because it has not been set|variable .+ cannot be retrieved' { return 'unset-variable' }
        'could not find file|cannot find path' { return 'missing-local-file' }
        'certificate|SSL connection|TLS' { return 'tls-or-certificate' }
    }
    return 'unclassified'
}

function Write-EtsyFailure($Record, [string]$Route, [string]$Style, [int]$DefinitionLine) {
    $chain = @()
    $statuses = @()
    $binding = $null
    $exception = $Record.Exception
    $reason = Get-LocalFailureClass $exception.Message
    while ($exception -and $chain.Count -lt 8) {
        $kind = [ordered]@{ type = $exception.GetType().FullName }
        if ($exception -is [Net.WebException]) { $kind.network = $exception.Status.ToString() }
        if ($exception -is [Net.Sockets.SocketException]) { $kind.socket = $exception.SocketErrorCode.ToString() }
        if ($exception.PSObject.Properties['Response'] -and $exception.Response -and
            $exception.Response.PSObject.Properties['StatusCode']) {
            $statuses += [int]$exception.Response.StatusCode
        }
        if ($exception -is [System.Management.Automation.ParameterBindingException]) {
            $candidate = $exception.ParameterName
            $binding = if ($candidate -in @('Uri','Method','Headers','TimeoutSec','ContentType','UserAgent',
                'UseBasicParsing','Body','Path','LiteralPath','Raw','Encoding','Value','InputObject','MemberType',
                'NotePropertyName','NotePropertyValue','Name','Force','PassThru','NoNewline','ErrorAction')) {
                $candidate
            } else { 'unresolved' }
        }
        if ($reason -eq 'unclassified') { $reason = Get-LocalFailureClass $exception.Message }
        $chain += $kind
        $exception = $exception.InnerException
    }

    $commands = @('EtsyGet','Invoke-RestMethod','Invoke-WebRequest','Get-Content','ConvertFrom-Json',
        'ConvertTo-Json','Set-Content','Add-Member','Start-Sleep','Assert-ApprovedGet','Assert-EtsyRefresh',
        'Save-EtsyRefreshProof','Get-EtsyStoreFile')
    $command = $Record.InvocationInfo.MyCommand.Name
    if ($command -notin $commands) { $command = $null }
    $category = $Record.CategoryInfo.Category.ToString()
    $errorId = ($Record.FullyQualifiedErrorId -split ',',2)[0]
    if ($errorId -notin @('NamedParameterNotFound','PositionalParameterNotFound','ParameterBindingFailed',
            'ParameterArgumentTransformationError','ParameterArgumentValidationError','ParameterArgumentValidationErrorNullNotAllowed',
            'MissingMandatoryParameter','AmbiguousParameterSet','WebCmdletWebResponseException','WebCmdletIEDomNotSupportedException',
            'InvokeMethodOnNull','PropertyNotFoundStrict','VariableIsUndefined','PathNotFound','ItemNotFoundException')) {
        $errorId = $null
    }

    # The function is compiled from its AST extent, so its stack lines are relative.
    # Match the stack shape only. Never emit script text, native messages or response bodies.
    $frame = [regex]::Match([string]$Record.ScriptStackTrace, '(?im)^at EtsyGet, (?:<No file>|[^\r\n]+): line ([0-9]+)')
    $sourceLine = if ($frame.Success) { $DefinitionLine + [int]$frame.Groups[1].Value - 1 } else { $null }
    $bridgeLine = if ($Record.InvocationInfo.ScriptName -eq $PSCommandPath) { $Record.InvocationInfo.ScriptLineNumber } else { $null }
    $status = if ($statuses.Count) { $statuses[-1] } else { $null }
    $summary = [ordered]@{
        event='etsy-get-failed'; route=$Route; argumentShape=$Style; phase=$script:etsyPhase
        command=$command; originalSourceLine=$sourceLine; invocationLine=$Record.InvocationInfo.ScriptLineNumber
        bridgeSourceLine=$bridgeLine; category=$category; errorId=$errorId; bindingParameter=$binding
        reason=$reason; httpStatus=$status; exceptionChain=$chain
    }
    if ($script:etsyObservedUri) { $summary.observedUri = $script:etsyObservedUri }
    [Console]::Error.WriteLine((ConvertTo-Json -InputObject $summary -Depth 8 -Compress))
}

function Set-EtsyRequestObservation([uri]$Uri, [string]$Method) {
    # Show only the shape, approved host and approved path comparison. A URI may contain secrets.
    $script:etsyObservedUri = [ordered]@{
        scheme = if ($Uri.Scheme -eq 'https') { 'https' } else { 'other' }
        host = if ($Uri.Host -in @('api.etsy.com','openapi.etsy.com')) { $Uri.Host } else { 'other' }
        method = if ($Method -in @('GET','POST')) { $Method.ToUpperInvariant() } else { 'other' }
        expectedPathAndQuery = ($Uri.PathAndQuery -ceq $script:expectedEtsyRequest)
        hasQuery = [bool]$Uri.Query
        isOAuthTokenPath = ($Uri.AbsolutePath -ceq '/v3/public/oauth/token')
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
    Set-EtsyRequestObservation $Uri $Method
    if ($Method -eq 'POST') {
        $script:etsyPhase = 'oauth-guard'
        Assert-EtsyRefresh $Uri $Body $ContentType
        $script:etsyPhase = 'native-oauth'
        $response = Microsoft.PowerShell.Utility\Invoke-RestMethod @PSBoundParameters -MaximumRedirection 0
        $script:etsyPhase = 'oauth-response'
        Save-EtsyRefreshProof $response
        return $response
    }
    $script:etsyPhase = 'resource-get-guard'
    Assert-ApprovedGet $Uri $Method
    if ($PSBoundParameters.ContainsKey('Body')) { throw 'Etsy resource GET requests cannot carry a body.' }
    $script:etsyPhase = 'native-resource-get'
    Microsoft.PowerShell.Utility\Invoke-RestMethod @PSBoundParameters -MaximumRedirection 0
}

function Invoke-WebRequest {
    [CmdletBinding()]
    param([Parameter(Mandatory)][uri]$Uri, [string]$Method='Get', [hashtable]$Headers,
          [int]$TimeoutSec=0, [string]$ContentType, [string]$UserAgent, [switch]$UseBasicParsing)
    Set-EtsyRequestObservation $Uri $Method
    $script:etsyPhase = 'resource-get-guard'
    Assert-ApprovedGet $Uri $Method
    $PSBoundParameters['UseBasicParsing'] = $true
    $script:etsyPhase = 'native-resource-get'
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
    $originalStyle = 'unresolved'
    if ($arguments -match 'https://(?:openapi|api)\.etsy\.com/v3/application/') { $originalStyle = 'full' }
    elseif ($arguments -match '/v3/application/shops/') { $originalStyle = 'application' }
    elseif ($arguments -match '/shops/') { $originalStyle = 'relative' }
    if (-not $style) {
        $style = $originalStyle
        if ($style -eq 'unresolved') {
            $issues += 'The December 6 call does not show a literal route shape. Set FIREFLY_ETSY_PATH_STYLE after reviewing the local call.'
        }
    }
    [Console]::Error.WriteLine("December 6 call argument shape: $originalStyle; current invocation shape: $style; original parameter: $($paramNames -join ', ').")
    if ($style -notin @('full','application','relative') -or $paramNames.Count -ne 1) {
        $issues += 'The locally inspected EtsyGet signature or route style is unsupported.'
    }

    if (-not $calls.Count) { throw 'Blocked native acquisition: no direct EtsyGet call found in read_active.ps1.' }
    $script:fireflyNativeDefinition = ($definition.Extent.Text -replace '\r\n', "`n").Trim()
    $script:fireflyOriginalSetup = @($original.EndBlock.Statements | Where-Object {
        $_ -is [System.Management.Automation.Language.AssignmentStatementAst] -and
            $_.Extent.EndOffset -le $definition.Extent.StartOffset
    } | ForEach-Object { ($_.Extent.Text -replace '\r\n', "`n").Trim() })
    $setup = Get-NativeSetup $active ($calls | Select-Object -First 1)
    $issues += @(Get-CompatibilityIssues $setup.Ast -NativeSetup)
    foreach ($inline in $setup.Ast.FindAll({
        param($x) $x -is [System.Management.Automation.Language.FunctionDefinitionAst]
    }, $true)) {
        if ($inline.Name -cne 'EtsyGet' -or ($inline.Extent.Text -replace '\r\n', "`n").Trim() -cne $script:fireflyNativeDefinition) {
            $issues += "Unexpected function in native setup at line $($inline.Extent.StartLineNumber)."
        }
    }
    if ($issues.Count) {
        foreach ($issue in ($issues | Select-Object -Unique)) { [Console]::Error.WriteLine($issue) }
        throw 'Blocked local EtsyGet preflight; no provider calls or credential writes were made.'
    }
    [Console]::Error.WriteLine('Validated the native December 6 setup and original EtsyGet boundary. The catalogue loop and export tail will not run.')
    if ($InspectOnly) { exit 0 }

    $PSScriptRoot = Split-Path -Parent $activePath
    $PSCommandPath = $activePath
    $script:fireflyNativeRoute = @{ style=$style; origin=$apiOrigin; parameter=$paramNames[0]; line=$definition.Extent.StartLineNumber }
    $null = . $setup 3>$null 4>$null 5>$null 6>$null
    $loaded = Get-Command -Name EtsyGet -CommandType Function -ErrorAction Stop
    if (($loaded.ScriptBlock.Ast.Extent.Text -replace '\r\n', "`n").Trim() -cne $script:fireflyNativeDefinition) {
        throw 'Blocked native acquisition: setup did not load the verified EtsyGet function.'
    }
    $ErrorActionPreference = 'Stop'
    $env:ETSY_PRODUCTION = 'HOLD'
    $env:PINTEREST_PRODUCTION = 'HOLD'
    [Console]::Error.WriteLine('Reused the December 6 native setup. Ready for the first guarded Etsy GET.')
    [Console]::Out.WriteLine('{"ready":true}')

    while ($null -ne ($request = [Console]::ReadLine())) {
        if ($request -notmatch '^/v3/application/(?:shops/67777227/(?:sections|listings/active\?limit=100&offset=[0-9]{1,3})|listings/[1-9][0-9]*(?:/images|/inventory)?)$') {
            throw 'Blocked a request outside the shop audit GET routes.'
        }
        $route = switch ($script:fireflyNativeRoute.style) {
            'full' { "$($script:fireflyNativeRoute.origin)$request" }
            'relative' { $request.Substring('/v3/application'.Length) }
            default { $request }
        }
        Reset-EtsyAuthBoundary
        $script:expectedEtsyRequest = $request
        $script:etsyPhase = 'invoke-original-function'
        $script:etsyObservedUri = $null
        try {
            $nativeArgument = @{}
            $nativeArgument[$script:fireflyNativeRoute.parameter] = $route
            $reply = EtsyGet @nativeArgument 3>$null 4>$null 5>$null 6>$null
            $script:etsyPhase = 'decode-resource-response'
            if ($reply -is [Microsoft.PowerShell.Commands.WebResponseObject]) { $reply = $reply.Content }
            if ($reply -is [string]) { $reply = $reply | ConvertFrom-Json }
            if ($null -eq $reply -or $reply -is [array]) { throw 'Expected one JSON object.' }
            [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{result=$reply} -Depth 60 -Compress))
        } catch {
            Write-EtsyFailure $_ $request $script:fireflyNativeRoute.style $script:fireflyNativeRoute.line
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
