function Get-YuriPython {
    # Standard Python.org registration comes first; a Store alias is not proof
    # of an installed interpreter. Resolve one concrete file for all modes.
    $candidates=[Collections.Generic.List[string]]::new()
    foreach ($reg in 'HKCU:\Software\Python\PythonCore','HKLM:\Software\Python\PythonCore','HKLM:\Software\WOW6432Node\Python\PythonCore') {
        $versions=@(Get-ChildItem -LiteralPath $reg -ErrorAction SilentlyContinue |
            Where-Object PSChildName -Match '^3\.\d+$' |
            Sort-Object { [version]$_.PSChildName } -Descending)
        foreach ($edition in $versions) {
            $key=Get-Item -LiteralPath ($edition.PSPath+'\InstallPath') -ErrorAction SilentlyContinue
            if ($null -eq $key) { continue }
            $exe=[string]$key.GetValue('ExecutablePath')
            if (!$exe) {
                $dir=[string]$key.GetValue('')
                if ($dir) { $exe=Join-Path $dir 'python.exe' }
            }
            if ($exe) { $candidates.Add($exe) }
        }
    }
    foreach ($cmd in @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $candidates.Add($cmd.Source)
    }
    foreach ($exe in ($candidates | Select-Object -Unique)) {
        if (![IO.Path]::IsPathFullyQualified($exe) -or [IO.Path]::GetFileName($exe) -ne 'python.exe' -or
            $exe -match '[\\/]Microsoft[\\/]WindowsApps[\\/]' -or
            !(Test-Path -LiteralPath $exe -PathType Leaf)) { continue }
        try {
            $version=& $exe -I -B -c 'import sys; print(sys.version_info >= (3, 10))' 2>$null
            if ($LASTEXITCODE -eq 0 -and $version -ceq 'True') { return $exe }
        } catch [System.Management.Automation.ApplicationFailedException] { }
    }
    throw 'LibreYuriTuner requires an installed Python 3.10 or later for channel preparation, scans and BML. Signal-only mode does not need Python.'
}
