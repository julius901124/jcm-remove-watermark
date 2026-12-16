#!/bin/bash
# Compila JCM Remove Watermark.app para macOS. EJECUTAR EN UN MAC (Intel o Apple Silicon).
# Uso (en Terminal, dentro de la carpeta descomprimida):
#     bash packaging/build_mac.sh
# Resultado: dist-mac/JCM Remove Watermark.app  y  dist-mac/JCM-Remove-Watermark-Mac.zip
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
OUT="$ROOT/dist-mac"
WORK="${TMPDIR:-/tmp}/jcm-rw-build"

command -v python3 >/dev/null || { echo "Instala Python 3.11+ desde https://www.python.org/downloads/macos/"; exit 1; }
python3 -c "import tkinter" 2>/dev/null || { echo "Tu Python no trae Tkinter. Usa el instalador oficial de python.org."; exit 1; }

echo "== Entorno virtual y dependencias"
python3 -m venv "$WORK/venv"
source "$WORK/venv/bin/activate"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet pyinstaller pillow requests numpy opencv-python-headless

echo "== Modelo de detección de caras"
if [ ! -f "$ROOT/face_detection_yunet_2023mar.onnx" ]; then
  curl -fsSL -o "$ROOT/face_detection_yunet_2023mar.onnx" \
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
fi

echo "== Real-ESRGAN para macOS (release oficial)"
ESR="$HERE/realesrgan-mac"
if [ ! -x "$ESR/realesrgan-ncnn-vulkan" ]; then
  mkdir -p "$ESR/models" "$WORK"
  curl -fsSL -o "$WORK/esr.zip" \
    "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip"
  unzip -o -q "$WORK/esr.zip" realesrgan-ncnn-vulkan models/realesrgan-x4plus.bin \
    models/realesrgan-x4plus.param -d "$ESR"
  chmod +x "$ESR/realesrgan-ncnn-vulkan"
  xattr -cr "$ESR" 2>/dev/null || true
fi

echo "== Icono"
python "$HERE/make_icon.py" "$HERE"

echo "== Compilando (unos minutos)"
python -m PyInstaller --noconfirm --clean --distpath "$WORK/dist" --workpath "$WORK/build" "$HERE/mivisiomint.spec"

echo "== Copiando a $OUT"
rm -rf "$OUT"; mkdir -p "$OUT"
cp -R "$WORK/dist/JCM Remove Watermark.app" "$OUT/"
chmod +x "$OUT/JCM Remove Watermark.app/Contents/Resources/realesrgan/realesrgan-ncnn-vulkan" 2>/dev/null || \
  find "$OUT/JCM Remove Watermark.app" -name realesrgan-ncnn-vulkan -exec chmod +x {} \;
# firma local «ad hoc» para que macOS la deje abrir en este Mac
codesign --force --deep --sign - "$OUT/JCM Remove Watermark.app" 2>/dev/null || true
xattr -cr "$OUT/JCM Remove Watermark.app" 2>/dev/null || true
(cd "$OUT" && ditto -c -k --keepParent "JCM Remove Watermark.app" JCM-Remove-Watermark-Mac.zip)

echo
echo "Listo: $OUT/JCM Remove Watermark.app"
echo "Arrástrala a Aplicaciones. Si macOS avisa de «desarrollador no identificado»:"
echo "  clic derecho sobre la app → Abrir → Abrir."
