# SPDX-License-Identifier: GPL-3.0-or-later
# Called inside a new, disposable build output. Reads only the user-supplied local profile.
param(
    [Parameter(Mandatory)][string]$Profile,
    [Parameter(Mandatory)][string]$LocalProfile,
    [Parameter(Mandatory)][string]$PolicyRoot
)
$ErrorActionPreference='Stop'
# These are integrity identifiers of the reviewed x64 profile, not downloads.
# Unreviewed combinations use a build without -ReviewedLocalCas.
$approved=[ordered]@{
    'TVTest.exe'='C24F6104CBC9850FC5E378D349719BEC15460EA6B4FE3C142531A47C1F4BF2B8'
    'B25.tvcas'='F47D89B50EB380477ADC0F5F114C44766EBCA71B013E81FB528691E6B1AF39E5'
    'Plugins/CasProcessor.tvtp'='0832C52B49B187188DCA38135941B5041773EB8DB7BCC8F9F5BA9295F6B72C3B'
    'Plugins/LibreYuri_ViewerProbe.tvtp'='98B71698AA5A9751847B8240F24F4A246EE99CDA8C66209F4E3AAC478A987C8D'
}
function Read-ExactFile([string]$Path) {
    $i=Get-Item -LiteralPath $Path -Force
    if ($i.PSIsContainer -or ($i.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Not a regular player file: $Path" }
    ,([IO.File]::ReadAllBytes($i.FullName))
}
function Pin([byte[]]$Bytes) {
    [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($Bytes))
}
$source=(Resolve-Path -LiteralPath $LocalProfile).Path
foreach ($dir in $source,(Join-Path $source 'Plugins')) {
    if ((Get-Item -LiteralPath $dir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked player directory.' }
}
$checked=@{}
foreach ($key in $approved.Keys) {
    $b=Read-ExactFile (Join-Path $source $key)
    if ((Pin $b) -cne $approved[$key]) { throw "Unavailable reviewed CAS combination: $key. Build without -ReviewedLocalCas." }
    $checked[$key]=$b
}
if ((Pin (Read-ExactFile (Join-Path $Profile 'TVTest.exe'))) -cne $approved['TVTest.exe']) { throw 'Different player in staging.' }
foreach($key in $approved.Keys | Where-Object {$_ -cne 'TVTest.exe'}) {
    $p=Join-Path $Profile $key
    if (Test-Path -LiteralPath $p) { throw 'Refuse to replace a plugin.' }
    [IO.File]::WriteAllBytes($p,$checked[$key])
}
# The native driver and BML tap were built from this checkout inside the same new output.
foreach ($key in 'BonDriver_YuriTuner.dll','Plugins/YuriData.tvtp') {
    $approved[$key]=Pin (Read-ExactFile (Join-Path $Profile $key))
}
$approved | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $PolicyRoot 'ProtectedPlayer.json') -Encoding utf8
foreach ($f in 'TVTest-template.ini','Check-ReceiveOnly.ps1') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $f) -Destination $PolicyRoot
}
Copy-Item -LiteralPath (Join-Path $PolicyRoot 'TVTest-template.ini') -Destination (Join-Path $Profile 'TVTest-viewing.ini')
