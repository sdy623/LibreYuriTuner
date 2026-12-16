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
    if (!$found) { throw 'No receive-only TS processor settings. Playback blocked.' }
    return $values
}
$expected=Read-Settings (Join-Path $PSScriptRoot 'TVTest-template.ini')
$actual=Read-Settings (Join-Path $Profile 'TVTest-viewing.ini')
$tap=Test-Path -LiteralPath (Join-Path $Profile 'Plugins/YuriData.tvtp') -PathType Leaf
if (!$tap) {
    $expected.Remove('Processor0.GUID')
    $expected.Remove('Processor0.EnableProcessing')
    $expected['SettingsCount']='0'
} else {
    # TVTest persists these blank defaults for the receive-only tap on exit.
    foreach ($key in 'Processor0.DefaultModule','Processor0.DefaultDevice','Processor0.DefaultFilter') {
        if ($actual.ContainsKey($key)) {
            if ($actual[$key] -cne '') { throw 'Unexpected data tap processor setting. Playback blocked.' }
            $actual.Remove($key)
        }
    }
}
if ($actual.Count -ne $expected.Count) { throw 'Unknown TS processor setting. Playback blocked.' }
foreach ($k in $expected.Keys) {
    if (!$actual.ContainsKey($k) -or $actual[$k] -cne $expected[$k]) { throw 'TS processor mismatch. Playback blocked.' }
}
if (Get-ChildItem -Force -File -LiteralPath $Profile -Filter '*.tvcas') {
    throw 'Conditional-access module in isolated profile. Playback blocked.'
}
$allowed=@()
if ($tap) { $allowed+='YuriData.tvtp' }
if (Test-Path -LiteralPath (Join-Path $Profile 'Plugins/LibreYuri_ViewerProbe.tvtp') -PathType Leaf) { $allowed+='LibreYuri_ViewerProbe.tvtp' }
$installed=@(Get-ChildItem -Force -File -LiteralPath (Join-Path $Profile 'Plugins') -Filter '*.tvtp' | ForEach-Object Name)
if (Compare-Object $allowed $installed) { throw 'Unexpected TVTest plugin inventory. Playback blocked.' }
