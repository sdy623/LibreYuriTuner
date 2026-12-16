# SPDX-License-Identifier: GPL-3.0-or-later
[CmdletBinding(DefaultParameterSetName='Checkout')]
param(
    [Parameter(Mandatory,ParameterSetName='Checkout')][string]$DtvRepository,
    [Parameter(Mandatory,ParameterSetName='Archive')][string]$PinnedSourceArchive,
    [Parameter(Mandatory)][string]$Output,
    [string]$CMake='cmake',
    [string]$LocalTvTestProfile,
    [string]$TvTestTelemetrySdk,
    [switch]$ReviewedLocalCas,
    [string]$OfflineNuGetFeed
)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
$st=$PSScriptRoot
$base=Join-Path $st '../windows-adapter'
$root=(Resolve-Path (Join-Path $st '../..')).Path
$out=[IO.Path]::GetFullPath($Output,(Get-Location).ProviderPath)
$parent=(Resolve-Path -LiteralPath (Split-Path -Parent $out)).Path
if (Test-Path -LiteralPath $out) { throw 'Choose a new output directory; no existing installation is replaced.' }
if ($LocalTvTestProfile -and !$TvTestTelemetrySdk) { throw 'Set -TvTestTelemetrySdk to the LibreYuriDTV src/TvTestTelemetry directory.' }
if ($ReviewedLocalCas -and !$LocalTvTestProfile) { throw 'Reviewed local CAS requires a private TVTest profile.' }
if ($DtvRepository) {
    $repo=(Resolve-Path -LiteralPath $DtvRepository).Path
    if (($out+[IO.Path]::DirectorySeparatorChar).StartsWith($repo+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Choose an output outside the upstream checkout.'
    }
}
if ($LocalTvTestProfile) {
    $player=(Resolve-Path -LiteralPath $LocalTvTestProfile).Path
    $sdk=(Resolve-Path -LiteralPath $TvTestTelemetrySdk).Path
}
$job=Join-Path $parent ('.st02-build-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $job | Out-Null
$src=Join-Path $job 'source'
$private=Join-Path $job 'portable'
if ($DtvRepository) {
    $archive=Join-Path $job 'upstream.zip'
    git -C $repo archive --format=zip -o $archive 5391ac63a98164078606ef97ce2c69d124cabb87 -- Directory.Build.props src/GrIsdbtEvalSwitch src/Runtime src/BonDriver_LibreSDR
} else { $archive=(Resolve-Path -LiteralPath $PinnedSourceArchive).Path }
Expand-Archive -LiteralPath $archive -DestinationPath $src
Push-Location -LiteralPath $src
try {
    $patch=Join-Path $base 'libreyuridtv-b2.patch'
    git -c core.autocrlf=false apply --ignore-space-change --check $patch
    git -c core.autocrlf=false apply --ignore-space-change $patch
} finally {Pop-Location}
$overlay=(Resolve-Path (Join-Path $st 'overlay')).Path
foreach ($file in (Get-ChildItem -LiteralPath $overlay -Recurse -File)) {
    $rel=[IO.Path]::GetRelativePath($overlay,$file.FullName)
    Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $src $rel)
}
Copy-Item -LiteralPath (Join-Path $st 'receiver') -Destination $src -Recurse
$station=Join-Path $src 'station-reference'
New-Item -ItemType Directory -Path $station | Out-Null
foreach ($f in 'carriers.tsv','catalog.tsv') {
    Copy-Item -LiteralPath (Join-Path $root "LibreYuriTuner/station-guide/public/$f") -Destination $station
}

$env:DOTNET_CLI_TELEMETRY_OPTOUT='1'
$env:DOTNET_GENERATE_ASPNET_CERTIFICATE='false'
$project=Join-Path $src 'src/GrIsdbtEvalSwitch/GrIsdbtEvalSwitch.csproj'
$publish=Join-Path $job 'publish'
if ($OfflineNuGetFeed) {
    dotnet restore $project --locked-mode --source (Resolve-Path -LiteralPath $OfflineNuGetFeed).Path -p:NuGetAudit=false
    dotnet publish $project --no-restore -c Release -o $publish -m:1 -nr:false
} else {
    dotnet publish $project -c Release -o $publish -p:RestoreLockedMode=true -m:1 -nr:false
}
& "$st/tests/Test-ConsoleCardBoundary.ps1" -Binary "$publish/LibreYuriTuner.dll"
$native=Join-Path $job 'native'
& $CMake -S (Join-Path $st 'driver') -B $native -G 'Visual Studio 17 2022' -A x64 "-DBON_SDK=$(Join-Path $src 'src/BonDriver_LibreSDR')"
& $CMake --build $native --config Release --parallel 1 -- /nr:false
python -B (Join-Path $st 'tests/test_stream.py') $native

New-Item -ItemType Directory -Path "$private/runtimes/win-x64/native","$private/payload","$private/data-reader/yurituner","$private/licenses" -Force|Out-Null
foreach ($file in 'LibreYuriTuner.exe','LibreYuriTuner.dll','LibreYuriTuner.deps.json','LibreYuriTuner.runtimeconfig.json','Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll','runtimes/win-x64/native/WebView2Loader.dll') {
    Copy-Item -LiteralPath (Join-Path $publish $file) -Destination (Join-Path $private $file)
}
Copy-Item -LiteralPath "$native/Release/BonDriver_YuriTuner.dll" -Destination "$private/payload"
Copy-Item -LiteralPath (Join-Path $st 'receiver') -Destination $private -Recurse
$core=Join-Path $root 'tools/isdbs-b2'
foreach ($name in '__init__','client','carousel','transport') { Copy-Item -LiteralPath "$core/service/yurituner/$name.py" -Destination "$private/data-reader/yurituner" }
Copy-Item -LiteralPath "$st/data-reader/bml.py" -Destination "$private/data-reader/yurituner/bml.py"
Copy-Item -LiteralPath "$core/tuner/psi.py" -Destination "$private/data-reader/yurituner/_psi.py"
foreach ($file in 'README.md','README.ja.md','LICENSE','NOTICE.md') { Copy-Item -LiteralPath (Join-Path $st $file) -Destination $private }
Copy-Item (Join-Path $base 'upstream/*') -Destination "$private/licenses"
Copy-Item "$src/src/GrIsdbtEvalSwitch/ui/fonts/OFL-*.txt" -Destination "$private/licenses"
$webRepo=if($env:NUGET_PACKAGES){$env:NUGET_PACKAGES}else{Join-Path $env:USERPROFILE '.nuget/packages'}
foreach ($file in (Get-ChildItem -LiteralPath (Join-Path $webRepo 'microsoft.web.webview2/1.0.3650.58') -File | Where-Object Name -Match 'license|notice')) {
    Copy-Item -LiteralPath $file.FullName -Destination (Join-Path "$private/licenses" ('WebView2-'+$file.Name))
}
foreach ($file in 'NOTICE.md','sources.tsv','CodePen.MIT','isdb-rs.LICENSE','isdb-rs.NOTICE') {
    Copy-Item -LiteralPath (Join-Path $root "LibreYuriTuner/station-guide/public/$file") -Destination "$private/licenses/station-$file"
}

if ($LocalTvTestProfile) {
    # Copy only the named player/video entries, never user INI, saved channels, CAS or unknown plugins.
    $seed=Join-Path $private 'receiver/TVTest-dfx-st-seed'
    New-Item -ItemType Directory -Path (Join-Path $seed 'Plugins') -Force|Out-Null
    foreach ($file in 'TVTest.exe','TVTest_Image.dll','TVTestVideoDecoder.ax','TVTest.style.ini') {
        $item=Get-Item -LiteralPath (Join-Path $player $file) -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Invalid local player: $file" }
        Copy-Item -LiteralPath $item.FullName -Destination (Join-Path $seed $file)
    }
    $tap=Join-Path $job 'tap'
    & $CMake -S (Join-Path $base 'viewer') -B $tap -G 'Visual Studio 17 2022' -A x64 "-DTELEMETRY=$sdk"
    & $CMake --build $tap --config Release --parallel 1 -- /nr:false
    Copy-Item -LiteralPath "$tap/Release/YuriData.tvtp" -Destination "$seed/Plugins"
    Copy-Item -LiteralPath "$private/payload/BonDriver_YuriTuner.dll" -Destination $seed
    if ($ReviewedLocalCas) {
        & "$st/policy/Enable-ReviewedLocalCas.ps1" -Profile $seed -LocalProfile $player -PolicyRoot "$private/receiver/profile"
    } else {
        Copy-Item -LiteralPath "$private/receiver/profile/TVTest-template.ini" -Destination "$seed/TVTest-viewing.ini"
    }
    Set-Content -LiteralPath "$seed/BonDriver_YuriTuner.ini" -Encoding ascii -Value @('[Receiver]','Host=127.0.0.1','Port=21520')
    & "$private/receiver/profile/Check-ReceiveOnly.ps1" -Profile $seed
}
if (Test-Path -LiteralPath $out) { throw 'The destination was created during the build. No files were replaced.' }
Move-Item -LiteralPath $private -Destination $out
Write-Output "Application: $(Join-Path $out 'LibreYuriTuner.exe')"
Write-Output "Build intermediates: $job"
