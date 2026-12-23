# Installs the PC app into its own folder and puts an icon on the desktop.
# Run it again after an update:
#   powershell -ExecutionPolicy Bypass -File pc\setup.ps1

$ErrorActionPreference = 'Stop'
$target = Join-Path $env:USERPROFILE 'iPhoneWebcam'
$python = Join-Path $target 'python\Scripts\python.exe'

function Test-Step([string]$what) {
    if ($LASTEXITCODE -ne 0) { throw "$what failed." }
}

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw 'Python is missing. Install it from https://www.python.org/downloads/ and run this again.'
}

Write-Host "Installing into $target"
New-Item -ItemType Directory -Force (Join-Path $target 'assets') | Out-Null
Copy-Item (Join-Path $PSScriptRoot '*.py') $target -Force
Copy-Item (Join-Path $PSScriptRoot 'assets\*') (Join-Path $target 'assets') -Force

if (-not (Test-Path $python)) {
    py -3 -m venv (Join-Path $target 'python')
    Test-Step 'Preparing Python'
}
Write-Host 'Downloading the video libraries. The first time takes a few minutes.'
& $python -m pip install --quiet --disable-pip-version-check -r (Join-Path $PSScriptRoot 'requirements.txt')
Test-Step 'Downloading the video libraries'

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path $shell.SpecialFolders('Desktop') 'iPhone Webcam.lnk'))
$link.TargetPath = Join-Path $target 'python\Scripts\pythonw.exe'
$link.Arguments = '"' + (Join-Path $target 'webcam.py') + '"'
$link.WorkingDirectory = $target
$link.IconLocation = Join-Path $target 'assets\icon.ico'
$link.Description = 'Live picture from the iPhone'
$link.Save()

Write-Host 'Done. Start it with the iPhone Webcam icon on your desktop.'
