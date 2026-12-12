# Tests the actual compiled library and LIST adapter, without receiver, keys, card or TVTest.
param([string]$Binary=(Join-Path $PSScriptRoot 'artifacts/bs-library-build/LibreYuriDTV.TVTest.dll'))
$ErrorActionPreference='Stop'
$scratch=Join-Path $PSScriptRoot "artifacts/yuri-library-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Path $scratch | Out-Null
$mock=Join-Path $scratch 'launcher.ps1'
Copy-Item (Join-Path $PSScriptRoot 'fixtures/yuri-b2/fake-launcher.ps1') $mock
$assembly=[Reflection.Assembly]::LoadFrom((Resolve-Path -LiteralPath $Binary).Path)
$adapter=$assembly.GetType('GrIsdbtEvalSwitch.YuriB2Receiver',$true)
$library=$assembly.GetType('GrIsdbtEvalSwitch.YuriChannelLibrary',$true)
$reference=$assembly.GetType('GrIsdbtEvalSwitch.YuriChannelReference',$true)
$binding=[Reflection.BindingFlags]'Public,NonPublic,Instance,Static'
$receiver=$adapter.GetConstructors($binding)[0].Invoke([object[]]@([string]$mock))
$client='192.0.2.15'
$storePath=Join-Path $scratch 'state'
$store=$library.GetConstructors($binding)[0].Invoke([object[]]@([string]$storePath))
$load=$library.GetMethod('Load',$binding)
$merge=$library.GetMethod('Merge',$binding)
$read=$library.GetMethod('ReadChannels',$binding)
$list=$adapter.GetMethod('ListChannelsAsync',$binding)
$now=[DateTimeOffset]::Parse('2026-12-12T18:47:40+09:00')
$next=$now.AddMinutes(5)
$none=[Threading.CancellationToken]::None
function Assert($condition,$message) { if (!$condition) {throw $message}; "PASS $message" }
function Rows([string]$json,[string]$source,[DateTimeOffset]$date,[bool]$allowNhk) {
    $d=[System.Text.Json.JsonDocument]::Parse($json)
    try { return ,$read.Invoke($null,[object[]]@($d.RootElement,$date,$source,$allowNhk)) }
    finally {$d.Dispose()}
}
$before=$env:YURI_TEST_STATE
try {
    $env:YURI_TEST_STATE='ready'
    $normal=$list.Invoke($receiver,[object[]]@($client,$false,$none)).GetAwaiter().GetResult()
    Assert ($normal.GetArrayLength() -eq 1) 'Read-only LIST without NHK'
    $rows=$read.Invoke($null,[object[]]@($normal,$now,'yuri_list',$false))
    $cached=$merge.Invoke($store,[object[]]@($client,$rows))
    Assert ($cached.Count -eq 1 -and $null -eq $cached[0].Onid) 'Missing ONID is saved and kept unknown'
    $env:YURI_TEST_STATE='empty-list'
    $empty=$list.Invoke($receiver,[object[]]@($client,$false,$none)).GetAwaiter().GetResult()
    $rows=$read.Invoke($null,[object[]]@($empty,$next,'yuri_list',$false))
    Assert ($merge.Invoke($store,[object[]]@($client,$rows)).Count -eq 1) 'Empty board response does not replace cache'
    $env:YURI_TEST_STATE='wrong-policy'
    $rejected=$false
    try { $list.Invoke($receiver,[object[]]@($client,$false,$none)).GetAwaiter().GetResult() | Out-Null } catch { $rejected=$true }
    Assert $rejected 'Reject a LIST receipt with different NHK policy'
    $env:YURI_TEST_STATE='unpaired'
    $rejected=$false
    try { $list.Invoke($receiver,[object[]]@($client,$false,$none)).GetAwaiter().GetResult() | Out-Null } catch { $rejected=$true }
    Assert ($rejected -and $load.Invoke($store,[object[]]@($client)).Count -eq 1) 'Unreachable device leaves saved channel alone'
    $env:YURI_TEST_STATE='ready'
    $withNhk=$list.Invoke($receiver,[object[]]@($client,$true,$none)).GetAwaiter().GetResult()
    $rows=$read.Invoke($null,[object[]]@($withNhk,$next,'yuri_list',$true))
    $cache=$merge.Invoke($store,[object[]]@($client,$rows))
    Assert ($cache.Count -eq 2) 'Explicit NHK opt-in imports an additional real service'
    Assert ($read.Invoke($null,[object[]]@($withNhk,$next,'yuri_list',$false)).Count -eq 1) 'Native library sanitizer rejects unchecked NHK even if returned'
    $referenceArgs=[object[]]::new(1)
    $referenceArgs[0]=$adapter.GetMethod('LoadBsPlan',$binding).Invoke($null,@())
    $references=$reference.GetMethod('Load',$binding).Invoke($null,$referenceArgs)
    $nameFor=$reference.GetMethod('NameFor',$binding)
    Assert ($nameFor.Invoke($references,[object[]]@($cache[0])) -eq 'BS朝日' -and $null -eq $cache[0].Onid) 'Unique reference label adds no received ONID'
    Assert ($null -eq $nameFor.Invoke($references,[object[]]@($cache[1]))) 'No NHK row added from public reference'

    $rows=Rows '[{"if_hz":1049480000,"tsid":16400,"sid":151,"onid":4,"name":"BS ASAHI"}]' 'scan' $next $false
    $cache=$merge.Invoke($store,[object[]]@($client,$rows))
    Assert ($cache.Count -eq 2 -and $cache[0].Onid -eq 4 -and $cache[0].Name -eq 'BS ASAHI') 'Fresh identified scan upgrades the matching row, not other carriers'
    Assert ($null -eq $nameFor.Invoke($references,[object[]]@($cache[0]))) 'Reference never replaces a received name'
    $rows=Rows '[{"if_hz":1049480000,"tsid":16400,"sid":151,"onid":5,"name":"SID 151"}]' 'scan' $next $false
    $cache=$merge.Invoke($store,[object[]]@($client,$rows))
    Assert ($cache.Count -eq 3 -and $cache[0].Onid -eq 4 -and $cache[1].Onid -eq 5) 'Both conflicting confirmed ONIDs are retained'
    Assert ($null -eq $nameFor.Invoke($references,[object[]]@($cache[1]))) 'Reference label rejected when known ONID differs'
    $rows=Rows '[{"if_hz":1049480000,"tsid":16400,"sid":151,"onid":4,"name":"SID 151"}]' 'yuri_list' ($next.AddMinutes(5)) $false
    $cache=$merge.Invoke($store,[object[]]@($client,$rows))
    Assert ($cache[0].Source -eq 'scan' -and $cache[0].Name -eq 'BS ASAHI') 'LIST fetch time does not overwrite a direct scan'
    $restart=$library.GetConstructors($binding)[0].Invoke([object[]]@([string]$storePath))
    Assert ($load.Invoke($restart,[object[]]@($client)).Count -eq 3) 'A fresh client rebuilds the library from disk'
    Assert ($load.Invoke($restart,[object[]]@('192.0.2.16')).Count -eq 0) 'A different receiver cannot inherit this channel list'
    $calls=@(Get-Content -LiteralPath (Join-Path $scratch 'calls.jsonl') | ConvertFrom-Json)
    Assert ($calls.Count -eq 5 -and @($calls | Where-Object mode -ne 'list').Count -eq 0 -and !$calls[0].allow_nhk -and $calls[-1].allow_nhk) 'All sync tests issue only LIST; opt-in is explicit'
}
finally { $env:YURI_TEST_STATE=$before }
