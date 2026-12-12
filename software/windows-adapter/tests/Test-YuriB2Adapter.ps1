# Exercises the adapter shipped in the actual desktop binary without running the receiver or TVTest.
param([string]$Binary = (Join-Path $PSScriptRoot '../src/GrIsdbtEvalSwitch/bin/Release/net8.0-windows/LibreYuriDTV.TVTest.dll'))
$ErrorActionPreference = 'Stop'
$scratch = Join-Path $PSScriptRoot "artifacts/yuri-b2-$([guid]::NewGuid().ToString('N'))"
New-Item -Path $scratch -ItemType Directory -Force | Out-Null
$mock = Join-Path $scratch 'mock launcher.ps1'
Copy-Item (Join-Path $PSScriptRoot 'fixtures/yuri-b2/fake-launcher.ps1') $mock
$assembly = [Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $Binary).Path)
$class = $assembly.GetType('GrIsdbtEvalSwitch.YuriB2Receiver', $true)
$flags = [Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
$adapter = $class.GetConstructors($flags)[0].Invoke([object[]]@([string]$mock))
function Invoke-TestMethod($Name, [object[]]$Parameters, [switch]$OnInstance, [switch]$Await) {
    $arguments = [object[]]::new($Parameters.Count)
    for ($i=0; $i -lt $arguments.Length; $i++) { $arguments[$i] = $Parameters[$i].PSObject.BaseObject }
    $result = $class.GetMethod($Name, $flags).Invoke($(if ($OnInstance) {$adapter} else {$null}), $arguments)
    if ($Await) { return $result.GetAwaiter().GetResult() }
    return $result
}
function Assert($Condition, $Description) {
    if (!$Condition) { throw $Description }
    Write-Output "PASS $Description"
}
function AssertReject($Call, $Description) {
    $rejected = $false
    try { & $Call | Out-Null } catch { $rejected = $true }
    Assert $rejected $Description
}
$none = [Threading.CancellationToken]::None
$hostName = '192.0.2.15'
$previous = $env:YURI_TEST_STATE
try {
    Assert ((Invoke-TestMethod NormalizeHost @('ip:192.0.2.15')) -eq $hostName) 'Valid IPv4 candidate uses the existing URI shape'
    foreach ($bad in 'http://192.0.2.15','192.0.2.15 -Probe','192.0.2.15:87','192.002.0.15','::1') {
        AssertReject { Invoke-TestMethod NormalizeHost @($bad) } "Reject host: $bad"
    }
    $hz = Invoke-TestMethod ScanIfHz @('1318.000')
    Assert ($hz -eq 1318000000) 'IF converted exactly from MHz to Hz'
    foreach ($bad in '1318,1049','1318.0000001','0','6000.01') {
        AssertReject { Invoke-TestMethod ScanIfHz @($bad) } "Reject scan IF: $bad"
    }
    $env:YURI_TEST_STATE='ready'
    $probe = Invoke-TestMethod ProbeAsync @($hostName,$none) -OnInstance -Await
    Assert ((Invoke-TestMethod StatusKey @($probe)) -eq 'b2Ready') 'Ready response parsed between display messages'
    $env:YURI_TEST_STATE='busy'
    $probe = Invoke-TestMethod ProbeAsync @($hostName,$none) -OnInstance -Await
    Assert ((Invoke-TestMethod StatusKey @($probe)) -eq 'b2Busy') 'Busy does not imply launcher readiness'
    $env:YURI_TEST_STATE='unpaired'
    AssertReject { Invoke-TestMethod ProbeAsync @($hostName,$none) -OnInstance -Await } 'Unpaired response rejected'
    $env:YURI_TEST_STATE='invalid'
    AssertReject { Invoke-TestMethod ProbeAsync @($hostName,$none) -OnInstance -Await } 'Wrong backend identity rejected'
    $env:YURI_TEST_STATE='ready'
    $one=[long[]]@($hz)
    $report = Invoke-TestMethod ScanAsync @($hostName,$one,$false) -OnInstance -Await
    Assert ($report.GetProperty('attempts')[0].GetProperty('locked').GetBoolean()) 'Explicit scan produced a scoped report'
    Assert ($report.GetProperty('channels').GetArrayLength() -eq 0) 'Default scan report displays no NHK service'
    $plan=@(Invoke-TestMethod LoadBsPlan @())
    $band=[long[]]$plan.ifHz
    $expected='1049480000,1087840000,1126200000,1202920000,1279640000,1318000000,1394720000,1433080000,1471440000'
    Assert (($band -join ',') -eq $expected) 'Only the nine canonical first-generation BS centers, with no 4K/8K/CS'
    $report = Invoke-TestMethod ScanAsync @($hostName,$band,$true) -OnInstance -Await
    Assert (($report.GetProperty('attempts').GetArrayLength() -eq 9) -and $report.GetProperty('channels')[0].GetProperty('sid').GetInt32() -eq 101) 'Exact band order and explicit NHK opt-in observed'
    $env:YURI_TEST_STATE='swapped'
    AssertReject { Invoke-TestMethod ScanAsync @($hostName,$band,$false) -OnInstance -Await } 'Reject a reordered frequency receipt'
    $env:YURI_TEST_STATE='wrong-policy'
    AssertReject { Invoke-TestMethod ScanAsync @($hostName,$one,$false) -OnInstance -Await } 'Reject a report for a different NHK policy'
    $env:YURI_TEST_STATE='partial'
    $report = Invoke-TestMethod ScanAsync @($hostName,$one,$false) -OnInstance -Await
    Assert ($report.GetProperty('failure').GetString() -eq 'Partial scan fixture' -and !$report.GetProperty('performance').GetProperty('drained').GetBoolean()) 'Boundary exposes partial results without claiming success or drain'
    AssertReject { Invoke-TestMethod WatchAsync @($hostName,$false) -OnInstance -Await } 'Native watch gate rejects unchecked NHK'
    Invoke-TestMethod WatchAsync @($hostName,$true) -OnInstance -Await | Out-Null
    $calls = @(Get-Content -LiteralPath (Join-Path $scratch 'calls.jsonl') | ConvertFrom-Json)
    Assert (($calls.mode -join ',') -eq 'probe,probe,probe,probe,scan,scan,scan,scan,scan,watch') 'Only the intended test launcher actions ran'
    Assert ($calls[4].if_hz -eq '1318000000' -and $calls[4].confirmed -and !$calls[4].allow_nhk) 'Single IF and explicit confirmation passed as separate arguments'
    Assert ($calls[5].if_hz -eq $expected -and $calls[5].confirmed -and $calls[5].allow_nhk) 'All planned IFs sent in exactly one explicitly confirmed request'
    Assert (!$calls[-1].confirmed -and !$calls[-1].if_hz -and $calls[-1].allow_nhk) 'Watching forwards NHK opt-in to the existing launcher, not scan flags'
    Write-Output "Evidence: $scratch"
} finally {
    $env:YURI_TEST_STATE=$previous
}
