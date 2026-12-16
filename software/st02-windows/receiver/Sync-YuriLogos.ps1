# Seed the new B2 player with the existing local TVTest logo cache.
param(
    [Parameter(Mandatory)][string]$Profile,
    [string]$SourceProfile = (Join-Path $PSScriptRoot 'logo-seed')
)
$ErrorActionPreference = 'Stop'
$destination = (Resolve-Path -LiteralPath $Profile).Path
$old = [IO.Path]::GetFullPath($SourceProfile)
$installed = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'TVTest'))
if ($destination -ieq $old -or $destination -ieq $installed -or
    ((Get-Item -LiteralPath $destination).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Select the new B2 TVTest profile, not the original player.'
}
$ini = Join-Path $destination 'TVTest-viewing.ini'
if (!(Test-Path -LiteralPath $ini -PathType Leaf)) { throw 'The B2 viewing profile has no TVTest-viewing.ini.' }

# Preserve the INI encoding and other TVTest settings. Keep the received
# broadcast cache on exit, even on machines without any historic logos.
$reader = [IO.StreamReader]::new($ini, [Text.UTF8Encoding]::new($false), $true)
try { $settings = $reader.ReadToEnd(); $encoding = $reader.CurrentEncoding }
finally { $reader.Dispose() }
$section = [regex]::Match($settings, '(?ms)^\[Settings\][^\S\r\n]*\r?\n(?<body>.*?)(?=^\[|\z)')
if (!$section.Success) { throw 'The B2 viewing profile has no [Settings] section.' }
$oldBody = $section.Groups['body']
$newline = if ($settings.Contains("`r`n")) { "`r`n" } else { "`n" }
$key = [regex]::new('(?mi)^SaveLogoData=[^\r\n]*')
$newBody = if ($key.IsMatch($oldBody.Value)) {
    $key.Replace($oldBody.Value, 'SaveLogoData=yes')
} else { "SaveLogoData=yes" + $newline + $oldBody.Value }
if ($newBody -cne $oldBody.Value) {
    $temp = "$ini.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllText($temp, $settings.Remove($oldBody.Index, $oldBody.Length).Insert($oldBody.Index, $newBody), $encoding)
        [IO.File]::Move($temp, $ini, $true)
    } finally { [IO.File]::Delete($temp) }
}

$data = Join-Path $destination 'LogoData'
$map = Join-Path $destination 'LogoData.ini'
$hasData = Test-Path -LiteralPath $data -PathType Leaf
$hasMap = Test-Path -LiteralPath $map -PathType Leaf
if ($hasData -or $hasMap) {
    return $(if ($hasData -and $hasMap) { 'logo_cache_preserved' } else { 'partial_logo_cache_preserved' })
}
$dataFrom = Join-Path $old 'LogoData'
$mapFrom = Join-Path $old 'LogoData.ini'
if (!(Test-Path -LiteralPath $dataFrom -PathType Leaf) -or !(Test-Path -LiteralPath $mapFrom -PathType Leaf)) {
    return 'broadcast_logo_save_enabled'
}
# LogoData and LogoData.ini are a pair. Validate the original cache before
# copying, but never edit it or replace a cache learned in the new player.
$bytes = [IO.File]::ReadAllBytes($dataFrom)
if ($bytes.Length -lt 16 -or [Text.Encoding]::ASCII.GetString($bytes,0,8) -cne 'LogoData' -or
    [BitConverter]::ToUInt32($bytes,8) -gt 1 -or [BitConverter]::ToUInt32($bytes,12) -eq 0 -or
    !(Select-String -LiteralPath $mapFrom -Quiet -Pattern '^\[LogoIDMap\]$')) {
    return 'broadcast_logo_save_enabled'
}
$suffix = '.' + [guid]::NewGuid().ToString('N') + '.tmp'
$copiedData = $false
try {
    [IO.File]::WriteAllBytes($data + $suffix, $bytes)
    [IO.File]::Copy($mapFrom, $map + $suffix, $false)
    [IO.File]::Move($data + $suffix, $data)
    $copiedData = $true
    [IO.File]::Move($map + $suffix, $map)
} catch {
    if ($copiedData) { [IO.File]::Delete($data) }
    throw
} finally {
    [IO.File]::Delete($data + $suffix)
    [IO.File]::Delete($map + $suffix)
}
'logo_cache_seeded'
