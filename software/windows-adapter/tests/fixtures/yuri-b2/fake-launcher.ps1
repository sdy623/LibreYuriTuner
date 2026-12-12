param([Parameter(Mandatory)][string]$YuriHost,
      [switch]$Probe, [string]$ScanIfHz, [switch]$ConfirmScan, [switch]$AllowNhk, [switch]$ListServices)

# Offline fixture: no receiver, network, keys or player.
$ErrorActionPreference = 'Stop'
$mode = if ($Probe) { 'probe' } elseif ($ScanIfHz) { 'scan' } elseif ($ListServices) { 'list' } else { 'watch' }
if ($YuriHost -notin @('192.0.2.15','libresdr-yuri.local')) { throw 'Unexpected test host.' }
@{mode=$mode;host=$YuriHost;if_hz=$ScanIfHz;confirmed=[bool]$ConfirmScan;allow_nhk=[bool]$AllowNhk} |
    ConvertTo-Json -Compress | Add-Content -LiteralPath (Join-Path $PSScriptRoot 'calls.jsonl')

if ($Probe) {
    $ready = $env:YURI_TEST_STATE -ne 'busy'
    if ($env:YURI_TEST_STATE -eq 'unpaired') { [Console]::Error.WriteLine('Unpaired fixture.'); exit 1 }
    if ($env:YURI_TEST_DELAY) { Start-Sleep -Milliseconds ([int]$env:YURI_TEST_DELAY) }
    Write-Host 'Offline simulated relay status:'
    @{
        project='LibreYuriTuner';version=1;backend=if ($env:YURI_TEST_STATE -eq 'invalid') {'mock'} else {'b2'}
        launcher_ready=$ready;state=if ($ready) {'idle'} else {'streaming'}
        requested_if_hz=1318000000;tsid=16625;sid=101;locked=!$ready
        stream=@{payload_bytes_sent=188000};sampled_at=[DateTimeOffset]::UtcNow.ToString('o')
    } | ConvertTo-Json -Depth 4
    Write-Host 'Offline test complete.'
} elseif ($ScanIfHz) {
    if (!$ConfirmScan -or $ScanIfHz -notmatch '^\d+(,\d+)*$') { throw 'Unconfirmed or wrong IF.' }
    $plan=[long[]]$ScanIfHz.Split(',')
    if ($env:YURI_TEST_STATE -eq 'swapped') { [array]::Reverse($plan) }
    $attempts=@(foreach ($frequency in $plan) {
        $lock = $frequency -eq 1318000000
        @{if_hz=$frequency; actual_if_hz=$frequency-2; locked=$lock; read_packets=if ($lock) {1000} else {0}; rs_bad=0}
    })
    $channels=@(if ($AllowNhk -and $plan -contains 1318000000) { @{if_hz=1318000000;tsid=16625;sid=101;name='Offline BS fixture'} })
    $failed=$env:YURI_TEST_STATE -eq 'partial'
    $run = Join-Path $PSScriptRoot 'sessions/mock'
    New-Item -Path $run -ItemType Directory -Force | Out-Null
    $report = Join-Path $run 'scan.json'
    @{
        backend='b2';requested_if_hz=$plan;failure=if ($failed) {'Partial scan fixture'} else {$null}
        attempts=$attempts;channels=$channels
        allow_nhk=if ($env:YURI_TEST_STATE -eq 'wrong-policy') {!$AllowNhk} else {[bool]$AllowNhk}
        excluded_nhk_services=if ($AllowNhk) {0} else {1}
        performance=@{completed=$plan.Length;locked=@($attempts | Where-Object locked).Length;drained=!$failed;elapsed_ms=6300}
    } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $report
    Write-Output ('YURI_SCAN_REPORT='+$report)
    if ($failed) { exit 1 }
} elseif ($ListServices) {
    if ($env:YURI_TEST_STATE -eq 'unpaired') { [Console]::Error.WriteLine('Unpaired fixture.'); exit 1 }
    $run = Join-Path $PSScriptRoot 'sessions/mock'
    New-Item -Path $run -ItemType Directory -Force | Out-Null
    $receipt = Join-Path $run 'channel-list.json'
    $channels = @(
        if ($env:YURI_TEST_STATE -ne 'empty-list') {
            @{ if_hz = 1049480000; tsid = 16400; sid = 151; onid = $null; name = 'SID 151' }
            if ($AllowNhk) { @{ if_hz = 1318000000; tsid = 16625; sid = 101; onid = $null; name = 'SID 101' } }
        }
    )
    @{version=1; backend='b2'; source='yuri_list'; meaning='last_nonempty_catalog_not_current_scan';
      allow_nhk=if ($env:YURI_TEST_STATE -eq 'wrong-policy') {!$AllowNhk} else {[bool]$AllowNhk};
      channels=$channels} | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $receipt
    Write-Output ('YURI_CHANNEL_LIST='+$receipt)
} elseif ($env:YURI_TEST_WATCH_DELAY) {
    Start-Sleep -Milliseconds ([int]$env:YURI_TEST_WATCH_DELAY)
}
