# Puts the camera where Windows' camera service can load it. Needs administrator rights.
# pc\setup.ps1 starts this. To take everything away again:
#   powershell -ExecutionPolicy Bypass -File pc\setup.ps1 -RemoveCamera

param([string]$From, [switch]$Remove)

$ErrorActionPreference = 'Stop'
$target = Join-Path $env:ProgramFiles 'iPhone Webcam'
$classes = 'HKLM:\SOFTWARE\Classes\CLSID'
$cameras = @{
    '{7D6F7F0E-3F0B-4D0E-9B5A-512E0C6A4001}' = 'iPhone Main'
    '{7D6F7F0E-3F0B-4D0E-9B5A-512E0C6A4002}' = 'iPhone Ultra Wide'
}

try {
    # The camera service keeps the old file open. Windows starts it again when a program needs it.
    Stop-Service FrameServerMonitor, FrameServer -Force -ErrorAction SilentlyContinue

    foreach ($id in $cameras.Keys) {
        $key = "$classes\$id"
        if ($Remove) {
            if (Test-Path $key) { Remove-Item $key -Recurse }
            continue
        }
        New-Item "$key\InprocServer32" -Force | Out-Null
        Set-Item $key $cameras[$id]
        Set-Item "$key\InprocServer32" (Join-Path $target 'iphone_webcam.dll')
        Set-ItemProperty "$key\InprocServer32" ThreadingModel Both
    }

    $files = 'iphone_webcam.dll', 'not-connected.nv12'
    if ($Remove) {
        foreach ($file in $files) { Remove-Item (Join-Path $target $file) -ErrorAction SilentlyContinue }
        if ((Test-Path $target) -and -not (Get-ChildItem $target)) { Remove-Item $target }
    } else {
        New-Item -ItemType Directory -Force $target | Out-Null
        foreach ($file in $files) { Copy-Item (Join-Path $From $file) $target -Force }
    }
    exit 0
} catch {
    Write-Host $_ -ForegroundColor Red
    Start-Sleep 8
    exit 1
}
