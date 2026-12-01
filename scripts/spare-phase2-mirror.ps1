param([string]$Run, [string]$Session, [string]$Screen, [string]$Export)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($env:COMPUTERNAME -ine 'Spare' -or $Session -cnotmatch '^[a-f0-9]{32}$' -or
    $Run -cnotmatch '^/home/dev/\.local/state/helix-orca-calibration/phase2/[a-z0-9][a-z0-9-]{0,24}$') {
    throw 'Unexpected Phase 2 mirror identity.'
}
$Root = Join-Path $env:LOCALAPPDATA 'HelixOrcaCalibration'
$Stage = Join-Path $Root 'phase2-2aeb1488'
$Data = Join-Path $Stage 'data'
$Storage = Join-Path $Data 'orca_plugins\plugin_data\orca_phase2_temperature'
foreach ($Path in @($Root, $Stage, $Data, $Storage)) {
    if ((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unexpected mirror path indirection.'
    }
}
if ((Get-Content -LiteralPath (Join-Path $Stage '.phase2-owned') -Raw).Trim() -cne 'Phase 2 2aeb1488 owned staging') {
    throw 'Missing Phase 2 isolation marker.'
}
$Authority = Get-Content -LiteralPath (Join-Path $Storage 'authority.json') -Encoding UTF8 -Raw | ConvertFrom-Json
if ($Authority.session -cne $Session -or $Authority.schema -cne 'helix-orca-temperature/v2') {
    throw 'Another retained offline run owns this workspace.'
}
$Ready = Join-Path $Storage 'orca.json'
$Record = $null
if (Test-Path -LiteralPath $Ready) {
    if ((Get-Item -LiteralPath $Ready).Length -gt 4096) { throw 'Oversized Orca mirror record.' }
    $Record = Get-Content -LiteralPath $Ready -Encoding UTF8 -Raw | ConvertFrom-Json
}
if ($Export) {
    if ($Export -cnotmatch ('^phase2-' + $Session + '-[1-9][0-9]{0,3}\.gcode$') -or
        $Record.phase -cne 'ready' -or $Record.export -cne $Export) {
        throw 'Export is not the current ready artifact.'
    }
    $Known = Join-Path $Root 'windows-access\devbox_known_hosts'
    $SSH = @('-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ClearAllForwardings=yes',
        '-o','ConnectTimeout=8','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2',
        '-o',('UserKnownHostsFile=' + $Known))
    & scp.exe -q @SSH (Join-Path $Storage $Export) "dev@192.168.1.114:$Run/spool/$Export"
    if ($LASTEXITCODE -ne 0) { throw 'Private Phase 2 export transfer failed.' }
    @{export=$Export} | ConvertTo-Json -Compress
    return
}
if ($Screen) {
    $Bytes = [Convert]::FromBase64String($Screen)
    if ($Bytes.Length -gt 2500) { throw 'Oversized Helix mirror record.' }
    $IncomingRecord = [Text.Encoding]::UTF8.GetString($Bytes) | ConvertFrom-Json
    if ($IncomingRecord.session -cne $Session -or $IncomingRecord.schema -cne $Authority.schema) {
        throw 'Helix record is outside this proof.'
    }
    $Incoming = Join-Path $Storage 'screen.incoming'
    $Target = Join-Path $Storage 'screen.json'
    [IO.File]::WriteAllBytes($Incoming, $Bytes)
    if (Test-Path -LiteralPath $Target) {
        [IO.File]::Replace($Incoming, $Target, [NullString]::Value)
    } else {
        [IO.File]::Move($Incoming, $Target)
    }
}
@{sent=[bool]$Screen;record=$Record} | ConvertTo-Json -Compress -Depth 12
