# -*- mode: python ; coding: utf-8 -*-
# Receta de PyInstaller para JCM Remove Watermark (Windows y macOS).
#   Windows:  packaging\build_windows.ps1
#   macOS:    packaging/build_mac.sh   (debe ejecutarse en un Mac)
import sys
from pathlib import Path

HERE = Path(SPECPATH)            # carpeta packaging/
ROOT = HERE.parent               # carpeta del proyecto
IS_MAC = sys.platform == "darwin"

# Real-ESRGAN: binario distinto por sistema
if IS_MAC:
    esr_src = HERE / "realesrgan-mac"
    esr_files = ["realesrgan-ncnn-vulkan"]
else:
    esr_src = ROOT / "realesrgan"
    esr_files = ["realesrgan-ncnn-vulkan.exe", "vcomp140.dll"]
esr_files += ["models/realesrgan-x4plus.bin", "models/realesrgan-x4plus.param"]

datas = [(str(ROOT / "face_detection_yunet_2023mar.onnx"), ".")]
for f in esr_files:
    p = esr_src / f
    if not p.exists():
        raise SystemExit(f"Falta {p}. Ejecuta el script de compilación, que lo prepara.")
    datas.append((str(p), str(Path("realesrgan") / Path(f).parent)))

a = Analysis(
    [str(ROOT / "mivisiomint.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=["PIL._tkinter_finder"],
    excludes=["matplotlib", "pandas", "scipy", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="JCM Remove Watermark",
    console=False,                       # sin ventana de consola
    icon=str(HERE / ("icon.icns" if IS_MAC else "icon.ico")),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="JCM Remove Watermark", upx=False)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="JCM Remove Watermark.app",
        icon=str(HERE / "icon.icns"),
        bundle_identifier="local.jcm.removewatermark",
        info_plist={
            "CFBundleName": "JCM Remove Watermark",
            "CFBundleDisplayName": "JCM Remove Watermark",
            "CFBundleShortVersionString": "1.0.0",
            "NSHighResolutionCapable": True,
        },
    )
