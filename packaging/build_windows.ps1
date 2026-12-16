# Compila JCM Remove Watermark para Windows y deja el resultado en la carpeta de exportación.
# Uso:  powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 [-Out "C:\ruta\destino"]
param([string]$Out = "$env:USERPROFILE\JCM-Remove-Watermark-export")

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
$work = Join-Path $env:TEMP "mivisiomint-build"

Write-Host "== Dependencias"
python -m pip install --quiet --upgrade pyinstaller pillow requests numpy opencv-python-headless

Write-Host "== Real-ESRGAN (release oficial, si falta)"
$esr = Join-Path $root "realesrgan"
if (-not (Test-Path "$esr\realesrgan-ncnn-vulkan.exe")) {
    $zipTmp = Join-Path $env:TEMP "realesrgan-win.zip"
    Invoke-WebRequest -UseBasicParsing -OutFile $zipTmp `
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-windows.zip"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [System.IO.Compression.ZipFile]::OpenRead($zipTmp)
    New-Item -ItemType Directory -Force "$esr\models" | Out-Null
    foreach ($n in "realesrgan-ncnn-vulkan.exe", "vcomp140.dll", "models/realesrgan-x4plus.bin", "models/realesrgan-x4plus.param") {
        $e = $z.Entries | Where-Object { $_.FullName -eq $n }
        [System.IO.Compression.ZipFileExtensions]::ExtractToFile($e, (Join-Path $esr $n), $true)
    }
    $z.Dispose(); Remove-Item $zipTmp
}

Write-Host "== Icono"
python "$here\make_icon.py" "$here"

Write-Host "== Compilando (puede tardar unos minutos)"
python -m PyInstaller --noconfirm --clean `
    --distpath "$work\dist" --workpath "$work\build" "$here\mivisiomint.spec"

Write-Host "== Copiando a $Out"
New-Item -ItemType Directory -Force $Out | Out-Null
$appDir = Join-Path $Out "JCM-Remove-Watermark-Windows"
if (Test-Path $appDir) { Remove-Item -Recurse -Force $appDir }
Copy-Item -Recurse "$work\dist\JCM Remove Watermark" $appDir
$zip = Join-Path $Out "JCM-Remove-Watermark-Windows.zip"
if (Test-Path $zip) { Remove-Item -Force $zip }
Compress-Archive -Path $appDir -DestinationPath $zip
Write-Host "Listo:"
Write-Host "  App:  $appDir\JCM Remove Watermark.exe"
Write-Host "  Zip:  $zip"
