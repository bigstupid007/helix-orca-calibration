param(
    [ValidateSet('stage','launch','inspect','fingerprint','sync')][string]$Operation,
    [string]$Run,
    [string]$Checkout
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:COMPUTERNAME -ine 'Spare') { throw 'Expected Spare.' }
if ($Run -notmatch '^/home/dev/\.local/state/helix-orca-calibration/phase2/[a-z0-9][a-z0-9-]{0,24}$' -or
    $Checkout -cne '/home/dev/Projects/personal/helix-orca-phase2') { throw 'Unexpected devbox staging root.' }

$Root = Join-Path $env:LOCALAPPDATA 'HelixOrcaCalibration'
$Reference = Join-Path $Root 'phase1-2aeb1488'
$Stage = Join-Path $Root 'phase2-2aeb1488'
$Marker = Join-Path $Stage '.phase2-owned'
$Data = Join-Path $Stage 'data'
$Fixture = Join-Path $Data 'phase2-test'
$Storage = Join-Path $Data 'orca_plugins\plugin_data\orca_phase2_temperature'
$Browser = Join-Path $Data 'webview2'
$Exe = Join-Path $Reference 'runtime\OrcaSlicer\orca-slicer.exe'
$Dll = Join-Path $Reference 'runtime\OrcaSlicer\OrcaSlicer.dll'
$Known = Join-Path $Root 'windows-access\devbox_known_hosts'
$SSH = @('-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ClearAllForwardings=yes','-o',('UserKnownHostsFile=' + $Known))
$EXEHash = '8cc6cad137577224f4728b27a054773bc4b573c45099ab9b2dccb30d9ac2b809'
$DLLHash = 'cd6aa51f338d05bac4f556c9cd91455703512fb2b5f5e319755bbbce0e9660cf'

function Assert-Plain([string]$Path) {
    if ((Test-Path -LiteralPath $Path) -and
        ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected path indirection: $Path"
    }
}

function Copy-SSH([string]$From, [string]$To) {
    & scp.exe -q @SSH $From $To
    if ($LASTEXITCODE -ne 0) { throw 'Private Phase 2 transfer failed.' }
}

function Get-Digest([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Assert-Binary {
    if ((Get-Digest $Exe) -cne $EXEHash -or (Get-Digest $Dll) -cne $DLLHash) {
        throw 'Exact Phase 1 Orca nightly bytes are required.'
    }
}

function Owned-Processes {
    return @(Get-CimInstance -ClassName Win32_Process -Filter "Name='orca-slicer.exe'" |
        Where-Object { $_.ExecutablePath -eq $Exe -and $_.CommandLine -like ('*--datadir*' + $Data + '*') })
}

if ($Operation -eq 'fingerprint') {
    $Normal = Join-Path $env:APPDATA 'OrcaSlicer'
    if (-not (Test-Path -LiteralPath $Normal -PathType Container)) { throw 'Normal Orca data root is absent.' }
    $Entries = @(Get-ChildItem -LiteralPath $Normal -Recurse -File |
        Where-Object { $_.Extension -in '.json','.conf','.ini' -and
            $_.FullName -notmatch '\\(cache|logs?|orca_plugins|plugins)\\' } |
        Sort-Object FullName | ForEach-Object {
            $_.FullName.Substring($Normal.Length) + ' ' +
                (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
        })
    $Hash = [Security.Cryptography.SHA256]::Create()
    try {
        $Digest = [BitConverter]::ToString($Hash.ComputeHash(
            [Text.Encoding]::UTF8.GetBytes(($Entries -join [char]10)))).Replace('-','').ToLowerInvariant()
    } finally { $Hash.Dispose() }
    @{count=$Entries.Count;sha256=$Digest;utc=[DateTime]::UtcNow.ToString('o')} | ConvertTo-Json -Compress
    return
}

foreach ($Path in @($Root,$Stage,$Data,$Fixture,$Storage,$Browser,$Reference)) { Assert-Plain $Path }
if ($Operation -eq 'stage') {
    Assert-Binary
    if ((Get-Content -LiteralPath (Join-Path $Reference '.phase1-owned') -Raw).Trim() -cne 'Phase 1 2aeb1488 owned staging') {
        throw 'Missing Phase 1 isolation marker.'
    }
    if (-not (Test-Path -LiteralPath $Stage)) {
        New-Item -ItemType Directory -Path $Stage | Out-Null
        Set-Content -LiteralPath $Marker -Encoding ascii -Value 'Phase 2 2aeb1488 owned staging'
    }
}
if ((Get-Content -LiteralPath $Marker -Raw).Trim() -cne 'Phase 2 2aeb1488 owned staging') {
    throw 'Missing Phase 2 isolation marker.'
}

switch ($Operation) {
    'stage' {
        if ((Owned-Processes).Count) { throw 'Close the isolated Phase 2 Orca before staging.' }
        New-Item -ItemType Directory -Path $Fixture,$Storage -Force | Out-Null
        $SourceData = Join-Path $Reference 'data'
        foreach ($Name in @('OrcaSlicer.conf','user','system','printers','filaments','process')) {
            $Source = Join-Path $SourceData $Name
            $Dest = Join-Path $Data $Name
            Assert-Plain $Source
            if ((Test-Path -LiteralPath $Source) -and -not (Test-Path -LiteralPath $Dest)) {
                Copy-Item -LiteralPath $Source -Destination $Dest -Recurse
            }
        }
        $Origin = Join-Path $Fixture 'origin.3mf'
        if (-not (Test-Path -LiteralPath $Origin)) {
            $Original = Join-Path $SourceData 'phase1-test\distinct-fixture.3mf'
            Assert-Plain $Original
            Copy-Item -LiteralPath $Original -Destination $Origin
        }
        $Package = Join-Path $Fixture 'orca_phase2_temperature.py'
        Copy-SSH "dev@192.168.1.114:$Checkout/plugin/orca_phase2_temperature.py" $Package
        $Bind = Join-Path $Storage 'authority.json'
        $Incoming = Join-Path $Fixture 'authority.incoming'
        Copy-SSH "dev@192.168.1.114:$Run/inbox/authority.json" $Incoming
        if (-not (Test-Path -LiteralPath $Bind)) { Copy-Item -LiteralPath $Incoming -Destination $Bind }
        if ((Get-Digest $Incoming) -ne (Get-Digest $Bind)) { throw 'Another retained offline run owns this workspace.' }
        @{staged=$true;package_sha256=(Get-Digest $Package);fixture_sha256=(Get-Digest $Origin);
          exe_sha256=$EXEHash;dll_sha256=$DLLHash;package=$Package} | ConvertTo-Json -Compress
    }
    'launch' {
        Assert-Binary
        $Conflict = @(Get-CimInstance -ClassName Win32_Process -Filter "Name='orca-slicer.exe'" |
            Where-Object { $_.ExecutablePath -eq $Exe })
        if ($Conflict.Count) { throw 'The exact test binary is already running.' }
        $Origin = Join-Path $Fixture 'origin.3mf'
        if (-not (Test-Path -LiteralPath $Origin -PathType Leaf)) { throw 'Missing disposable origin project.' }
        $Start = [Diagnostics.ProcessStartInfo]::new($Exe)
        $Start.UseShellExecute = $false
        $Start.Arguments = '--datadir "' + $Data + '" "' + $Origin + '"'
        $Start.WorkingDirectory = Split-Path -Parent $Exe
        $Start.EnvironmentVariables['WEBVIEW2_USER_DATA_FOLDER'] = $Browser
        $Process = [Diagnostics.Process]::Start($Start)
        @{pid=$Process.Id;data=$Data;browser=$Browser;source='2aeb1488bdeb945a970c207009a85175e2d02718'} |
            ConvertTo-Json -Compress
    }
    'inspect' {
        $Pids = @((Owned-Processes) | ForEach-Object { $_.ProcessId })
        $Web = @(Get-CimInstance -ClassName Win32_Process -Filter "Name='msedgewebview2.exe'" |
            Where-Object { $_.ParentProcessId -in $Pids -and $_.CommandLine -like ('*--user-data-dir=*' + $Browser + '*') } |
            ForEach-Object { $_.ProcessId })
        @{pids=$Pids;webview_pids=$Web} | ConvertTo-Json -Compress
    }
    'sync' {
        $Incoming = Join-Path $Storage 'screen.incoming'
        $Screen = Join-Path $Storage 'screen.json'
        $Ready = Join-Path $Storage 'orca.json'
        $Sent = $false
        $Holding = & ssh.exe @SSH dev@192.168.1.114 "test -f '$Run/config/plugin-data/orcacal-phase2.json' && echo found"
        if ($Holding -ceq 'found') {
            Copy-SSH "dev@192.168.1.114:$Run/config/plugin-data/orcacal-phase2.json" $Incoming
            $RunRecord = (Get-Content -LiteralPath $Incoming -Raw | ConvertFrom-Json).run
            if ($null -ne $RunRecord) {
                $Bytes = [Text.UTF8Encoding]::new($false).GetBytes(($RunRecord | ConvertTo-Json -Compress -Depth 12))
                [IO.File]::WriteAllBytes($Incoming,$Bytes)
                if (Test-Path -LiteralPath $Screen) { [IO.File]::Replace($Incoming,$Screen,$null) }
                else { [IO.File]::Move($Incoming,$Screen) }
                $Sent = $true
            }
        }
        $Received = Test-Path -LiteralPath $Ready -PathType Leaf
        if ($Received) {
            $Receipt = Get-Content -LiteralPath $Ready -Raw
            $Export = ($Receipt | ConvertFrom-Json).export
            $Outgoing = Join-Path $Storage 'orca.outgoing'
            [IO.File]::WriteAllText($Outgoing,$Receipt,[Text.UTF8Encoding]::new($false))
            if ($Export -match '^phase2-[a-f0-9]{32}-[1-9][0-9]{0,3}\.gcode$') {
                Copy-SSH (Join-Path $Storage $Export) "dev@192.168.1.114:$Run/spool/$Export"
            }
            Copy-SSH $Outgoing "dev@192.168.1.114:$Run/spool/orca.json"
        }
        @{sent=$Sent;received=$Received} | ConvertTo-Json -Compress
    }
}
