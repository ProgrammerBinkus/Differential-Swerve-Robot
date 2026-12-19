# Installs the built driver station for the current user, without Inno Setup or admin rights.
# Build it first with packaging\build.ps1, then:
#
#   powershell -ExecutionPolicy Bypass -File packaging\install.ps1
#
# Copies the app to %LOCALAPPDATA%\Programs and adds Start menu and desktop shortcuts. Run it again
# after a rebuild to update. Settings live in %APPDATA%, so they are kept.
$ErrorActionPreference = "Stop"
$appName = "Differential Swerve Driver Station"
$source = Join-Path (Split-Path $PSScriptRoot -Parent) "dist\$appName"
$target = Join-Path $env:LOCALAPPDATA "Programs\$appName"
$exe = Join-Path $target "DriverStation.exe"

if (-not (Test-Path "$source\DriverStation.exe")) { throw "No build found. Run packaging\build.ps1 first." }
if (Get-Process DriverStation -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe }) {
    throw "The driver station is open. Close it, then run this again."
}

robocopy $source $target /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Copy failed (robocopy code $LASTEXITCODE)." }

$shell = New-Object -ComObject WScript.Shell
foreach ($folder in "Programs", "Desktop") {
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath($folder)) "$appName.lnk"))
    $link.TargetPath = $exe
    $link.WorkingDirectory = $target
    $link.Save()
    Write-Host "Shortcut: $($link.FullName)"
}
Write-Host "Installed $exe"
exit 0
