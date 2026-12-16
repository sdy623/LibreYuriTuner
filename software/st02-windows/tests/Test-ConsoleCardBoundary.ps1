# SPDX-License-Identifier: GPL-3.0-or-later
param([Parameter(Mandatory)][string]$Binary)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Reflection.Metadata
$reader=[System.Reflection.PortableExecutable.PEReader]::new([IO.File]::OpenRead((Resolve-Path -LiteralPath $Binary).Path))
try {
    $metadata=[System.Reflection.Metadata.PEReaderExtensions]::GetMetadataReader($reader)
    $imports=@(
        foreach ($h in $metadata.MethodDefinitions) {
            $method=$metadata.GetMethodDefinition($h)
            if (($method.Attributes -band [Reflection.MethodAttributes]::PinvokeImpl) -eq 0) {continue}
            $native=$method.GetImport()
            $module=$metadata.GetString($metadata.GetModuleReference($native.Module).Name)
            $name=$metadata.GetString($native.Name)
            if ($module -ieq 'winscard.dll' -or $name -like '*SCard*') { "$($module):$name" }
        }
    )
    $expected=@('winscard.dll:SCardEstablishContext','winscard.dll:SCardGetStatusChangeW',
                'winscard.dll:SCardListReadersW','winscard.dll:SCardReleaseContext')
    if (Compare-Object $expected $imports) {throw "Unexpected smart card imports: $imports"}
} finally { $reader.Dispose() }
'PASS: console queries card presence only'
