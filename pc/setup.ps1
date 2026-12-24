# Installs the PC app into its own folder and puts an icon on the desktop.
# Run it again after an update:
#   powershell -ExecutionPolicy Bypass -File pc\setup.ps1
#
# With pc\camera\iphone_webcam.dll in place it also adds the iPhone to Windows as a camera.
#   -IdleImage C:\path\picture.png   your own picture for when the iPhone isn't connected
#   -RemoveCamera                    takes the cameras out of Windows again

param([string]$IdleImage, [switch]$RemoveCamera)

$ErrorActionPreference = 'Stop'
$target = Join-Path $env:USERPROFILE 'iPhoneWebcam'
$python = Join-Path $target 'python\Scripts\python.exe'

function Test-Step([string]$what) {
    if ($LASTEXITCODE -ne 0) { throw "$what failed." }
}

function Invoke-CameraInstall([string[]]$options) {
    # Windows asks for permission here, because every program may use the camera.
    $script = Join-Path $PSScriptRoot 'camera\install.ps1'
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$script`"") + $options
    $process = Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList $arguments
    if ($process.ExitCode -ne 0) { throw 'Installing the camera failed.' }
}

if ($RemoveCamera) {
    & $python (Join-Path $target 'virtual_camera.py') remove
    Invoke-CameraInstall '-Remove'
    Write-Host 'The iPhone cameras are gone from Windows.'
    return
}

if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw 'Python is missing. Install it from https://www.python.org/downloads/ and run this again.'
}

Write-Host "Installing into $target"
New-Item -ItemType Directory -Force (Join-Path $target 'assets') | Out-Null
Copy-Item (Join-Path $PSScriptRoot '*.py') $target -Force
Copy-Item (Join-Path $PSScriptRoot 'assets\*') (Join-Path $target 'assets') -Recurse -Force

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

$camera = Join-Path $PSScriptRoot 'camera\iphone_webcam.dll'
if (Test-Path $camera) {
    Write-Host 'Adding the iPhone cameras to Windows. Click Yes if Windows asks.'
    $files = Join-Path $target 'camera'
    New-Item -ItemType Directory -Force $files | Out-Null
    Copy-Item $camera $files -Force
    $picture = @((Join-Path $target 'idle_picture.py'), (Join-Path $files 'not-connected.nv12'))
    if ($IdleImage) { $picture += '--image', (Resolve-Path $IdleImage).Path }
    & $python @picture
    Test-Step 'Making the "not connected" picture'
    # Windows only has to ask again when something changed.
    $installed = Join-Path $env:ProgramFiles 'iPhone Webcam'
    $changed = 'iphone_webcam.dll', 'not-connected.nv12' | Where-Object {
        $there = Join-Path $installed $_
        -not (Test-Path $there) -or (Get-FileHash $there).Hash -ne (Get-FileHash (Join-Path $files $_)).Hash
    }
    if ($changed) { Invoke-CameraInstall '-From', "`"$files`"" }
    & $python (Join-Path $target 'virtual_camera.py') add
    Test-Step 'Adding the cameras'
}

Write-Host 'Done. Start it with the iPhone Webcam icon on your desktop.'
