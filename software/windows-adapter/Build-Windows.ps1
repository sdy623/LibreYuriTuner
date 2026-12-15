# SPDX-License-Identifier: GPL-3.0-or-later
# Build the B2 desktop adapter from the pinned original LibreYuriDTV source.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$DtvRepository,
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$StationGuide,
    [string]$LocalTvTestProfile,
    [string]$LocalLogoSeed,
    [string]$LocalChannelSeed
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$baseline = '5391ac63a98164078606ef97ce2c69d124cabb87'
$repo = (Resolve-Path -LiteralPath $DtvRepository).Path
$station = (Resolve-Path -LiteralPath $StationGuide).Path
$outputRoot = [IO.Path]::GetFullPath($Output, (Get-Location).ProviderPath)
if (Test-Path -LiteralPath $outputRoot) { throw 'Choose a new output directory; existing applications are not replaced.' }
$originalRoot = [IO.Path]::TrimEndingDirectorySeparator($repo) + [IO.Path]::DirectorySeparatorChar
if ($outputRoot.StartsWith($originalRoot, [StringComparison]::OrdinalIgnoreCase)) { throw 'Choose an output outside the original DTV checkout.' }
foreach ($file in 'carriers.tsv','catalog.tsv') {
    if (!(Test-Path -LiteralPath (Join-Path $station $file) -PathType Leaf)) { throw "Missing station guide file: $file" }
}

$playerFiles = @(
    'TVTest.exe','TVTest_Image.dll','TVTestVideoDecoder.ax','TVTest.style.ini','B25.tvcas',
    'Plugins/CasProcessor.tvtp','TVTest-viewing.ini',
    'BonDriver_YuriTuner.dll','BonDriver_YuriTuner.ini','BonDriver_YuriTuner.tsv','BonDriver_YuriTuner.ch2'
)
function Assert-Files([string]$InputDirectory, [string[]]$Names) {
    foreach ($file in $Names) {
        $item = Get-Item -LiteralPath (Join-Path $InputDirectory $file)
        if ($item.PSIsContainer) { throw "Expected a file: $file" }
    }
}
if ($LocalTvTestProfile) {
    $LocalTvTestProfile = (Resolve-Path -LiteralPath $LocalTvTestProfile).Path
    Assert-Files $LocalTvTestProfile $playerFiles
}
if ($LocalLogoSeed) {
    $LocalLogoSeed = (Resolve-Path -LiteralPath $LocalLogoSeed).Path
    Assert-Files $LocalLogoSeed @('LogoData','LogoData.ini')
}
if ($LocalChannelSeed) {
    $LocalChannelSeed = (Resolve-Path -LiteralPath $LocalChannelSeed).Path
    $seed = Get-Content -LiteralPath $LocalChannelSeed -Raw -Encoding utf8 | ConvertFrom-Json
    if ($seed.Version -ne 1 -or $seed.Host -cne 'libresdr-yuri.local' -or !$seed.Channels.Count) {
        throw 'Provide a populated v1 channel cache for libresdr-yuri.local.'
    }
}

$scratch = Join-Path (Split-Path -Parent $outputRoot) (
    '.windows-adapter-build-' + [guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $scratch
$archive = Join-Path $scratch 'upstream.zip'
$source = Join-Path $scratch 'source'
$staging = Join-Path $scratch 'portable'
git -C $repo archive --format=zip -o $archive $baseline -- Directory.Build.props src/GrIsdbtEvalSwitch src/Runtime src/BonDriver_LibreSDR
Expand-Archive -LiteralPath $archive -DestinationPath $source
$patch = Join-Path $PSScriptRoot 'libreyuridtv-b2.patch'
Push-Location -LiteralPath $source
try {
    git -c core.autocrlf=false apply --ignore-space-change --check $patch
    git -c core.autocrlf=false apply --ignore-space-change $patch
} finally { Pop-Location }
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'receiver') -Destination $source -Recurse
$ref = Join-Path $source 'station-reference'
$null = New-Item -ItemType Directory -Path $ref
foreach($file in 'carriers.tsv','catalog.tsv') { Copy-Item -LiteralPath (Join-Path $station $file) -Destination $ref }

# Restore uses the upstream package lock; no dotnet tool or elevation is needed at runtime.
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$project = Join-Path $source 'src/GrIsdbtEvalSwitch/GrIsdbtEvalSwitch.csproj'
$published = Join-Path $scratch 'publish'
dotnet publish $project -c Release -o $published -p:RestoreLockedMode=true -p:NuGetAudit=false

$null = New-Item -ItemType Directory -Path $staging
$applicationFiles = @(
    'LibreYuriTuner.exe','LibreYuriTuner.dll','LibreYuriTuner.deps.json','LibreYuriTuner.runtimeconfig.json',
    'Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll'
)
Assert-Files $published $applicationFiles
Assert-Files $published @('runtimes/win-x64/native/WebView2Loader.dll')
foreach ($file in $applicationFiles) { Copy-Item -LiteralPath (Join-Path $published $file) -Destination $staging }
$native = Join-Path $staging 'runtimes/win-x64/native'
$null = New-Item -ItemType Directory -Path $native -Force
Copy-Item -LiteralPath (Join-Path $published 'runtimes/win-x64/native/WebView2Loader.dll') -Destination $native
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'receiver') -Destination $staging -Recurse
foreach ($file in 'README.md','LICENSE') { Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $staging }
$dataReader=Join-Path $staging 'data-reader/yurituner'
$null=New-Item -ItemType Directory -Path $dataReader -Force
$core=Join-Path $PSScriptRoot '../../tools/isdbs-b2'
foreach ($module in '__init__','client','bml','carousel','transport') {
    Copy-Item -LiteralPath (Join-Path $core "service/yurituner/$module.py") -Destination $dataReader
}
Copy-Item -LiteralPath (Join-Path $core 'tuner/psi.py') -Destination (Join-Path $dataReader '_psi.py')
$notices = Join-Path $staging 'licenses'
$null = New-Item -ItemType Directory -Path $notices
Copy-Item -Path (Join-Path $PSScriptRoot 'upstream/*') -Destination $notices
Copy-Item -Path (Join-Path $source 'src/GrIsdbtEvalSwitch/ui/fonts/OFL-*.txt') -Destination $notices
$webPackage = Join-Path $env:USERPROFILE '.nuget/packages/microsoft.web.webview2/1.0.3650.58'
if ($env:NUGET_PACKAGES) { $webPackage = Join-Path $env:NUGET_PACKAGES 'microsoft.web.webview2/1.0.3650.58' }
foreach ($file in @(Get-ChildItem -LiteralPath $webPackage -File | Where-Object Name -Match 'license|notice')) {
    Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $notices ('WebView2-' + $file.Name))
}
foreach ($file in 'NOTICE.md','sources.tsv','CodePen.MIT','isdb-rs.LICENSE','isdb-rs.NOTICE') {
    $path = Join-Path $station $file
    if (Test-Path -LiteralPath $path -PathType Leaf) { Copy-Item -LiteralPath $path -Destination (Join-Path $notices ('station-' + $file)) }
}
if ($LocalTvTestProfile) {
    $profile = Join-Path $staging 'receiver/TVTest'
    $null = New-Item -ItemType Directory -Path (Join-Path $profile 'Plugins') -Force
    foreach ($file in $playerFiles) { Copy-Item -LiteralPath (Join-Path $LocalTvTestProfile $file) -Destination (Join-Path $profile $file) }
    $tap='Plugins/YuriData.tvtp'
    if (Test-Path -LiteralPath (Join-Path $LocalTvTestProfile $tap) -PathType Leaf) {
        Copy-Item -LiteralPath (Join-Path $LocalTvTestProfile $tap) -Destination (Join-Path $profile $tap)
    }
    $avProbe = 'Plugins/LibreYuri_ViewerProbe.tvtp'
    if (Test-Path -LiteralPath (Join-Path $LocalTvTestProfile $avProbe) -PathType Leaf) {
        Copy-Item -LiteralPath (Join-Path $LocalTvTestProfile $avProbe) -Destination (Join-Path $profile $avProbe)
    }
}
if ($LocalLogoSeed) {
    $logos = Join-Path $staging 'receiver/logo-seed'
    $null = New-Item -ItemType Directory -Path $logos
    foreach ($file in 'LogoData','LogoData.ini') { Copy-Item -LiteralPath (Join-Path $LocalLogoSeed $file) -Destination $logos }
}
if ($LocalChannelSeed) {
    $seeds = Join-Path $staging 'initial-channels'
    $null = New-Item -ItemType Directory -Path $seeds
    Copy-Item -LiteralPath $LocalChannelSeed -Destination (Join-Path $seeds 'channels-libresdr-yuri.local.json')
}
Move-Item -LiteralPath $staging -Destination $outputRoot
Write-Output "Application: $(Join-Path $outputRoot 'LibreYuriTuner.exe')"
Write-Output "Build source and intermediates: $scratch"
