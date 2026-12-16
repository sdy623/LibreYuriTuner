param([Parameter(Mandatory)][string]$Profile)
$ErrorActionPreference='Stop'
# Fail closed: do not trust persisted defaults, duplicated keys or a second
# processor section. No runtime enable/repair action or smart card API here.
function Read-Settings([string]$File) {
    $active=$false
    $found=$false
    $values=@{}
    foreach ($line in [IO.File]::ReadAllLines((Resolve-Path -LiteralPath $File).Path)) {
        $s=$line.Trim()
        if ($line.Contains([char]0)) { throw 'Invalid INI data. Playback blocked.' }
        if (!$s -or $s.StartsWith(';')) { continue }
        if ($s -match '^(?:DriverDirectory|PluginDirectory)\s*=\s*\S') { throw 'External playback directory. Playback blocked.' }
        if ($s.StartsWith('[')) {
            if ($s -notmatch '^\[([^\[\]]+)\]$') { throw 'Malformed TVTest section.' }
            $active=$Matches[1].Trim() -eq 'TSProcessor'
            if ($active -and $found) { throw 'Duplicate TS processor settings.' }
            if ($active) { $found=$true }
        } elseif ($active) {
            $pair=$s.Split('=',2)
            $key=$pair[0].Trim()
            if ($pair.Length -ne 2 -or $values.ContainsKey($key)) { throw 'Invalid TVTest processor property.' }
            $values[$key]=$pair[1].Trim()
        }
    }
    if (!$found -or $values['Processor0.Property0.Name'] -cne 'EnableContract' -or
        $values['Processor0.Property0.Value'] -cne 'False' -or
        $values['Processor0.DefaultDevice'] -cne 'SmartCard' -or
        $values['Processor0.DefaultModule'] -cne 'B25.tvcas' -or
        $values['Processor0.EnableProcessing'] -cne 'yes' -or
        $values['Processor0.Property2.Name'] -cne 'SpecificServiceDecoding' -or
        $values['Processor0.Property2.Value'] -cne 'True') { throw 'Missing protected smart card settings. Playback blocked.' }
    return $values
}
$expected=Read-Settings (Join-Path $PSScriptRoot 'TVTest-template.ini')
$actual=Read-Settings (Join-Path $Profile 'TVTest-viewing.ini')
# TVTest may persist these three *empty* tap fields on exit.
foreach ($key in 'Processor1.DefaultModule','Processor1.DefaultDevice','Processor1.DefaultFilter') {
    if ($actual.ContainsKey($key)) {
        if ($actual[$key] -cne '') { throw 'Unexpected data tap processor setting. Playback blocked.' }
        $actual.Remove($key)
    }
}
if ($actual.Count -ne $expected.Count) { throw 'Unknown TS processor setting. Playback blocked.' }
foreach ($k in $expected.Keys) {
    if (!$actual.ContainsKey($k) -or $actual[$k] -cne $expected[$k]) { throw 'TS processor mismatch. Playback blocked.' }
}
$allowed=@('CasProcessor.tvtp','YuriData.tvtp','LibreYuri_ViewerProbe.tvtp')
$installed=@(Get-ChildItem -Force -File -LiteralPath (Join-Path $Profile 'Plugins') -Filter '*.tvtp' | ForEach-Object Name)
if (Compare-Object $allowed $installed) { throw 'Unexpected TVTest plugin inventory. Playback blocked.' }
$modules=@(Get-ChildItem -Force -File -LiteralPath $Profile -Filter '*.tvcas')
if ($modules.Count -ne 1 -or $modules[0].Name -cne 'B25.tvcas') { throw 'Unexpected card module. Playback blocked.' }
# Bind the no-update policy to the reviewed local player, CAT-filtering driver and modules.
# An older raw BonDriver with exactly the same filename must not be accepted.
foreach ($dir in $Profile,(Join-Path $Profile 'Plugins')) {
    if ((Get-Item -Force -LiteralPath $dir).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked player directory.' }
}
$pins=Get-Content -LiteralPath (Join-Path $PSScriptRoot 'ProtectedPlayer.json') -Raw | ConvertFrom-Json
foreach ($name in 'TVTest.exe','BonDriver_YuriTuner.dll','B25.tvcas','Plugins/CasProcessor.tvtp','Plugins/YuriData.tvtp','Plugins/LibreYuri_ViewerProbe.tvtp') {
    $item=Get-Item -Force -LiteralPath (Join-Path $Profile $name)
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Linked player file.' }
    $sha=[Security.Cryptography.SHA256]::Create()
    try { $actualPin=[BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes($item.FullName))).Replace('-','') }
    finally { $sha.Dispose() }
    if ($actualPin -cne $pins.$name) {
        throw "Protected player mismatch: $name. Playback blocked."
    }
}
