# Builds the Windows driver station app.
#
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
#
# Produces, in dist\:
#   Differential Swerve Driver Station\DriverStation.exe   the app (portable folder)
#   DifferentialSwerveDriverStation-<version>-portable.zip
#   DifferentialSwerveDriverStation-<version>-setup.exe     only if Inno Setup 6 is installed
#
# The new app is built off to the side first, so a failed build leaves the old one working. If the
# app is open it is closed just before the swap (Windows won't replace a running .exe) and opened
# again afterwards. -NoLaunch skips reopening it; -SkipTests skips the test run.
param([switch]$SkipTests, [switch]$NoLaunch)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root "venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "No venv found. Run: python -m venv venv; venv\Scripts\pip install -r requirements-build.txt" }

Push-Location $root
try {
    if (-not $SkipTests) {
        & $python -m pytest -q
        if ($LASTEXITCODE) { throw "Tests failed; not building." }
    }

    $staging = "build\dist-new"
    & $python -m PyInstaller --noconfirm --clean --log-level WARN --distpath $staging --workpath build packaging\station.spec
    if ($LASTEXITCODE) { throw "PyInstaller failed; the old app in dist\ is untouched." }

    $version = (& $python -c "import station; print(station.__version__)").Trim()
    $appName = "Differential Swerve Driver Station"
    $app = "dist\$appName"
    $appExe = Join-Path $root "$app\DriverStation.exe"

    # Close the running copy (only the one from this folder), the same as clicking its X.
    $running = Get-Process DriverStation -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $appExe }
    if ($running) {
        Write-Host "Closing the open driver station so it can be replaced (the robot disables when the link drops)."
        $running | ForEach-Object { [void]$_.CloseMainWindow() }
        $running | ForEach-Object { if (-not $_.WaitForExit(10000)) { $_.Kill(); $_.WaitForExit() } }
    }

    New-Item -ItemType Directory -Force dist | Out-Null
    if (Test-Path $app) { Remove-Item -Recurse -Force $app }
    Move-Item "$staging\$appName" $app
    Remove-Item -Recurse -Force $staging

    $zip = "dist\DifferentialSwerveDriverStation-$version-portable.zip"
    Compress-Archive -Path $app -DestinationPath $zip -Force
    Write-Host "Built $app\DriverStation.exe (version $version) and $zip"

    $iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
              "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($iscc) {
        & $iscc /Q "/DAppVersion=$version" packaging\installer.iss
        if ($LASTEXITCODE) { throw "Inno Setup failed." }
        Write-Host "Built dist\DifferentialSwerveDriverStation-$version-setup.exe"
    } else {
        Write-Host "Inno Setup 6 not found, so no installer was built (the portable zip works on its own)."
    }

    if ($running -and -not $NoLaunch) {
        Start-Process $appExe
        Write-Host "Reopened the driver station."
    }
} finally {
    Pop-Location
}
