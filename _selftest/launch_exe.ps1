# Launch the packaged program in a clean environment (nothing Python- or
# Anaconda-related anywhere) and check that its window comes up and closes.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File _selftest\launch_exe.ps1 `
#       -Exe "<...>\TrailViewer.exe" -AppDir "<temp program folder>" [-DataScan "<scan_results.csv>"]
#
# The program is given a temporary program folder through AUTOFILTER_APP_DIR,
# so its settings and logs never touch the project folder. With -DataScan a
# copy of a results table is placed there, so that no first-time scan starts.
param(
    [Parameter(Mandatory = $true)][string]$Exe,
    [Parameter(Mandatory = $true)][string]$AppDir,
    [string]$DataScan = "",
    [int]$WaitSeconds = 10
)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
if ($DataScan) {
    Copy-Item -LiteralPath $DataScan -Destination (Join-Path $AppDir 'scan_results.csv') -Force
}

# clean environment: Windows system variables only
$keep = 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'HOMEDRIVE', 'HOMEPATH',
        'USERNAME', 'PATHEXT', 'COMSPEC', 'NUMBER_OF_PROCESSORS', 'PROCESSOR_ARCHITECTURE', 'OS', 'SystemDrive'
$clean = @{}
foreach ($k in $keep) {
    $v = [Environment]::GetEnvironmentVariable($k)
    if ($null -ne $v) { $clean[$k] = $v }
}
$clean['PATH'] = "$env:WINDIR\system32;$env:WINDIR;$env:WINDIR\System32\Wbem"
$clean['AUTOFILTER_APP_DIR'] = $AppDir

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $Exe
$psi.UseShellExecute = $false
$psi.WorkingDirectory = Split-Path -Parent $Exe
$psi.EnvironmentVariables.Clear()
foreach ($k in $clean.Keys) { $psi.EnvironmentVariables.Add($k, $clean[$k]) }
$py = @($clean['PATH'] -split ';' | Where-Object { $_ -match 'ython|naconda|conda' }).Count
"python/conda entries on PATH : $py"
"python-related variables     : " + @($clean.Keys | Where-Object { $_ -match 'PYTHON|CONDA|VIRTUAL' }).Count

$p = [System.Diagnostics.Process]::Start($psi)
Start-Sleep -Seconds $WaitSeconds
$p.Refresh()
"window title                 : '" + $p.MainWindowTitle + "'"
"responding                   : " + $p.Responding
"memory MB                    : " + [int]($p.WorkingSet64 / 1MB)
$closed = $p.CloseMainWindow()
if (-not $p.WaitForExit(15000)) { "did not exit on the close request -> stopping it"; $p.Kill(); $p.WaitForExit() }
"close request honoured       : " + $closed + "   exited: " + $p.HasExited + "   exit code: " + $p.ExitCode
"files in the program folder  : " + ((Get-ChildItem -LiteralPath $AppDir -File | ForEach-Object { $_.Name + ' (' + $_.Length + ' B)' }) -join ', ')
