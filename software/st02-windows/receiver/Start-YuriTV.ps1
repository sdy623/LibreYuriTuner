param(
    [ValidatePattern('^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$|^libresdr-yuri\.local$')]
    [string]$YuriHost='libresdr-yuri.local',
    [switch]$ConnectOnly,[switch]$ScanMenu,[switch]$Probe,[switch]$ListServices,[switch]$SignalRelay,[switch]$PythonPath,
    [string]$ScanIfHz,[switch]$ConfirmScan,[switch]$AllowNhk,
    [string]$ViewingRequest
)
$ErrorActionPreference='Stop'
if ($PythonPath) {
    if ($PSBoundParameters.Keys | Where-Object { $_ -notin 'PythonPath','YuriHost' }) { throw 'Choose Python lookup separately.' }
    if ([Console]::IsOutputRedirected) { [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false) }
    . (Join-Path $PSScriptRoot 'YuriPython.ps1')
    Get-YuriPython
    return
}
$scanPlan=@()
$scanRequest=$PSBoundParameters.ContainsKey('ScanIfHz')
# The Windows GUI reads redirected output as UTF-8. An OEM/ANSI session path
# can mangle the scan/list receipt path, and even insert a false JSON brace.
if ([Console]::IsOutputRedirected -and ($Probe -or $ListServices -or $scanRequest)) {
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
}
if (([int]$ConnectOnly.IsPresent+[int]$ScanMenu.IsPresent+[int]$Probe.IsPresent+
     [int]$ListServices.IsPresent+[int]$SignalRelay.IsPresent+[int]$scanRequest) -gt 1) { throw 'Choose one connection mode.' }
if ($scanRequest) {
    if (!$ConfirmScan -or $ScanIfHz -notmatch '^\d{8,10}(,\d{8,10}){0,63}$') {
        throw 'Supply a confirmed explicit list of up to 64 IF values in Hz.'
    }
    $scanPlan=@($ScanIfHz.Split(',') | ForEach-Object {
        $hz=[long]$_
        if ($hz -lt 70000000 -or $hz -gt 6000000000) { throw "IF out of range: $hz" }
        $hz
    } | Select-Object -Unique)
} elseif ($ConfirmScan) {
    throw '-ConfirmScan requires -ScanIfHz.'
}
$savedHost=Join-Path $PSScriptRoot 'last-paired-host.txt'
if (!$PSBoundParameters.ContainsKey('YuriHost') -and (Test-Path -LiteralPath $savedHost -PathType Leaf)) {
    $previous=(Get-Content -LiteralPath $savedHost -Raw).Trim()
    if ($previous -match '^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$|^libresdr-yuri\.local$') { $YuriHost=$previous }
}
if ($YuriHost -ne 'libresdr-yuri.local') {
    $ip=[Net.IPAddress]::Parse($YuriHost)
    if ($ip.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or $ip.ToString() -ne $YuriHost) {
        throw 'Enter a canonical IPv4 address for the paired Yuri.'
    }
}
# Read-only STATUS/LIST use a private local port, independent of TVTest's relay.
$port=if ($ViewingRequest -or $Probe -or $ListServices -or $SignalRelay) { 0 } else { 21531 }
$key=Join-Path $env:USERPROFILE '.ssh/libreyurituner_view'
$tvDir=Join-Path $PSScriptRoot 'TVTest'
$watch=!($ConnectOnly -or $ScanMenu -or $Probe -or $ListServices -or $scanRequest -or $SignalRelay)
if ($ViewingRequest -and (!$watch -or $AllowNhk)) {
    throw 'Catalogue viewing cannot be combined with other modes or the preset NHK switch.'
}
if ($ViewingRequest) {
    $ViewingRequest=[IO.Path]::GetFullPath($ViewingRequest)
    if ([IO.Path]::GetFileName($ViewingRequest) -ne 'request.json' -or
        !(Test-Path -LiteralPath $ViewingRequest -PathType Leaf)) { throw 'Missing catalogue viewer request.' }
    $watchControl=Split-Path -Parent $ViewingRequest
}
if (!(Test-Path -LiteralPath $key -PathType Leaf)) { throw 'This Windows account has not been paired with Yuri. Run pairing once first.' }
if (($watch -or $ScanMenu -or $scanRequest) -and (Get-Process -Name TVTest -ErrorAction SilentlyContinue)) {
    throw 'Close the other TVTest window first.'
}
if ($watch) {
    if (!$ViewingRequest) { throw 'Select a saved channel in LibreYuriTuner first; this build has no live preset.' }
    $seed=Join-Path $PSScriptRoot 'TVTest-dfx-st-seed'
    if (!(Test-Path -LiteralPath $seed -PathType Container)) { throw 'No private TVTest profile was built.' }
    & (Join-Path $PSScriptRoot 'profile/Check-ReceiveOnly.ps1') $seed
}
if ($ViewingRequest -or $ListServices -or $ScanMenu -or $scanRequest) {
    . (Join-Path $PSScriptRoot 'YuriPython.ps1')
    $python=Get-YuriPython
}
$scanner=Join-Path $PSScriptRoot 'scanner/channel_scan.py'
if (($ScanMenu -or $scanRequest -or $ListServices) -and !(Test-Path -LiteralPath $scanner -PathType Leaf)) {
    throw 'Missing Windows channel scanner.'
}
if (!('YuriSshRelay' -as [type])) { Add-Type -Path (Join-Path $PSScriptRoot 'YuriSshRelay.cs') }
$stamp=(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[guid]::NewGuid().ToString('N').Substring(0,6)
$run=Join-Path $PSScriptRoot "sessions/$stamp"
New-Item -ItemType Directory -Path $run | Out-Null
$statusLog=Join-Path $run 'status.jsonl'
$r=[ordered]@{state='CONNECTING';yuri_host=$YuriHost;endpoint="127.0.0.1:$port";started_at=[DateTimeOffset]::Now.ToString('o')}
$relay=$monitor=$reader=$player=$null
$useDataProfile=$false
function Read-Status {
    $channel=$monitor.GetStream()
    $bytes=[Text.Encoding]::ASCII.GetBytes('STATUS'+[char]10)
    $channel.Write($bytes,0,$bytes.Length)
    $s=$reader.ReadLine() | ConvertFrom-Json
    if (!$s.ok -or $s.project -ne 'LibreYuriTuner' -or $s.version -ne 1 -or $s.backend -ne 'b2') {
        throw 'The paired host did not return LibreYuriTuner v1 / b2 status.'
    }
    # A fresh daemon has nothing to drain. After it has seen hardware or TS,
    # only an explicit drained=true lets a new owner start.
    $fresh=($s.session -eq 0 -and !$s.fpga.valid -and
             $s.transport_total.packets -eq 0 -and $s.stream_total.payload_bytes_sent -eq 0)
    $s | Add-Member -NotePropertyName launcher_ready -NotePropertyValue (
        $s.state -eq 'idle' -and !$s.stream.connected -and ($s.drained -or $fresh))
    $s | Add-Member -NotePropertyName sampled_at -NotePropertyValue ([DateTimeOffset]::Now.ToString('o'))
    $s | ConvertTo-Json -Depth 14 -Compress | Add-Content -LiteralPath $statusLog -Encoding utf8
    return $s
}
function Wait-Idle([switch]$RequireDrain,[ValidateRange(15,32)][int]$Seconds=15) {
    $timer=[Diagnostics.Stopwatch]::StartNew()
    do {
        $s=Read-Status
        if ($s.launcher_ready -and (!$RequireDrain -or $s.drained)) { return $s }
        Start-Sleep -Milliseconds 250
    } while ($timer.Elapsed.TotalSeconds -lt $Seconds)
    throw 'Receiver has not confirmed drain. Do not start another receiver yet.'
}
function Read-Viewer {
    if (!(Test-Path -LiteralPath $env:LIBREYURI_VIEWER_LOG)) { return $null }
    try {
        $last=@(Get-Content -LiteralPath $env:LIBREYURI_VIEWER_LOG -Tail 2)
        for ($i=$last.Count-1; $i -ge 0; --$i) {
            if ($last[$i] -match '^\{.*\}$') { return ($last[$i] | ConvertFrom-Json) }
        }
    } catch [IO.IOException] { }
    return $null
}
function Read-TerrestrialLock {
    try {
        $p=$env:LIBREYURI_T_LOCK_RECEIPT
        if (!(Test-Path -LiteralPath $p -PathType Leaf)) { return $null }
        $lock=Get-Content -LiteralPath $p -Raw -Encoding utf8 | ConvertFrom-Json
        if ($lock.pid -eq $player.Id -and $lock.format -ceq 'TS188' -and $lock.state -ceq 'pat_pmt_valid') {
            return $lock
        }
    } catch [IO.IOException] { }
    return $null
}

try {
    if (!$Probe -and ![Console]::IsOutputRedirected) { $Host.UI.RawUI.WindowTitle='LibreYuriTuner | Yuri connection' }
    $argsSSH=[string[]]@('-F','NUL','-T','-i',$key,
        '-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','PasswordAuthentication=no',
        '-o','KbdInteractiveAuthentication=no','-o','StrictHostKeyChecking=yes',
        '-o','HostKeyAlias=libresdr-yuri','-o','UpdateHostKeys=no','-o','ClearAllForwardings=yes',
        '-o','ConnectTimeout=7','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3',
        "xilinx@$YuriHost",'libreyurituner-view')
    $relay=[YuriSshRelay]::new($port,"$env:WINDIR/System32/OpenSSH/ssh.exe",$argsSSH,[bool]$ViewingRequest)
    $r.endpoint="127.0.0.1:$($relay.Port)"
    if (!$Probe) { Write-Host 'Connecting to the paired Yuri (no password)...' -ForegroundColor Cyan }
    if ($ListServices) {
        $catalog=Join-Path $run 'channel-list.json'
        $pyArgs=@('-X','utf8','-B',$scanner,'--port',$relay.Port,'list','--output',$catalog)
        if ($AllowNhk) { $pyArgs+=@('--allow-nhk') }
        & $python @pyArgs
        if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $catalog -PathType Leaf)) {
            throw 'Could not read the saved Yuri channel list; local channels were not changed.'
        }
        $r.state='CHANNEL_LIST_READ'
        $r.channel_list_path=$catalog
        Write-Output ('YURI_CHANNEL_LIST='+$catalog)
        return
    }
    $monitor=[Net.Sockets.TcpClient]::new('127.0.0.1',$relay.Port)
    $monitor.ReceiveTimeout=11000
    $monitor.SendTimeout=2200
    $reader=[IO.StreamReader]::new($monitor.GetStream())
    $s=Read-Status
    $monitor.ReceiveTimeout=4000
    $r.before=$s
    if ($previous -ne $YuriHost) {
        $next=Join-Path $run 'paired-host.txt'
        Set-Content -LiteralPath $next -Encoding ascii -Value $YuriHost
        [IO.File]::Move($next,$savedHost,$true)
    }
    if ($Probe) {
        $r.state='STATUS_VERIFIED'
        Write-Output (ConvertTo-Json -InputObject $s -Depth 14 -Compress)
    } elseif (!$s.launcher_ready) {
        throw "Yuri is busy ($($s.state)). Stop the other playback or scan first; no channel command was sent."
    } elseif ($SignalRelay) {
        $r.state='SIGNAL_RELAY_READY'
        Write-Output ('YURI_SIGNAL_PORT='+$relay.Port)
        [void][Console]::In.ReadLine()
    } elseif ($ConnectOnly) {
        $r.state='TUNNEL_READY'
        Write-Host "Yuri is idle on 127.0.0.1:$port. Close this connection after the separate scan tool exits."
        [void](Read-Host 'Press Enter to close')
    } elseif ($scanRequest) {
        $r.state='RUNNING_SCAN'
        $r.scan_if_hz=$scanPlan
        $reportRoot=Join-Path $run 'scan'
        $dll=Join-Path $tvDir 'BonDriver_YuriTuner.dll'
        $pyArgs=@('-X','utf8','-B',$scanner,
            '--report-root',$reportRoot,'scan','--if-hz') + @($scanPlan) + @('--confirm-rf')
        if (Test-Path -LiteralPath $dll -PathType Leaf) { $pyArgs+=@('--profile-dll',$dll) }
        if ($AllowNhk) { $pyArgs+=@('--allow-nhk') }
        & $python @pyArgs
        $r.scan_exit=$LASTEXITCODE
        $scanFile=Get-ChildItem -LiteralPath $reportRoot -Filter 'scan.json' -Recurse -File -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($scanFile) {
            $r.scan_report_path=$scanFile.FullName
            Write-Output ('YURI_SCAN_REPORT='+$scanFile.FullName)
        }
        $r.after=Wait-Idle
        $r.state=if ($r.scan_exit -eq 0 -and $scanFile) { 'SCANNER_EXITED' } else { 'SCAN_STOPPED' }
    } elseif ($ScanMenu) {
        $r.state='SCANNER_OPEN'
        $pyArgs=@('-X','utf8','-B',$scanner,'choose')
        if ($AllowNhk) { $pyArgs+=@('--allow-nhk') }
        & $python @pyArgs
        $r.scan_exit=$LASTEXITCODE
        $r.after=Wait-Idle
        $r.state=if ($r.scan_exit -eq 0) { 'SCANNER_EXITED' } else { 'SCAN_STOPPED' }
    } else {
        $initial=[pscustomobject]@{index=0;space=0;standard='ISDB-S';if_hz=1318000000;tsid=16625;sid=101}
        if ($ViewingRequest) {
            $seed=Join-Path $PSScriptRoot 'TVTest-dfx-st-seed'
            $useDataProfile=Test-Path -LiteralPath $seed -PathType Container
            $catalogue=Join-Path $PSScriptRoot 'TVTest-dfx-st'
            if (!$useDataProfile) { throw 'Missing protected TVTest seed. Playback blocked.' }
            $tvDir=$seed
            & (Join-Path $PSScriptRoot 'profile/Check-ReceiveOnly.ps1') $tvDir
            $prepare=Join-Path $PSScriptRoot 'profile/view_catalog.py'
            $plan=& $python -X utf8 -B $prepare $ViewingRequest $tvDir $catalogue --port $relay.Port
            if ($LASTEXITCODE -ne 0) { throw 'Could not stage the TVTest channel catalogue.' }
            $initial=$plan | ConvertFrom-Json
            $tvDir=$catalogue
            $r.channel_count=$initial.count
            $r.logo_state=& (Join-Path $PSScriptRoot 'Sync-YuriLogos.ps1') -Profile $tvDir -SourceProfile (Join-Path $PSScriptRoot 'logo-seed')
            if (!('LibreYuriDTV.Runtime.YuriTvTestIpc' -as [type])) {
                Add-Type -Path (Join-Path $PSScriptRoot 'TvTestIpc.cs')
            }
        }
        if (![Console]::IsOutputRedirected) { $Host.UI.RawUI.WindowTitle='LibreYuriTuner | TV' }
        $env:LIBREYURI_VIEWER_LOG=Join-Path $run 'viewer.jsonl'
        $env:LIBREYURI_T_LOCK_RECEIPT=Join-Path $run 't-lock.json'
        if($useDataProfile){
            $token=Split-Path -Leaf $watchControl
            if($token -notmatch '^[a-f0-9]{32}$'){throw 'Invalid data viewer session.'}
            $env:LIBREYURI_DATA_MAP='Local\YuriBML-'+$token
        }
        & (Join-Path $PSScriptRoot 'profile/Check-ReceiveOnly.ps1') $tvDir
        $player=Start-Process -FilePath (Join-Path $tvDir 'TVTest.exe') -WorkingDirectory $tvDir -ArgumentList @(
            '/ini','TVTest-viewing.ini','/d','BonDriver_YuriTuner.dll','/chspace',"$($initial.space)",'/chi',"$($initial.index)",'/sid',"$($initial.sid)",'/log'
        ) -PassThru
        $r.player_pid=$player.Id
        $r.state='VIEWING'
        if ($ViewingRequest) {
            $playerTicks=$player.StartTime.ToUniversalTime().Ticks
            @{pid=$player.Id;started_utc_ticks=$playerTicks;monitor_port=$relay.Port} | ConvertTo-Json -Compress |
                Set-Content -LiteralPath (Join-Path $watchControl 'ready.tmp') -Encoding utf8
            [IO.File]::Move((Join-Path $watchControl 'ready.tmp'),(Join-Path $watchControl 'ready.json'))
        }
        $startup=[Diagnostics.Stopwatch]::StartNew()
        $hasAvProbe=Test-Path -LiteralPath (Join-Path $tvDir 'Plugins/LibreYuri_ViewerProbe.tvtp') -PathType Leaf
        $retry=$null
        Write-Host 'TVTest opened. Use File > Exit to release the receiver.' -ForegroundColor Cyan
        while (!$player.WaitForExit(1800)) {
            $s=Read-Status
            $std=if($s.PSObject.Properties['standard']){$s.standard}else{'ISDB-S'}
            $tLock=if($std -ceq 'ISDB-T'){Read-TerrestrialLock}else{$null}
            if ($tLock -and $s.stream.connected -and $tLock.session -eq $s.session -and
                $tLock.rf_hz -eq $s.requested_if_hz -and $tLock.tsid -eq $s.tsid -and $tLock.sid -eq $s.sid) {
                $r.last_verified_host_t=$tLock
            }
            if ($std -ceq 'ISDB-S' -and $s.locked -and $s.stream.connected -and $s.stream.payload_bytes_sent -gt 0 -and
                ($ViewingRequest -or ($s.tsid -eq 16625 -and $s.sid -eq 101 -and $s.requested_if_hz -eq 1318000000))) {
                if (!$r.first_verified_stream) {
                    $r.first_verified_stream=$s
                    Write-Host 'TVTest is receiving TS.' -ForegroundColor Green
                }
                $r.last_verified_stream=$s
                $v=Read-Viewer
                if (!$retry -and $startup.Elapsed.TotalSeconds -ge 12 -and $v -and
                    $v.pid -eq $player.Id -and $v.video_registered -and $v.audio_registered -and
                    $v.video_bytes -eq 0 -and $v.audio_samples -eq 0 -and $s.tsid -eq $initial.tsid -and
                    $s.sid -eq $initial.sid -and $s.requested_if_hz -eq $initial.if_hz -and
                    ($(if($s.PSObject.Properties['standard']){$s.standard}else{'ISDB-S'}) -ceq $initial.standard)) {
                    # Cold RF startup can outlast this TVTest build's 10 s SetChannel
                    # wait. Once that exact service is flowing, reselect it once via
                    # TVTest's documented single-instance command line. Never scan
                    # or switch to another IF, and do not interrupt working A/V.
                    if ($ViewingRequest) {
                        $hwnd=[LibreYuriDTV.Runtime.YuriTvTestIpc]::FindWindow((Join-Path $tvDir 'TVTest.exe'),$player.Id,$playerTicks)
                        if ($hwnd -ne [IntPtr]::Zero) {
                            $retry=[LibreYuriDTV.Runtime.YuriTvTestIpc]::SendOwnedChannel($hwnd,$player.Id,
                                $initial.index,$initial.sid,(Join-Path $watchControl 'manual-selection'),$true,$initial.space)
                        }
                    } elseif ((Get-Process -Name TVTest).Count -eq 1) {
                        & (Join-Path $PSScriptRoot 'profile/Check-ReceiveOnly.ps1') $tvDir
                        $retry=Start-Process -FilePath (Join-Path $tvDir 'TVTest.exe') -WorkingDirectory $tvDir -ArgumentList @(
                            '/s','/ini','TVTest-viewing.ini','/chspace','0','/chi','0','/sid','101'
                        ) -PassThru
                    }
                    if ($retry) { $r.reselected_at=[DateTimeOffset]::Now.ToString('o') }
                }
            }
        }
        $r.player_exit=$player.ExitCode
        if (!$r.last_verified_host_t) { $r.last_verified_host_t=Read-TerrestrialLock }
        # A canceled T tune closes the owned control socket. PS can legitimately
        # spend up to 30 s restoring its S module, even if T never had a TS lock.
        # Scope this extended wait to a catalogue viewer on a TS188-capable board.
        $dfxViewer=$ViewingRequest -and $r.before.t_transport -ceq 'TS188' -and
            @($r.before.standards) -ccontains 'ISDB-T'
        $idleSeconds=if($dfxViewer){32}else{15}
        $r.after=Wait-Idle -Seconds $idleSeconds -RequireDrain:([bool]($r.last_verified_stream -or $r.last_verified_host_t))
        $r.viewer=Read-Viewer
        $r.state=if ($r.last_verified_host_t) { 'T_TS_DRAINED_AV_UNOBSERVED' }
        elseif ($r.last_verified_stream -and $r.viewer.video_bytes -gt 0 -and $r.viewer.audio_samples -gt 0) {
            'VIEWED_AND_DRAINED'
        } elseif ($r.last_verified_stream -and !$hasAvProbe) {
            'TS_DRAINED_AV_UNOBSERVED'
        } elseif ($r.last_verified_stream) { 'TS_ONLY_AND_DRAINED' } else { 'CLOSED_WITHOUT_VERIFIED_STREAM' }
    }
} catch {
    $r.state='STOPPED'
    $r.failure=$_.Exception.Message
    if ($relay) {
        Start-Sleep -Milliseconds 250
        if ($relay.LastError) { $r.connection_error=$relay.LastError }
    }
    if ($Probe) {
        [Console]::Error.WriteLine([string]$r.failure)
        if ($r.connection_error) { [Console]::Error.WriteLine([string]$r.connection_error) }
    } else {
        Write-Host $r.failure -ForegroundColor Red
        if ($r.connection_error) { Write-Host $r.connection_error -ForegroundColor Red }
    }
} finally {
    if ($r.failure -and $player -and !$player.HasExited) { $null=$player.CloseMainWindow() }
    if ($reader) { $reader.Dispose() }
    if ($monitor) { $monitor.Dispose() }
    if ($relay) {
        $r.relay_preconnected=$relay.WarmHits
        $r.relay_fresh=$relay.FreshStarts
        $relay.Dispose()
    }
    $r | ConvertTo-Json -Depth 16 | Set-Content -LiteralPath (Join-Path $run 'result.json') -Encoding utf8
    if ($ViewingRequest) {
        @{state=$r.state;failure=$r.failure;receipt=$run} | ConvertTo-Json -Compress |
            Set-Content -LiteralPath (Join-Path $watchControl 'result.json') -Encoding utf8
    }
    if (!$Probe) { Write-Host "Session: $run" }
}
if ($r.failure -or $r.state -in @('TS_ONLY_AND_DRAINED','CLOSED_WITHOUT_VERIFIED_STREAM','SCAN_STOPPED')) { exit 1 }
