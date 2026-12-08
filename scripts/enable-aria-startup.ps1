$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$startupFolder = [Environment]::GetFolderPath("Startup")
if (-not $startupFolder) {
    throw "Windows could not locate your Startup folder."
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $startupFolder "Aria.lnk"))
$shortcut.TargetPath = Join-Path $PSHOME "powershell.exe"
$launcher = Join-Path $PSScriptRoot "start-aria.ps1"
$shortcut.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$launcher`" -NoBrowser"
$shortcut.WorkingDirectory = $projectRoot
$shortcut.Save()

Write-Host "Aria will start at Windows sign-in. Open http://localhost:5173 when you need it."
