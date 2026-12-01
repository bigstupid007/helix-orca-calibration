param([string]$Run, [string]$Session, [string]$Screen, [string]$Export)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:COMPUTERNAME -ine 'Spare' -or $Session -cnotmatch '^[a-f0-9]{32}$' -or
    $Run -cnotmatch '^/home/dev/\.local/state/helix-orca-calibration/phase3/[a-z0-9][a-z0-9-]{0,24}$') {
    throw 'Unexpected Phase 3 worker target.'
}
$Root = Join-Path $env:LOCALAPPDATA 'HelixOrcaCalibration'
$Stage = Join-Path $Root 'phase3-2aeb1488'
$Data = Join-Path $Stage 'data'
$Storage = Join-Path $Data 'orca_plugins\plugin_data\orca_phase3_temperature'
foreach ($Path in @($Root,$Stage,$Data,$Storage)) {
    if ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unexpected Phase 3 path indirection.'
    }
}
if ((Get-Content -LiteralPath (Join-Path $Stage '.phase3-owned') -Raw).Trim() -cne 'Phase 3 2aeb1488 owned staging') {
    throw 'Missing Phase 3 isolation marker.'
}
$Schema = 'helix-orca-temperature/v3'
$Authority = Get-Content -LiteralPath (Join-Path $Storage 'authority.json') -Encoding UTF8 -Raw | ConvertFrom-Json
if ($Authority.schema -cne $Schema -or $Authority.session -cne $Session) {
    throw 'Another session owns the isolated Phase 3 Orca workspace.'
}
$Ready = Join-Path $Storage 'orca.json'
$Record = $null
if (Test-Path -LiteralPath $Ready) {
    if ((Get-Item -LiteralPath $Ready).Length -gt 4096) { throw 'Oversized Orca receipt.' }
    $Record = Get-Content -LiteralPath $Ready -Encoding UTF8 -Raw | ConvertFrom-Json
}
if ($Export) {
    if ($Export -cne ("phase3-" + $Session + "-1.gcode") -or $Record.export -cne $Export -or
        $Record.phase -cne 'ready') { throw 'Export is not the current qualified session file.' }
    $Source = Join-Path $Storage $Export
    $Info = Get-Item -LiteralPath $Source -Force
    if ($Info.Attributes -band [IO.FileAttributes]::ReparsePoint -or
        $Info.Length -ne $Record.bytes -or
        (Get-FileHash -LiteralPath $Source -Algorithm SHA256).Hash.ToLowerInvariant() -cne $Record.digest) {
        throw 'The isolated export differs from its native receipt.'
    }
    $Known = Join-Path $Root 'windows-access\devbox_known_hosts'
    $SSH = @('-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ClearAllForwardings=yes',
        '-o','ConnectTimeout=8','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2',
        '-o',('UserKnownHostsFile=' + $Known))
    & scp.exe -q @SSH $Source "dev@192.168.1.114:$Run/files/$Export"
    if ($LASTEXITCODE -ne 0) { throw 'Private Phase 3 export transfer failed.' }
    @{export=$Export} | ConvertTo-Json -Compress
    return
}
if ($Screen) {
    $Bytes = [Convert]::FromBase64String($Screen)
    if ($Bytes.Length -gt 2500) { throw 'Oversized Helix receipt.' }
    $Text = [Text.Encoding]::UTF8.GetString($Bytes)
    $Incoming = $Text | ConvertFrom-Json
    if ($Incoming.schema -cne $Schema -or $Incoming.session -cne $Session -or
        $Incoming.job -cne ($Session + '-1') -or $Incoming.sequence -ne 1 -or
        $Incoming.phase -cnotin @('requested','interrupted','chosen')) {
        throw 'Helix receipt is outside the isolated Phase 3 job.'
    }
    $Target = Join-Path $Storage 'screen.json'
    if (-not (Test-Path -LiteralPath $Target) -or
        (Get-Content -LiteralPath $Target -Raw -Encoding UTF8) -cne $Text) {
        $Pending = Join-Path $Storage 'screen.incoming'
        [IO.File]::WriteAllBytes($Pending, $Bytes)
        if (Test-Path -LiteralPath $Target) {
            [IO.File]::Replace($Pending, $Target, [NullString]::Value)
        } else {
            [IO.File]::Move($Pending, $Target)
        }
    }
}
@{record=$Record} | ConvertTo-Json -Compress -Depth 12
