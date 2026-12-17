"""JCM Remove Watermark - editor de imágenes por lotes con IA (OpenAI o xAI/Grok).

Uso personal. Necesita tu propia clave de API (menú Configuración → Proveedor de IA).
También se puede usar la variable de entorno OPENAI_API_KEY o XAI_API_KEY.
"""
import base64
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps, ImageTk

APP_NAME = "JCM Remove Watermark"
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
FROZEN = getattr(sys, "frozen", False)  # True cuando corre empaquetada (PyInstaller)
APP_DIR = Path(__file__).resolve().parent
# recursos de solo lectura incluidos en el paquete (modelo de caras, Real-ESRGAN)
RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))


def _user_data_dir():
    """Carpeta escribible para la configuración. Sin empaquetar: junto al script (como hasta ahora)."""
    if not FROZEN:
        return APP_DIR
    if IS_WIN:
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / APP_NAME
    old = base / "MiVisioMint"  # nombre anterior: conservar la configuración ya guardada
    if not d.exists() and (old / "config.json").exists():
        d.mkdir(parents=True, exist_ok=True)
        (d / "config.json").write_bytes((old / "config.json").read_bytes())
    d.mkdir(parents=True, exist_ok=True)
    return d


DATA_DIR = _user_data_dir()
CONFIG_FILE = DATA_DIR / "config.json"


def open_path(p):
    """Abre un archivo o carpeta con la aplicación predeterminada del sistema."""
    if IS_WIN:
        os.startfile(p)
    elif IS_MAC:
        subprocess.run(["open", str(p)])
    else:
        subprocess.run(["xdg-open", str(p)])
PROVIDERS = {
    "openai": {"label": "OpenAI", "url": "https://api.openai.com/v1/images/edits",
               "model": "gpt-image-2.6-sunburst", "env": "OPENAI_API_KEY",
               "models": ["gpt-image-2.6-sunburst", "gpt-image-2.6-flare",
                          "gpt-image-2.5-sunburst", "gpt-image-2.5-flare"]},
    "xai": {"label": "xAI (Grok)", "url": "https://api.x.ai/v1/images/edits",
            "model": "grok-imagine-image-2.0", "env": "XAI_API_KEY",
            "models": ["grok-imagine-image-2.0"]},
}
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

PRESETS = {
    "Eliminar fondo": "Remove the background completely, keep only the people/main subject with clean, "
                      "precise edges, on a plain pure white background.",
    "Mejorar": "Improve technical photo quality only: reduce noise and compression artifacts, improve "
               "sharpness and clarity, natural balanced colors and exposure. Photorealistic, no stylization.",
    "Marca de agua": "Remove only the watermark text and logos. Reconstruct just the area under the watermark "
                     "so it matches its surroundings. Every other part of the photo must stay pixel-identical.",
    "Ampliar": "Super-resolution: recover fine detail and texture, crisp edges, no artifacts. "
               "Photorealistic, do not add or invent new content.",
    "Artístico": "Artistic stylization, oil painting effect, rich colors, visible brush strokes.",
    "Personalizado": "",
}
# orden lógico al combinar varias opciones (limpiar → mejorar → ampliar → estilo → fondo)
PRESET_ORDER = ["Marca de agua", "Mejorar", "Ampliar", "Artístico", "Eliminar fondo"]


def compose_prompt(names):
    """Une varias opciones en una sola instrucción numerada."""
    names = [n for n in PRESET_ORDER if n in names]
    if not names:
        return ""
    if len(names) == 1:
        return PRESETS[names[0]]
    items = "\n".join(f"{i}. {PRESETS[n]}" for i, n in enumerate(names, 1))
    return f"Apply ALL of the following edits together in one single final image:\n{items}"


# se añade al prompt cuando está activado «Pedir a la IA que no cambie los rostros»
PROTECT_FACES = (
    "\n\nSTRICT FIDELITY RULES (highest priority):\n"
    "1. Faces and identity: every person must remain the exact same, recognizable individual. Keep identical "
    "facial structure, face shape, eyes, eyebrows, nose, mouth, teeth, smile, expression, wrinkles, skin tone, "
    "skin texture, facial hair, glasses, hairstyle and apparent age. Do not beautify, smooth, slim, "
    "de-age, retouch, redraw or replace any face.\n"
    "2. Content: do not add anything new and do not remove anything (people, objects, decorations, text on "
    "clothing, accessories) unless the instruction explicitly asks for it.\n"
    "3. Scene: keep the same composition, framing, camera angle, poses, body proportions, clothing, "
    "lighting, colors and background.\n"
    "4. Framing: keep the exact same crop and aspect ratio, with every person in the same position and "
    "at the same size. Do not crop, zoom, extend the canvas, add floor or ceiling, re-center or stretch.\n"
    "Change only what the instruction requests; everything else must look exactly like the original photo.")

# se añade al prompt cuando está activado «Salida UHD muy nítida»
UHD_QUALITY = (
    "\n\nOUTPUT QUALITY: deliver a photorealistic, ultra-high-definition (UHD / 4K) image with maximum "
    "sharpness and fine detail: crisp edges, clear eyes and hair strands, realistic skin and fabric texture, "
    "no pixelation, no blur, no JPEG/compression artifacts, no noise, no banding, no oversmoothing or "
    "plastic look. Recover and sharpen the detail that already exists in the photo; do not invent new "
    "elements or change anyone's features to add detail.")

SIZES = {"Máxima de la IA (recomendado)": "max", "Tamaño original": None,
         "1024 px (lado mayor)": 1024, "2048 px (lado mayor)": 2048,
         "4K UHD (3840 px)": 3840, "4096 px (lado mayor)": 4096,
         "6K (5760 px)": 5760, "8K (7680 px)": 7680}
FORMATS = {"JPEG": ("JPEG", ".jpg"), "PNG": ("PNG", ".png"), "WEBP": ("WEBP", ".webp")}
AI_QUALITY = ["high", "medium", "low", "auto"]


# ----------------------------------------------------------------- config
def load_config():
    cfg = {"provider": "openai",
           "providers": {k: {"api_key": "", "model": v["model"]} for k, v in PROVIDERS.items()},
           "out_dir": str(Path.home() / "Documents" / APP_NAME)}
    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if "api_key" in saved:  # migración del formato antiguo (solo xAI)
                cfg["providers"]["xai"]["api_key"] = saved.pop("api_key")
                cfg["providers"]["xai"]["model"] = saved.pop("model", PROVIDERS["xai"]["model"])
            for k, v in saved.pop("providers", {}).items():
                cfg["providers"].setdefault(k, {}).update(v)
            oa = cfg["providers"].get("openai", {})  # modelos retirados -> recomendado actual
            if oa.get("model", "").startswith(("gpt-image-1", "dall-e", "chatgpt-image")):
                oa["model"] = PROVIDERS["openai"]["model"]
            cfg.update(saved)
        except Exception:
            pass
    return cfg


def save_config(cfg):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def save_image(img, path, quality):
    """Guarda según la extensión; si es JPEG y hay transparencia, la aplana sobre blanco."""
    path = Path(path)
    fmt = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}.get(path.suffix.lower(), "PNG")
    if fmt == "JPEG" and img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img, mask=img.split()[3])
        img = bg
    kw = {"quality": quality} if fmt in ("JPEG", "WEBP") else {}
    img.save(path, fmt, **kw)


# ----------------------------------------------------------------- API
def image_to_bytes(src, max_side, force_png=False):
    """Devuelve (bytes, mime, tamaño) de la imagen (ruta o PIL.Image), reducida solo si supera max_side."""
    if isinstance(src, Image.Image):
        img = src.copy()
    else:
        img = Image.open(src)
        img.load()
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    if force_png or img.mode in ("RGBA", "LA", "P"):
        img.convert("RGBA").save(buf, "PNG")
        return buf.getvalue(), "image/png", img.size
    img.convert("RGB").save(buf, "JPEG", quality=95)
    return buf.getvalue(), "image/jpeg", img.size


def openai_size(w, h):
    """Tamaño de salida con la misma proporción que la entrada (múltiplos de 16, máx. 3840 px)."""
    if not 1 / 3 <= w / h <= 3:
        return "auto"
    s = min(1.0, 3840 / max(w, h))
    W, H = int(w * s) // 16 * 16, int(h * s) // 16 * 16
    px = W * H
    if px > 8_294_400:
        f = math.sqrt(8_294_400 / px)
        W, H = int(W * f) // 16 * 16, int(H * f) // 16 * 16
    elif px < 655_360:
        f = math.sqrt(655_360 / px)
        W, H = math.ceil(W * f / 16) * 16, math.ceil(H * f / 16) * 16
    return f"{W}x{H}"


def test_connection(provider, api_key, model, timeout=20):
    """Comprueba gratis (sin generar imágenes) que la clave es válida y el modelo existe."""
    base = "https://api.openai.com/v1" if provider == "openai" else "https://api.x.ai/v1"
    try:
        r = requests.get(f"{base}/models/{model}", headers={"Authorization": f"Bearer {api_key}"},
                         timeout=timeout)
    except requests.RequestException as e:
        return False, f"Sin conexión con el servidor:\n{e}"
    try:
        err = r.json().get("error", {})
        detail = err.get("message", "") if isinstance(err, dict) else str(err)
    except ValueError:
        detail = r.text[:300]
    if r.status_code == 200:
        return True, f"Conexión correcta.\nLa clave es válida y el modelo «{model}» está disponible."
    if r.status_code == 401:
        return False, f"Clave de API no válida o revocada (401).\n\n{detail}"
    if r.status_code == 403:
        return False, ("Acceso denegado (403). En OpenAI suele significar que falta verificar la "
                       f"organización en platform.openai.com → Settings → Organization.\n\n{detail}")
    if r.status_code == 404:
        return False, f"La clave funciona, pero el modelo «{model}» no existe o tu cuenta no tiene acceso (404).\n\n{detail}"
    if r.status_code == 429:
        return False, f"Límite de uso o saldo agotado (429). Revisa la facturación de tu cuenta.\n\n{detail}"
    return False, f"Respuesta inesperada [{r.status_code}]:\n{detail}"


def edit_image(provider, api_key, model, prompt, path, transparent=False, ai_quality="high", timeout=600,
               mask=None):
    """`path` puede ser una ruta o una PIL.Image. `mask` (modo L, blanco = zona a editar) solo para OpenAI."""
    url = PROVIDERS[provider]["url"]
    headers = {"Authorization": f"Bearer {api_key}"}
    if provider == "openai":
        # máxima resolución de entrada: con caras pequeñas, menos píxeles = el modelo las «reinventa»
        raw, mime, (w, h) = image_to_bytes(path, 3840, force_png=mask is not None)
        ext = ".png" if mime == "image/png" else ".jpg"
        data = {"model": model, "prompt": prompt, "size": openai_size(w, h)}
        if ai_quality != "auto":
            data["quality"] = ai_quality
        if transparent:
            data["background"] = "transparent"
            data["output_format"] = "png"
        files = {"image": (f"input{ext}", raw, mime)}
        if mask is not None:  # OpenAI: zonas transparentes de la máscara = zonas a editar
            mk = Image.new("RGBA", (w, h), (0, 0, 0, 255))
            mk.putalpha(ImageOps.invert(mask.convert("L").resize((w, h), Image.NEAREST)))
            mb = io.BytesIO()
            mk.save(mb, "PNG")
            files["mask"] = ("mask.png", mb.getvalue(), "image/png")

        def post():
            return requests.post(url, headers=headers, data=data, timeout=timeout, files=files)
        r = post()
        if r.status_code == 400 and "mask" in r.text and "mask" in files:
            files.pop("mask")  # sin máscara también sirve: el recorte se compone después
            r = post()
        if r.status_code == 400 and any(k in r.text for k in ("size", "quality")):
            data.pop("size", None)  # si el modelo no acepta esos valores, reintenta sin ellos
            data.pop("quality", None)
            r = post()
    else:
        raw, mime, _ = image_to_bytes(path, 2048)
        body = {"model": model, "prompt": prompt, "response_format": "b64_json",
                "image": {"url": f"data:{mime};base64,{base64.b64encode(raw).decode()}", "type": "image_url"}}
        r = requests.post(url, json=body, timeout=timeout, headers=headers)
    if r.status_code != 200:
        raise RuntimeError(f"Error de API [{r.status_code}]: {r.text[:500]}")
    items = r.json().get("data") or []
    if not items:
        raise RuntimeError(f"Respuesta sin imagen: {r.text[:300]}")
    item = items[0]
    if item.get("b64_json"):
        out = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        out = requests.get(item["url"], timeout=timeout).content
    else:
        raise RuntimeError(f"Formato de respuesta inesperado: {str(item)[:300]}")
    img = Image.open(io.BytesIO(out))
    img.load()
    return img


# ----------------------------------------------------------------- Real-ESRGAN (local, GPU)
ESRGAN_DIR = RES_DIR / "realesrgan"
ESRGAN_EXE = ESRGAN_DIR / ("realesrgan-ncnn-vulkan.exe" if IS_WIN else "realesrgan-ncnn-vulkan")
ESRGAN_MODEL = "realesrgan-x4plus"  # modelo fotográfico (x4)
_GPU = {}


def esrgan_available():
    return ESRGAN_EXE.exists()


def _esrgan_cmd(src, dst, gpu=None):
    if not IS_WIN and not os.access(ESRGAN_EXE, os.X_OK):
        try:  # en Mac/Linux el binario necesita permiso de ejecución
            os.chmod(ESRGAN_EXE, 0o755)
        except OSError:
            pass
    cmd = [str(ESRGAN_EXE), "-i", str(src), "-o", str(dst), "-n", ESRGAN_MODEL, "-s", "4", "-f", "png"]
    if gpu is not None:
        cmd += ["-g", str(gpu)]
    return subprocess.run(cmd, cwd=ESRGAN_DIR, capture_output=True, text=True, errors="replace",
                          timeout=3600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def esrgan_gpu():
    """Elige la GPU más potente: NVIDIA > AMD Radeon dedicada > la primera. Devuelve (índice, nombre)."""
    if "gpu" not in _GPU:
        with tempfile.TemporaryDirectory() as td:
            Image.new("RGB", (16, 16)).save(Path(td) / "a.png")
            out = _esrgan_cmd(Path(td) / "a.png", Path(td) / "b.png")
        gpus = dict(re.findall(r"^\[(\d+) ([^\]]+)\]", out.stdout + out.stderr, re.M))
        pick = next((i for i, n in gpus.items() if "nvidia" in n.lower()), None) \
            or next((i for i, n in gpus.items() if "radeon" in n.lower() and "graphics" not in n.lower()), None) \
            or next(iter(gpus), "0")
        _GPU["gpu"] = (int(pick), gpus.get(pick, "GPU"))
    return _GPU["gpu"]


def esrgan_batch(images):
    """Amplía x4 una lista de imágenes RGB en una sola llamada (más rápido que una a una)."""
    gpu, _ = esrgan_gpu()
    with tempfile.TemporaryDirectory() as td:
        src, dst = Path(td) / "in", Path(td) / "out"
        src.mkdir()
        dst.mkdir()
        for i, im in enumerate(images):
            im.convert("RGB").save(src / f"{i:04d}.png")
        res = _esrgan_cmd(src, dst, gpu)
        outs = []
        for i in range(len(images)):
            f = dst / f"{i:04d}.png"
            if not f.exists():
                raise RuntimeError(f"Real-ESRGAN falló: {(res.stderr or res.stdout)[-400:]}")
            im = Image.open(f)
            im.load()
            outs.append(im.convert("RGB"))
    return outs


def esrgan_upscale(img, size):
    """Amplía con Real-ESRGAN (x4) y ajusta al tamaño exacto `size` (ancho, alto)."""
    alpha = img.convert("RGBA").split()[3].resize(size, Image.LANCZOS) if img.mode in ("RGBA", "LA", "P") else None
    up = esrgan_batch([img])[0]
    if up.size != size:
        up = up.resize(size, Image.LANCZOS)
    if alpha is not None:
        up = up.convert("RGBA")
        up.putalpha(alpha)
    return up


# ----------------------------------------------------------------- rostros
YUNET_NAME = "face_detection_yunet_2023mar.onnx"
# incluido en el paquete; si falta, se descarga una vez a la carpeta de datos del usuario
YUNET_FILE = RES_DIR / YUNET_NAME if (RES_DIR / YUNET_NAME).exists() else DATA_DIR / YUNET_NAME
YUNET_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
             "face_detection_yunet_2023mar.onnx")


def _detect_faces(rgb):
    """Detecta caras con YuNet (red neuronal de OpenCV): frontales, de perfil e inclinadas.
    `rgb` es un array HxWx3. Devuelve [(x, y, w, h)] en píxeles de la imagen."""
    import cv2
    if not YUNET_FILE.exists():  # se descarga una vez (~230 KB)
        YUNET_FILE.write_bytes(requests.get(YUNET_URL, timeout=60).content)
    h, w = rgb.shape[:2]
    s = min(1.0, 2048 / max(h, w))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if s < 1:
        bgr = cv2.resize(bgr, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    det = cv2.FaceDetectorYN.create(str(YUNET_FILE), "", (bgr.shape[1], bgr.shape[0]), 0.6, 0.3, 5000)
    _, faces = det.detect(bgr)
    if faces is None:
        return []
    # descartar dudosas (confianza baja) y diminutas frente al resto (adornos, peluches…)
    faces = [f for f in faces if f[14] >= 0.75]
    if not faces:
        return []
    med = sorted(f[2] * f[3] for f in faces)[len(faces) // 2]
    # (x, y, w, h, [ojo dcho, ojo izq, nariz, comisura dcha, comisura izq]) en píxeles de la imagen
    return [(f[0] / s, f[1] / s, f[2] / s, f[3] / s,
             [(f[4 + 2 * i] / s, f[5 + 2 * i] / s) for i in range(5)])
            for f in faces if f[2] * f[3] >= 0.3 * med]


def _align_to_result(orig_rgb, res_rgb):
    """Transformación afín (2x3) de coordenadas de la original a las del resultado.
    La IA a veces reencuadra: recorta, hace zoom, amplía el lienzo o cambia la proporción.
    Se estima con puntos SIFT del decorado; si no es fiable, se asume el mismo encuadre."""
    import cv2
    import numpy as np
    (oh, ow), (rh, rw) = orig_rgb.shape[:2], res_rgb.shape[:2]
    plain = np.array([[rw / ow, 0, 0], [0, rh / oh, 0]], np.float64)
    try:
        def prep(a):
            s = min(1.0, 1600 / max(a.shape[:2]))
            g = cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
            return (cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else g), s
        (go, so), (gr, sr) = prep(orig_rgb), prep(res_rgb)
        sift = cv2.SIFT_create(4000)
        ko, do = sift.detectAndCompute(go, None)
        kr, dr = sift.detectAndCompute(gr, None)
        if do is None or dr is None or len(ko) < 30 or len(kr) < 30:
            return plain, False
        pairs = cv2.BFMatcher().knnMatch(do, dr, k=2)
        good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
        if len(good) < 30:
            return plain, False
        po = np.float32([ko[g.queryIdx].pt for g in good]) / so
        pr = np.float32([kr[g.trainIdx].pt for g in good]) / sr
        A, inl = cv2.estimateAffine2D(po, pr, method=cv2.RANSAC, ransacReprojThreshold=4.0 / sr,
                                      maxIters=5000, confidence=0.995)
        if A is None or inl.sum() < max(25, 0.25 * len(good)):
            return plain, False
        sx, sy = np.hypot(*A[:, 0]), np.hypot(*A[:, 1])
        shear = abs(A[:, 0] @ A[:, 1]) / (sx * sy)
        if not (0.2 < sx < 8 and 0.2 < sy < 8 and 0.75 < sx / sy < 1.33 and shear < 0.1):
            return plain, False  # transformación absurda: mejor no usarla
        return A, True
    except Exception:
        return plain, False


def _refine_face(o_gray, r_gray, T, box, face_ellipse):
    """Ajusta con precisión (ECC) la transformación T (original -> resultado, 2x3) de UNA cara,
    porque la IA suele mover o reescalar un poco a cada persona por separado.
    Devuelve (T ajustada, parecido 0..1 entre la cara original alineada y la del resultado)."""
    import cv2
    import numpy as np
    x0, y0, x1, y1 = box
    tmpl = r_gray[y0:y1, x0:x1]
    off = np.array([[1, 0, x0], [0, 1, y0], [0, 0, 1]], np.float64)

    def to_local_inv(T2):  # píxel del recorte del resultado -> píxel de la original
        return (np.linalg.inv(np.vstack([T2, (0, 0, 1)])) @ off)[:2]

    emask = np.zeros(tmpl.shape, np.uint8)  # solo el interior de la cara (no pelo ni fondo)
    (cx, cy), (ax, ay) = face_ellipse
    cv2.ellipse(emask, (int(cx - x0), int(cy - y0)), (int(ax), int(ay)), 0, 0, 360, 255, -1)

    def score(W):
        warped = cv2.warpAffine(o_gray, W.astype(np.float32), tmpl.shape[::-1],
                                flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        a = warped[emask > 0].astype(np.float32)
        b = tmpl[emask > 0].astype(np.float32)
        a, b = a - a.mean(), b - b.mean()
        return float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6))

    W0 = to_local_inv(T)
    best_W, best_s = W0, score(W0)
    try:
        W = W0.astype(np.float32)
        crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-5)
        _, W = cv2.findTransformECC(tmpl.astype(np.float32), o_gray.astype(np.float32), W,
                                    cv2.MOTION_AFFINE, crit, None, 5)
        W = W.astype(np.float64)
        # no aceptar saltos absurdos (la ECC puede «engancharse» a otra cosa)
        s0 = math.sqrt(abs(np.linalg.det(W0[:, :2])))
        s1 = math.sqrt(abs(np.linalg.det(W[:, :2])))
        moved = np.hypot(*(W[:, 2] - W0[:, 2])) / s0
        if 0.85 < s1 / s0 < 1.18 and moved < 0.25 * (x1 - x0):
            s = score(W)
            if s > best_s:
                best_W, best_s = W, s
    except cv2.error:
        pass
    Ti = np.vstack([best_W, (0, 0, 1)])  # recorte -> original
    T_new = (off @ np.linalg.inv(Ti))[:2]  # original -> resultado
    return T_new, best_s


def restore_faces(orig_path, result, sharpen=False, keep_ai_fixes=True):
    """Pega las caras de la foto original sobre el resultado (bordes difuminados, color igualado).
    Si la IA reencuadró la foto (recorte, zoom, lienzo ampliado, otra proporción), la original se
    alinea primero con el resultado. Con sharpen=True, si el resultado es más grande que la
    original, cada cara se amplía con Real-ESRGAN (nítida, sin cambiar rasgos).
    Devuelve (imagen, nº de caras restauradas, nº de caras detectadas en la original)."""
    import cv2
    import numpy as np
    o0 = Image.open(orig_path)
    o0.load()
    o0 = o0.convert("RGB")
    has_alpha = result.mode in ("RGBA", "LA", "P")
    r = result.convert("RGBA")
    if r.width < o0.width:  # resultado más pequeño: trabajar a la resolución de la original
        f = o0.width / r.width  # (escala uniforme: nunca deformar el resultado)
        r = r.resize((o0.width, round(r.height * f)), Image.LANCZOS)
    o0n = np.asarray(o0)
    rgb_r = np.asarray(r.convert("RGB"))
    A, _ = _align_to_result(o0n, rgb_r)  # encuadre general (solo como punto de partida)
    rn = np.asarray(r).astype(np.float32).copy()
    og = cv2.cvtColor(o0n, cv2.COLOR_RGB2GRAY)
    rg = cv2.cvtColor(rgb_r, cv2.COLOR_RGB2GRAY)
    H, W = rg.shape
    found = _detect_faces(o0n)
    found_r = _detect_faces(rgb_r) if found else []
    jobs = []
    for (fx, fy, fw, fh, marks) in found:
        src_pts = np.array(marks, np.float64)  # 5 puntos: ojos, nariz, comisuras
        T = A
        guess = (A[:, :2] @ src_pts.T).T + A[:, 2]
        # la misma cara en el resultado: alinear por sus 5 puntos (la IA mueve a cada persona aparte)
        if found_r:
            g = min(found_r, key=lambda q: np.linalg.norm(np.mean(q[4], 0) - guess.mean(0)))
            if np.linalg.norm(np.mean(g[4], 0) - guess.mean(0)) < 0.6 * g[2]:
                S, _ = cv2.estimateAffinePartial2D(src_pts, np.array(g[4], np.float64), method=cv2.LMEDS)
                if S is not None and 0.6 < math.sqrt(abs(np.linalg.det(S[:, :2])) /
                                                     abs(np.linalg.det(A[:, :2]))) < 1.6:
                    T = S

        def tr(pts, T=T):
            return (T[:, :2] @ np.asarray(pts, np.float64).T).T + T[:, 2]
        corners = tr([(fx, fy), (fx + fw, fy), (fx, fy + fh), (fx + fw, fy + fh)])
        x, y = corners.min(0)
        bw, bh = corners.max(0) - corners.min(0)
        m = 0.35
        x0, y0 = int(max(0, x - bw * m)), int(max(0, y - bh * m))
        x1, y1 = int(min(W, x + bw * (1 + m))), int(min(H, y + bh * (1 + m)))
        if x1 - x0 < 16 or y1 - y0 < 16:
            continue
        ell = ((x + bw / 2, y + bh * 0.55), (bw * 0.42, bh * 0.45))
        T, score = _refine_face(og, rg, T, (x0, y0, x1, y1), ell)
        if score < 0.5:
            # la IA redibujó/movió demasiado esta cara: pegarla crearía una cara doble
            continue
        eyes_local = [(ex - x0, ey - y0) for ex, ey in tr(marks, T)]
        jobs.append((x0, y0, x1, y1, T, eyes_local, bw, score))

    def local(T, x0, y0):  # original -> píxel del recorte en el resultado
        return np.hstack([T[:, :2], (T[:, 2] - (x0, y0))[:, None]])
    patches = [cv2.warpAffine(o0n, local(j[4], j[0], j[1]), (j[2] - j[0], j[3] - j[1]),
                              flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
               for j in jobs]
    big = [i for i, j in enumerate(jobs) if math.sqrt(abs(np.linalg.det(j[4][:, :2]))) > 1.05]
    if sharpen and big and esrgan_available():
        boxes = []
        for i in big:  # zona de la original que cubre cada recorte (con 2 px de margen)
            x0, y0, x1, y1, T = jobs[i][:5]
            Ti = np.linalg.inv(np.vstack([T, (0, 0, 1)]))[:2]
            pts = (Ti[:, :2] @ np.array([(x0, y0), (x1, y0), (x0, y1), (x1, y1)], float).T).T + Ti[:, 2]
            cx0, cy0 = np.maximum(np.floor(pts.min(0)) - 2, 0).astype(int)
            cx1, cy1 = np.minimum(np.ceil(pts.max(0)) + 2, (o0.width, o0.height)).astype(int)
            boxes.append((cx0, cy0, cx1, cy1))
        ups = esrgan_batch([o0.crop(b) for b in boxes])
        for i, u, b in zip(big, ups, boxes):
            x0, y0, x1, y1, T = jobs[i][:5]
            # píxel del recorte x4 -> píxel del parche en el resultado
            fx, fy = u.width / (b[2] - b[0]), u.height / (b[3] - b[1])
            M = np.hstack([T[:, :2] / (fx, fy), (T[:, :2] @ (b[0], b[1]) + T[:, 2] - (x0, y0))[:, None]])
            patches[i] = cv2.warpAffine(np.asarray(u), M, (x1 - x0, y1 - y0), flags=cv2.INTER_LANCZOS4,
                                        borderMode=cv2.BORDER_REPLICATE).astype(np.float32)

    for (x0, y0, x1, y1, _, eyes_local, face_w, score), patch in zip(jobs, patches):
        pw, ph = x1 - x0, y1 - y0
        tx0, ty0 = x0, y0
        target = rn[ty0:ty0 + ph, tx0:tx0 + pw, :3]
        raw_patch = patch.copy()  # sin igualar color: para detectar marcas superpuestas
        for ch in range(3):  # igualar brillo/color al resultado sin tocar la geometría
            ps, ts = patch[..., ch].std() + 1e-6, target[..., ch].std() + 1e-6
            ratio = min(max(ts / ps, 0.8), 1.25)
            patch[..., ch] = (patch[..., ch] - patch[..., ch].mean()) * ratio + target[..., ch].mean()
        mask = np.zeros((ph, pw), np.float32)
        cv2.ellipse(mask, (pw // 2, ph // 2), (int(pw * 0.38), int(ph * 0.45)), 0, 0, 360, 1.0, -1)
        kb = int(max(pw, ph) * 0.12) | 1
        mask = cv2.GaussianBlur(mask, (kb, kb), 0)
        # si la cara de la IA no coincide bien con la original, mezclar ambas dejaría rasgos dobles:
        # entonces la cara queda 100 % original
        if keep_ai_fixes and score >= 0.8:
            # Trazos finos y claros que hay en la original pero no en el resultado (marcas
            # superpuestas, motas): ahí se conserva la corrección de la IA. Los rasgos (ojos,
            # boca, forma de la cara) son formas grandes y se siguen tomando de la original.
            lum_o = patch.mean(2)
            lum_r = target.mean(2)
            brighter = np.clip(lum_o - lum_r, 0, 255).astype(np.uint8)
            ks = max(7, int(min(pw, ph) * 0.07)) | 1
            ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks))
            thin = cv2.morphologyEx(brighter, cv2.MORPH_TOPHAT, ker)
            # Una marca blanca semitransparente cumple  original ≈ limpio·(1−a) + 255·a  con la MISMA
            # opacidad «a» en los tres canales. Una imagen movida o un rasgo cambiado no lo cumplen.
            diff = raw_patch - target
            a = diff / np.maximum(255.0 - target, 8.0)
            a_mean, a_std = a.mean(2), a.std(2)
            overlay = (a_mean > 0.06) & (a_mean < 0.8) & (a_std < 0.12) & (diff.mean(2) > 8)
            fix0 = ((thin > 11) & overlay).astype(np.uint8)
            fix0 = cv2.morphologyEx(fix0, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))  # quitar ruido suelto
            # solo líneas largas y continuas (marcas superpuestas), medidas en TODA la cara para que
            # un trazo que cruza la frente o la nariz cuente como largo; los brillos de ojos, piel,
            # labios o dientes son puntos cortos y se quedan como en la original
            joined = cv2.morphologyEx(fix0, cv2.MORPH_CLOSE,
                                      cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
            n, lab, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
            min_len = face_w * 0.2
            long_ids = [i for i in range(1, n) if max(stats[i, 2], stats[i, 3]) >= min_len]
            strokes = (np.isin(lab, long_ids) & (fix0 > 0)).astype(np.uint8) if long_ids else fix0 * 0
            if strokes.mean() > 0.3:
                # demasiados «trazos»: no es una marca fina sino que la imagen cambió mucho;
                # mejor no tocar nada que estropear la cara
                strokes = strokes * 0
            # Rasgos (ojos/gafas, nariz, boca): SIEMPRE de la original, sin retoques. Antes aquí se
            # «rellenaba» con cv2.inpaint y, si confundía el marco de unas gafas o los dientes con un
            # trazo de la marca, los borraba y dejaba manchas o bordes dobles.
            protect = np.zeros((ph, pw), np.uint8)
            for ex, ey in eyes_local[:2]:
                cv2.ellipse(protect, (int(ex), int(ey + face_w * 0.05)),
                            (int(face_w * 0.3), int(face_w * 0.26)), 0, 0, 360, 1, -1)
            if len(eyes_local) == 5:
                pts = np.array(eyes_local, np.float32)
                cx, cy = pts.mean(0)
                eye_y, mouth_y = pts[:2, 1].mean(), pts[3:, 1].mean()
                ry = max(face_w * 0.2, (mouth_y - eye_y) * 0.95)
                cv2.ellipse(protect, (int(cx), int(cy)), (int(face_w * 0.42), int(ry)), 0, 0, 360, 1, -1)
            # fuera de los rasgos (frente, mejillas, pelo, orejas): en los píxeles del trazo se usa
            # la versión limpia de la IA (la cara está alineada con precisión, así que encaja)
            fix = strokes & (1 - protect)
            fix = cv2.dilate(fix, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))).astype(np.float32)
            fix = cv2.GaussianBlur(fix, (0, 0), 1.2)
            mask = mask * (1 - np.clip(fix * 1.3, 0, 1))
        mask = mask[..., None]
        rn[ty0:ty0 + ph, tx0:tx0 + pw, :3] = target * (1 - mask) + np.clip(patch, 0, 255) * mask
        if has_alpha:
            a = rn[ty0:ty0 + ph, tx0:tx0 + pw, 3:]
            rn[ty0:ty0 + ph, tx0:tx0 + pw, 3:] = np.maximum(a, mask * 255)
    out = Image.fromarray(np.clip(rn, 0, 255).astype(np.uint8), "RGBA")
    return (out if has_alpha else out.convert("RGB")), len(jobs), len(found)


# ----------------------------------------------------------------- corrección por zonas
ZONE_PROMPT = ("This is a crop of a photo. In the masked area, remove the unwanted marks (watermark text or "
               "logos, stamps, scratches, dust, spots or stray objects) and rebuild what was underneath. "
               "Continue the edges, lines and patterns that pass through the area, and match the surrounding "
               "texture, grain, sharpness, focus, perspective, lighting and colors so the repair is invisible. "
               "If part of a face, hair, skin or clothing is under the marks, keep its original shape and "
               "details. Do not add new objects, text or patterns, and do not blur or smudge the area.")


def _zone_box(bbox, size):
    """Recorte alrededor de la zona pintada: con margen de contexto, mínimo 256 px y proporción ≤ 2,5:1."""
    W, H = size
    x0, y0, x1, y1 = bbox
    m = max(32, int(0.35 * max(x1 - x0, y1 - y0)))
    x0, y0, x1, y1 = x0 - m, y0 - m, x1 + m, y1 + m

    def grow(a0, a1, length, limit):
        if a1 - a0 < length:
            c = (a0 + a1) / 2
            a0, a1 = c - length / 2, c + length / 2
        if a0 < 0:
            a1, a0 = a1 - a0, 0
        if a1 > limit:
            a0, a1 = max(0, a0 - (a1 - limit)), limit
        return int(a0), int(a1)

    x0, x1 = grow(x0, x1, 256, W)
    y0, y1 = grow(y0, y1, 256, H)
    w, h = x1 - x0, y1 - y0
    if w > 2.5 * h:
        y0, y1 = grow(y0, y1, w / 2.5, H)
    elif h > 2.5 * w:
        x0, x1 = grow(x0, x1, h / 2.5, W)
    return x0, y0, x1, y1


def apply_zone(base, mask, method, prompt="", provider=None, api_key=None, model=None, ai_quality="high"):
    """Corrige solo la zona pintada (`mask`, blanco = corregir). El resto de la imagen queda idéntico.
    method: "local" (relleno OpenCV, gratis) o "ia"."""
    import cv2
    import numpy as np
    bbox = mask.getbbox()
    if not bbox:
        raise ValueError("No hay ninguna zona pintada.")
    has_alpha = base.mode in ("RGBA", "LA", "P")
    rgb = base.convert("RGB")
    box = _zone_box(bbox, rgb.size)
    crop, mcrop = rgb.crop(box), mask.crop(box)
    if method == "local":
        c = np.asarray(crop)[:, :, ::-1].copy()
        mk = (np.asarray(mcrop) > 127).astype(np.uint8) * 255
        mk = cv2.dilate(mk, np.ones((5, 5), np.uint8))
        out = Image.fromarray(cv2.inpaint(c, mk, 7, cv2.INPAINT_TELEA)[:, :, ::-1].copy())
        blur = 2
    else:
        send, send_mask = crop, mcrop
        if max(crop.size) < 1024:  # zona pequeña: ampliarla para que la IA trabaje con más detalle
            s = 1024 / max(crop.size)
            ns = (round(crop.width * s), round(crop.height * s))
            send, send_mask = crop.resize(ns, Image.LANCZOS), mcrop.resize(ns, Image.NEAREST)
        full_prompt = (prompt or ZONE_PROMPT) + (
            " Only modify the masked/selected area; everything outside it must stay exactly the same.")
        out = edit_image(provider, api_key, model, full_prompt, send, ai_quality=ai_quality,
                         mask=send_mask if provider == "openai" else None)
        out = out.convert("RGB").resize(crop.size, Image.LANCZOS)
        blur = max(2, int(max(crop.size) * 0.006))
    feather = mcrop.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(blur))
    rgb.paste(Image.composite(out, crop, feather), box[:2])
    if has_alpha:
        rgb = rgb.convert("RGBA")
        rgb.putalpha(base.convert("RGBA").split()[3])
    return rgb


# ----------------------------------------------------------------- GUI
class Task:
    def __init__(self, path):
        self.path = Path(path)
        self.status = "Pendiente"
        self.result = None  # ruta del resultado
        self.history = []  # resultados anteriores (para deshacer)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1360x840")
        self.minsize(1100, 680)
        self.cfg = load_config()
        self.tasks: list[Task] = []
        self.preset_vars = {name: tk.BooleanVar(value=False) for name in PRESETS}
        self.step_mode = tk.BooleanVar(value=False)
        self.size = tk.StringVar(value="Máxima de la IA (recomendado)")
        self.fmt = tk.StringVar(value="JPEG")
        self.quality = tk.IntVar(value=95)
        self.ai_quality = tk.StringVar(value="high")
        self.protect_prompt = tk.BooleanVar(value=True)
        self.restore_faces = tk.BooleanVar(value=True)
        self.uhd = tk.BooleanVar(value=True)
        self.use_esrgan = tk.BooleanVar(value=esrgan_available())
        self.out_dir = tk.StringVar(value=self.cfg["out_dir"])
        self.status = tk.StringVar(value="Procesando 0 de 0 imágenes (0%)")
        self.view = tk.StringVar(value="deslizador")
        self.zoom_txt = tk.StringVar(value="Ajustar")
        # pincel / corrección por zonas
        self.brush = tk.BooleanVar(value=False)
        self.brush_size = tk.DoubleVar(value=40)
        self.eraser = tk.BooleanVar(value=False)
        self.zone_prompt = tk.StringVar(value=ZONE_PROMPT)
        self._mask = None
        self._mask_key = None
        self._last_pt = None
        self._rinfo = (0.0, 0.0, 1.0)
        # estado de la vista previa
        self._split = 0.5
        self._scale = None  # None = ajustar a la ventana
        self._pan = [0.0, 0.0]
        self._boxes = []  # [(x0, y0, w, h)] zonas de imagen dibujadas
        self._last_scale = 1.0
        self._drag = None
        self._cache = {}
        self._photos = []
        self._shown_task = None
        self.worker = None
        self.pause_evt = threading.Event()
        self.stop_evt = threading.Event()
        self._build()

    # ---------- layout
    def _build(self):
        menu = tk.Menu(self)
        m_file = tk.Menu(menu, tearoff=0)
        m_file.add_command(label="Añadir imágenes…", command=self.add_files, accelerator="Ctrl+O")
        m_file.add_command(label="Añadir carpeta…", command=self.add_folder)
        m_file.add_command(label="↻ Reprocesar resultado seleccionado", command=self.reprocess,
                           accelerator="Ctrl+R")
        m_file.add_separator()
        m_file.add_command(label="Exportar resultado…", command=self.export_result, accelerator="Ctrl+S")
        m_file.add_command(label="Exportar comparación antes/después…", command=self.export_comparison)
        m_file.add_command(label="Exportar todos los resultados…", command=self.export_all)
        m_file.add_command(label="Abrir carpeta de resultados", command=self.open_out_dir)
        m_file.add_separator()
        m_file.add_command(label="Salir", command=self.destroy)
        m_cfg = tk.Menu(menu, tearoff=0)
        m_cfg.add_command(label="Proveedor de IA y clave de API…", command=self.open_settings)
        menu.add_cascade(label="Archivo", menu=m_file)
        menu.add_cascade(label="Configuración", menu=m_cfg)
        self.config(menu=menu)
        self.bind("<Control-s>", lambda e: self.export_result())
        self.bind("<Control-o>", lambda e: self.add_files())
        self.bind("<Control-r>", lambda e: self.reprocess())

        main = ttk.PanedWindow(self, orient="horizontal")
        main.pack(fill="both", expand=True)

        # izquierda: lista de tareas
        left = ttk.Frame(main, padding=6)
        self.lbl_tasks = ttk.Label(left, text="Lista de tareas (0)", font=("Segoe UI", 11, "bold"))
        self.lbl_tasks.pack(anchor="w")
        bar = ttk.Frame(left)
        bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="+ Añadir", command=self.add_files).pack(side="left")
        ttk.Button(bar, text="Quitar", command=self.remove_selected).pack(side="left", padx=4)
        ttk.Button(bar, text="Limpiar", command=self.clear_tasks).pack(side="left")
        ttk.Button(left, text="↻ Reprocesar resultado (usarlo como nueva entrada)",
                   command=self.reprocess).pack(fill="x", pady=(0, 4))
        self.tree = ttk.Treeview(left, columns=("estado",), show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="Archivo")
        self.tree.heading("estado", text="Estado")
        self.tree.column("#0", width=170)
        self.tree.column("estado", width=110, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.refresh_preview())
        ctx = tk.Menu(self, tearoff=0)
        ctx.add_command(label="↻ Reprocesar resultado", command=self.reprocess)
        ctx.add_command(label="Exportar resultado…", command=self.export_result)
        ctx.add_command(label="Abrir resultado", command=self.open_result)
        ctx.add_separator()
        ctx.add_command(label="Quitar de la lista", command=self.remove_selected)

        def show_ctx(e):
            row = self.tree.identify_row(e.y)
            if row and row not in self.tree.selection():
                self.tree.selection_set(row)
            ctx.tk_popup(e.x_root, e.y_root)
        self.tree.bind("<Button-3>", show_ctx)
        if IS_MAC:  # en Mac el clic derecho es Button-2 (y también Ctrl+clic)
            self.tree.bind("<Button-2>", show_ctx)
            self.tree.bind("<Control-Button-1>", show_ctx)
        main.add(left, weight=1)

        # centro: vista previa
        center = ttk.Frame(main, padding=6)
        tb = ttk.Frame(center)
        tb.pack(fill="x", pady=(0, 4))
        for text, val in (("Original", "original"), ("Resultado IA", "resultado"),
                          ("Lado a lado", "lado"), ("Antes / Después", "deslizador")):
            ttk.Radiobutton(tb, text=text, variable=self.view, value=val, style="Toolbutton",
                            command=self.refresh_preview).pack(side="left", padx=2)
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Button(tb, text="−", width=3, command=lambda: self.zoom(1 / 1.25)).pack(side="left")
        ttk.Label(tb, textvariable=self.zoom_txt, width=8, anchor="center").pack(side="left")
        ttk.Button(tb, text="+", width=3, command=lambda: self.zoom(1.25)).pack(side="left")
        ttk.Button(tb, text="Ajustar", command=self.zoom_fit).pack(side="left", padx=(6, 2))
        ttk.Button(tb, text="100%", command=self.zoom_100).pack(side="left")
        ttk.Button(tb, text="Exportar…", command=self.export_result).pack(side="right")
        ttk.Button(tb, text="Abrir", command=self.open_result).pack(side="right", padx=4)

        # barra del pincel: corregir solo zonas pintadas a mano
        zb = ttk.Frame(center)
        zb.pack(fill="x", pady=(0, 4))
        ttk.Checkbutton(zb, text="🖌 Corregir zona (pincel)", variable=self.brush, style="Toolbutton",
                        command=self._toggle_brush).pack(side="left")
        ttk.Label(zb, text=" Tamaño").pack(side="left")
        ttk.Scale(zb, from_=5, to=200, variable=self.brush_size, length=110).pack(side="left")
        ttk.Checkbutton(zb, text="Goma", variable=self.eraser).pack(side="left", padx=(6, 0))
        ttk.Button(zb, text="Borrar trazos", command=self.clear_mask).pack(side="left", padx=4)
        self.btn_zone_local = ttk.Button(zb, text="Relleno local (gratis)",
                                         command=lambda: self.run_zone("local"))
        self.btn_zone_local.pack(side="left", padx=(8, 2))
        self.btn_zone_ai = ttk.Button(zb, text="Corregir con IA", command=lambda: self.run_zone("ia"))
        self.btn_zone_ai.pack(side="left", padx=2)
        ttk.Button(zb, text="↶ Deshacer", command=self.undo_result).pack(side="left", padx=(8, 0))
        ttk.Label(zb, text="  Instrucción zona:").pack(side="left")
        ttk.Entry(zb, textvariable=self.zone_prompt).pack(side="left", fill="x", expand=True)

        self.canvas = tk.Canvas(center, bg="#f7f7fa", highlightthickness=1, highlightbackground="#ccc",
                                cursor="fleur")
        self.canvas.pack(fill="both", expand=True)
        c = self.canvas
        c.bind("<Configure>", lambda e: self.refresh_preview())
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._motion)
        for b in ("2", "3"):  # botón central/derecho: siempre mover
            c.bind(f"<ButtonPress-{b}>", lambda e: self._press(e, pan=True))
            c.bind(f"<B{b}-Motion>", self._motion)
        c.bind("<MouseWheel>", lambda e: self.zoom(1.2 if e.delta > 0 else 1 / 1.2, e.x, e.y))
        c.bind("<Double-Button-1>", lambda e: None if self.brush.get() else self.zoom_fit())
        c.bind("<ButtonRelease-1>", lambda e: setattr(self, "_last_pt", None))
        c.bind("<Motion>", self._brush_cursor)
        c.bind("<Leave>", lambda e: c.delete("cursor"))
        self.bind("<Control-z>", lambda e: self.undo_result())
        ttk.Label(center, foreground="#888",
                  text="Rueda: zoom · Arrastrar: mover (con pincel: pintar) · Clic derecho: mover · "
                       "Antes/Después: arrastra la barra · Doble clic: ajustar · Ctrl+Z: deshacer"
                  ).pack(anchor="w", pady=(3, 0))
        main.add(center, weight=4)

        # derecha: configuración
        right = ttk.Frame(main, padding=8)
        pv = ttk.Frame(right)
        pv.pack(fill="x", pady=(0, 8))
        self.lbl_provider = ttk.Label(pv, foreground="#5568d3")
        self.lbl_provider.pack(side="left")
        ttk.Button(pv, text="Cambiar…", command=self.open_settings).pack(side="right")
        self._update_provider_label()
        ttk.Label(right, text="Opciones de edición", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        grid = ttk.Frame(right)
        grid.pack(fill="x", pady=4)
        for i, name in enumerate(PRESETS):
            ttk.Checkbutton(grid, text=name, variable=self.preset_vars[name], style="Toolbutton",
                            command=lambda n=name: self.on_preset(n)).grid(
                row=i // 2, column=i % 2, sticky="ew", padx=2, pady=2)
        ttk.Label(right, foreground="#888", text="Puedes marcar varias a la vez (se combinan).").pack(anchor="w")
        ttk.Checkbutton(right, text="Aplicar por pasos (una pasada por opción: más lento y caro)",
                        variable=self.step_mode).pack(anchor="w")
        grid.columnconfigure((0, 1), weight=1)

        ttk.Label(right, text="Instrucción (prompt)", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 0))
        self.prompt = tk.Text(right, height=7, wrap="word", font=("Segoe UI", 10))
        self.prompt.pack(fill="x", pady=4)

        ttk.Label(right, text="Rostros", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(right, text="Pedir a la IA que no cambie los rostros",
                        variable=self.protect_prompt).pack(anchor="w")
        ttk.Checkbutton(right, text="Restaurar rostros originales (recomendado en fotos)",
                        variable=self.restore_faces).pack(anchor="w")
        ttk.Checkbutton(right, text="Salida UHD muy nítida (sin pixelado)",
                        variable=self.uhd).pack(anchor="w")
        ttk.Checkbutton(right, text="Nitidez local Real-ESRGAN (caras y ampliación, usa tu GPU)",
                        variable=self.use_esrgan,
                        state="normal" if esrgan_available() else "disabled").pack(anchor="w")

        ttk.Label(right, text="Salida", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 0))
        ttk.Label(right, text="Calidad IA (OpenAI)").pack(anchor="w")
        ttk.Combobox(right, textvariable=self.ai_quality, values=AI_QUALITY, state="readonly").pack(fill="x")
        ttk.Label(right, text="Tamaño de salida").pack(anchor="w", pady=(6, 0))
        ttk.Combobox(right, textvariable=self.size, values=list(SIZES), state="readonly").pack(fill="x")
        ttk.Label(right, text="Formato de salida").pack(anchor="w", pady=(6, 0))
        ttk.Combobox(right, textvariable=self.fmt, values=list(FORMATS), state="readonly").pack(fill="x")
        ttk.Label(right, text="Ruta de guardado automático").pack(anchor="w", pady=(6, 0))
        rp = ttk.Frame(right)
        rp.pack(fill="x")
        ttk.Entry(rp, textvariable=self.out_dir).pack(side="left", fill="x", expand=True)
        ttk.Button(rp, text="Examinar", command=self.pick_out_dir).pack(side="left", padx=(4, 0))
        ttk.Label(right, text="Calidad de imagen").pack(anchor="w", pady=(6, 0))
        q = ttk.Frame(right)
        q.pack(fill="x")
        ttk.Scale(q, from_=10, to=100, variable=self.quality,
                  command=lambda v: self.quality.set(int(float(v)))).pack(side="left", fill="x", expand=True)
        ttk.Label(q, textvariable=self.quality, width=4).pack(side="left")
        main.add(right, weight=1)

        # abajo: progreso y control
        bottom = ttk.Frame(self, padding=8)
        bottom.pack(fill="x")
        info = ttk.Frame(bottom)
        info.pack(side="left", fill="x", expand=True)
        ttk.Label(info, textvariable=self.status).pack(anchor="w")
        self.progress = ttk.Progressbar(info, maximum=100)
        self.progress.pack(fill="x", padx=(0, 20))
        self.btn_start = ttk.Button(bottom, text="Iniciar", command=self.start)
        self.btn_start.pack(side="left", padx=4)
        self.btn_pause = ttk.Button(bottom, text="Pausar", command=self.toggle_pause, state="disabled")
        self.btn_pause.pack(side="left", padx=4)
        self.btn_stop = ttk.Button(bottom, text="Detener", command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", padx=4)

    # ---------- tareas
    def _add_paths(self, paths):
        known = {t.path for t in self.tasks}
        for p in paths:
            p = Path(p)
            if p.suffix.lower() in IMG_EXT and p not in known:
                t = Task(p)
                self.tasks.append(t)
                self.tree.insert("", "end", iid=str(len(self.tasks) - 1), text=p.name, values=(t.status,))
        self.lbl_tasks.config(text=f"Lista de tareas ({len(self.tasks)})")

    def add_files(self):
        self._add_paths(filedialog.askopenfilenames(
            filetypes=[("Imágenes", " ".join("*" + e for e in IMG_EXT)), ("Todos", "*.*")]))

    def add_folder(self):
        d = filedialog.askdirectory()
        if d:
            self._add_paths(sorted(str(p) for p in Path(d).iterdir()))

    def _rebuild_tree(self):
        self.tree.delete(*self.tree.get_children())
        for i, t in enumerate(self.tasks):
            self.tree.insert("", "end", iid=str(i), text=t.path.name, values=(t.status,))
        self.lbl_tasks.config(text=f"Lista de tareas ({len(self.tasks)})")

    def remove_selected(self):
        if self.worker:
            return
        sel = {int(i) for i in self.tree.selection()}
        self.tasks = [t for i, t in enumerate(self.tasks) if i not in sel]
        self._rebuild_tree()
        self.refresh_preview()

    def reprocess(self):
        """Añade el resultado de las tareas seleccionadas como nuevas tareas pendientes,
        para aplicarles otra pasada (encadenar ediciones)."""
        if self.worker:
            return
        sel = [self.tasks[int(i)] for i in self.tree.selection()]
        results = [t.result for t in sel if t.result]
        if not results:
            messagebox.showinfo("Reprocesar", "Selecciona en la lista una o más imágenes ya procesadas.")
            return
        first = len(self.tasks)
        self._add_paths(results)
        new = [str(i) for i in range(first, len(self.tasks))]
        if new:
            self.tree.selection_set(new)
            self.tree.see(new[-1])
        if self.restore_faces.get():
            if messagebox.askyesno(
                    "Reprocesar",
                    "«Restaurar rostros originales» está activado.\n\n"
                    "En una segunda pasada pegaría de nuevo las caras de la entrada, con lo que "
                    "cualquier resto que haya sobre ellas volvería a aparecer.\n\n"
                    "¿Desactivarlo para esta pasada?"):
                self.restore_faces.set(False)
        self.status.set(f"{len(new)} imagen(es) añadidas para reprocesar. Ajusta el prompt y pulsa Iniciar.")

    def clear_tasks(self):
        if self.worker:
            return
        self.tasks.clear()
        self._rebuild_tree()
        self.refresh_preview()

    def set_task_status(self, idx, status, label=None):
        self.tasks[idx].status = status
        self.tree.item(str(idx), values=(label or status,))
        sel = self.tree.selection()
        if status == "Hecho" and (not sel or sel[0] == str(idx)):
            self.tree.selection_set(str(idx))  # muestra la comparación automáticamente
            self.refresh_preview()

    # ---------- opciones
    def selected_presets(self):
        return [n for n in PRESET_ORDER if self.preset_vars[n].get()]

    def on_preset(self, name):
        if name == "Personalizado":  # texto libre: desmarca el resto y deja el cuadro vacío
            if self.preset_vars[name].get():
                for n, v in self.preset_vars.items():
                    if n != name:
                        v.set(False)
                self.prompt.delete("1.0", "end")
                self.prompt.focus_set()
            return
        self.preset_vars["Personalizado"].set(False)
        self.prompt.delete("1.0", "end")
        self.prompt.insert("1.0", compose_prompt(self.selected_presets()))
        # en el estilo artístico se espera que las caras cambien
        keep = not self.preset_vars["Artístico"].get()
        self.protect_prompt.set(keep)
        self.restore_faces.set(keep)

    def pick_out_dir(self):
        d = filedialog.askdirectory(initialdir=self.out_dir.get())
        if d:
            self.out_dir.set(d)

    def api_key(self, provider=None):
        p = provider or self.cfg["provider"]
        return self.cfg["providers"][p].get("api_key") or os.environ.get(PROVIDERS[p]["env"], "")

    def _update_provider_label(self):
        p = self.cfg["provider"]
        self.lbl_provider.config(
            text=f"IA: {PROVIDERS[p]['label']} · {self.cfg['providers'][p]['model']}"
                 + ("" if self.api_key() else "  (sin clave)"))

    def open_settings(self):
        dlg = tk.Toplevel(self)
        dlg.title("Proveedor de IA")
        dlg.transient(self)
        dlg.grab_set()
        dlg.resizable(False, False)
        f = ttk.Frame(dlg, padding=14)
        f.pack(fill="both")
        labels = {v["label"]: k for k, v in PROVIDERS.items()}
        prov = tk.StringVar(value=PROVIDERS[self.cfg["provider"]]["label"])
        key = tk.StringVar()
        model = tk.StringVar()
        show = tk.BooleanVar(value=False)
        current = {"p": self.cfg["provider"]}
        work = {k: dict(v) for k, v in self.cfg["providers"].items()}  # copia de trabajo

        def load(p):
            key.set(work[p].get("api_key", ""))
            model.set(work[p].get("model", PROVIDERS[p]["model"]))
            cb_model.config(values=PROVIDERS[p]["models"])

        def on_change(_=None):
            work[current["p"]].update(api_key=key.get().strip(), model=model.get().strip())
            current["p"] = labels[prov.get()]
            load(current["p"])

        ttk.Label(f, text="Proveedor").grid(row=0, column=0, sticky="w")
        cb = ttk.Combobox(f, textvariable=prov, values=list(labels), state="readonly", width=40)
        cb.grid(row=0, column=1, columnspan=2, sticky="ew", pady=4)
        cb.bind("<<ComboboxSelected>>", on_change)
        ttk.Label(f, text="Clave de API").grid(row=1, column=0, sticky="w")
        e_key = ttk.Entry(f, textvariable=key, show="*", width=42)
        e_key.grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Checkbutton(f, text="Mostrar", variable=show,
                        command=lambda: e_key.config(show="" if show.get() else "*")).grid(row=1, column=2, padx=4)
        ttk.Label(f, text="Modelo").grid(row=2, column=0, sticky="w")
        cb_model = ttk.Combobox(f, textvariable=model, width=40)  # editable para modelos nuevos
        cb_model.grid(row=2, column=1, columnspan=2, sticky="ew", pady=4)
        ttk.Label(f, foreground="#888", justify="left",
                  text="OpenAI: sunburst = máxima calidad y fidelidad al editar;\n"
                       "            flare = más rápido y barato.\n"
                       "xAI: grok-imagine-image-2.0\n"
                       "La clave se guarda en config.json junto al programa.").grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(6, 10))
        load(current["p"])

        def ok():
            on_change()
            self.cfg["providers"] = work
            self.cfg["provider"] = current["p"]
            save_config(self.cfg)
            self._update_provider_label()
            dlg.destroy()

        test_lbl = ttk.Label(f, text="", wraplength=420, justify="left")
        test_lbl.grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))

        def run_test():
            p, k, mdl = current["p"], key.get().strip(), model.get().strip()
            if not k:
                test_lbl.config(text="Pega primero una clave de API.", foreground="#c0392b")
                return
            btn_test.config(state="disabled")
            test_lbl.config(text="Probando conexión…", foreground="#555")
            out = []
            threading.Thread(target=lambda: out.append(test_connection(p, k, mdl)), daemon=True).start()

            def poll():  # el resultado se lee desde el hilo de la interfaz
                if not dlg.winfo_exists():
                    return
                if not out:
                    dlg.after(100, poll)
                    return
                ok_, msg = out[0]
                btn_test.config(state="normal")
                test_lbl.config(text=("✔ " if ok_ else "✖ ") + msg,
                                foreground="#1e8449" if ok_ else "#c0392b")
            poll()

        b = ttk.Frame(f)
        b.grid(row=4, column=0, columnspan=3, sticky="ew")
        btn_test = ttk.Button(b, text="Probar conexión", command=run_test)
        btn_test.pack(side="left")
        ttk.Button(b, text="Cancelar", command=dlg.destroy).pack(side="right")
        ttk.Button(b, text="Guardar", command=ok).pack(side="right", padx=6)
        e_key.focus_set()

    # ---------- vista previa
    def _load(self, path, size=None):
        """Abre una imagen (con caché). Las transparentes se muestran sobre tablero de ajedrez.
        Si se da `size`, la devuelve redimensionada a ese tamaño (para comparar con la original)."""
        key = (str(path), Path(path).stat().st_mtime, size)
        if key not in self._cache:
            if size:
                img = self._load(path).resize(size, Image.LANCZOS)
            else:
                img = Image.open(path)
                img.load()
                if img.mode in ("RGBA", "LA", "P"):
                    img = img.convert("RGBA")
                    board = Image.new("RGBA", img.size, "#ffffff")
                    tile = Image.new("RGBA", (16, 16), "#d9d9d9")
                    for y in range(0, img.height, 16):
                        for x in range((y // 16) % 2 * 16, img.width, 32):
                            board.paste(tile, (x, y))
                    img = Image.alpha_composite(board, img)
                img = img.convert("RGB")
            if len(self._cache) > 8:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = img
        return self._cache[key]

    def _render(self, img, box_w, box_h, scale):
        """Recorta y escala solo la parte visible según zoom y desplazamiento."""
        dw, dh = img.width * scale, img.height * scale
        mx, my = max(0.0, (dw - box_w) / 2), max(0.0, (dh - box_h) / 2)
        self._pan[0] = min(max(self._pan[0], -mx), mx)
        self._pan[1] = min(max(self._pan[1], -my), my)
        vw, vh = min(box_w, dw), min(box_h, dh)
        x0 = dw / 2 + self._pan[0] - vw / 2
        y0 = dh / 2 + self._pan[1] - vh / 2
        src = (x0 / scale, y0 / scale, (x0 + vw) / scale, (y0 + vh) / scale)
        self._rinfo = (src[0], src[1], scale)  # para convertir clics en coordenadas de la imagen
        resample = Image.LANCZOS if scale < 1 else (Image.NEAREST if scale >= 3 else Image.BILINEAR)
        return img.resize((max(1, round(vw)), max(1, round(vh))), resample, box=src, reducing_gap=3.0)

    def _selected_task(self):
        sel = self.tree.selection()
        return self.tasks[int(sel[0])] if sel else None

    def refresh_preview(self):
        c = self.canvas
        c.delete("all")
        self._photos, self._boxes = [], []
        w, h = c.winfo_width(), c.winfo_height()
        t = self._selected_task()
        if t is not self._shown_task:  # imagen nueva: volver a «ajustar»
            self._shown_task, self._scale, self._pan = t, None, [0.0, 0.0]
        if not t:
            c.create_text(w / 2, h / 2, text="Selecciona una imagen para vista previa", fill="#888")
            return
        mode = self.view.get()
        note = None
        if self.brush.get():  # con el pincel se pinta sobre la imagen que se va a corregir
            mode = "resultado" if t.result else "original"
            note = "Pinta las zonas a corregir · luego «Relleno local» o «Corregir con IA»"
        elif mode != "original" and not t.result:
            mode, note = "original", "Aún sin resultado: mostrando la original"
        try:
            before = self._load(t.path)
            after = self._load(t.result, before.size) if t.result else None
        except Exception as e:
            c.create_text(w / 2, h / 2, text=f"No se puede abrir: {e}", fill="red")
            return

        lab_h = 22
        if mode == "lado":
            box_w, box_h = (w - 30) / 2, h - lab_h - 10
        else:
            box_w, box_h = w - 20, h - lab_h - 10
        fit = min(box_w / before.width, box_h / before.height, 1.0)
        scale = self._scale or fit
        self._last_scale, self._fit_scale = scale, fit
        self.zoom_txt.set(f"{round(scale * 100)}%")

        def put(img, cx, cy, label=None):
            ph = ImageTk.PhotoImage(img)
            self._photos.append(ph)
            c.create_image(cx, cy, image=ph)
            self._boxes.append((cx - img.width / 2, cy - img.height / 2, img.width, img.height))
            if label:
                c.create_text(cx, cy + img.height / 2 + 11, text=label, fill="#555", font=("Segoe UI", 9, "bold"))

        cy = (h - lab_h) / 2
        if self.brush.get():
            base = after if mode == "resultado" else before
            view = self._render(base, box_w, box_h, scale)
            mask = self._get_mask(t, base.size)
            if mask.getbbox():  # trazos en rojo semitransparente
                mv = self._render(mask, box_w, box_h, scale).point(lambda v: v * 55 // 100)
                view = Image.composite(Image.new("RGB", view.size, (255, 30, 60)), view, mv)
            put(view, w / 2, cy, "Corrigiendo: " + ("resultado" if mode == "resultado" else "original"))
        elif mode == "original":
            put(self._render(before, box_w, box_h, scale), w / 2, cy, "Antes" if t.result else None)
        elif mode == "resultado":
            put(self._render(after, box_w, box_h, scale), w / 2, cy, "Después")
        elif mode == "lado":
            put(self._render(before, box_w, box_h, scale), w / 4 + 3, cy, "Antes")
            put(self._render(after, box_w, box_h, scale), 3 * w / 4 - 3, cy, "Después")
            c.create_line(w / 2, 6, w / 2, h - 6, fill="#ccc", dash=(4, 3))
        else:  # deslizador: misma zona de las dos imágenes, original a la izquierda de la barra
            b = self._render(before, box_w, box_h, scale)
            a = self._render(after, box_w, box_h, scale)
            sx = round(b.width * self._split)
            a.paste(b.crop((0, 0, sx, b.height)), (0, 0))
            put(a, w / 2, cy)
            x0, y0, bw, bh = self._boxes[0]
            lx = x0 + sx
            c.create_line(lx, y0, lx, y0 + bh, fill="white", width=3)
            c.create_oval(lx - 13, cy - 13, lx + 13, cy + 13, fill="white", outline="#5568d3", width=2)
            c.create_text(lx, cy, text="⇔", fill="#5568d3", font=("Segoe UI", 10, "bold"))
            c.create_text(x0 + 30, y0 + bh + 11, text="Antes", fill="#555", font=("Segoe UI", 9, "bold"))
            c.create_text(x0 + bw - 35, y0 + bh + 11, text="Después", fill="#555", font=("Segoe UI", 9, "bold"))
        if note:
            c.create_text(w / 2, 12, text=note, fill="#999")

    # zoom y desplazamiento
    def zoom(self, factor, mx=None, my=None):
        if not self._selected_task():
            return
        s0 = self._last_scale
        s1 = min(max(s0 * factor, min(self._fit_scale, 0.05)), 16.0)
        k = s1 / s0
        dx = dy = 0.0
        if mx is not None:  # ampliar hacia el punto bajo el ratón
            for (x0, y0, bw, bh) in self._boxes:
                if x0 <= mx <= x0 + bw and y0 <= my <= y0 + bh:
                    dx, dy = mx - (x0 + bw / 2), my - (y0 + bh / 2)
                    break
        self._pan = [(self._pan[0] + dx) * k - dx, (self._pan[1] + dy) * k - dy]
        self._scale = s1
        self.refresh_preview()

    def zoom_fit(self):
        self._scale, self._pan = None, [0.0, 0.0]
        self.refresh_preview()

    def zoom_100(self):
        self._scale = 1.0
        self.refresh_preview()

    def _press(self, e, pan=False):
        if self.brush.get() and not pan and self._boxes:
            self._drag, self._last_pt = ("paint", e.x, e.y), None
            self._paint(e)
            return
        slider = self.view.get() == "deslizador" and not pan and self._boxes and \
            (self._selected_task() and self._selected_task().result)
        self._drag = ("split" if slider else "pan", e.x, e.y)
        if slider:
            self._motion(e)

    def _motion(self, e):
        if not self._drag:
            return
        kind, px, py = self._drag
        if kind == "paint":
            self._paint(e)
            return
        if kind == "split" and self._boxes:
            x0, _, bw, _ = self._boxes[0]
            self._split = min(max((e.x - x0) / bw, 0.0), 1.0)
        else:
            self._pan[0] -= e.x - px
            self._pan[1] -= e.y - py
            self._drag = (kind, e.x, e.y)
        self.refresh_preview()

    # ---------- pincel y corrección por zonas
    def _get_mask(self, t, size):
        key = (id(t), str(t.result or t.path), size)
        if self._mask is None or self._mask_key != key:
            self._mask, self._mask_key = Image.new("L", size, 0), key
        return self._mask

    def _toggle_brush(self):
        self.canvas.config(cursor="crosshair" if self.brush.get() else "fleur")
        self.refresh_preview()

    def _to_image(self, x, y):
        sx, sy, s = self._rinfo
        bx, by, _, _ = self._boxes[0]
        return sx + (x - bx) / s, sy + (y - by) / s

    def _paint(self, e):
        if self._mask is None or not self._boxes:
            return
        ix, iy = self._to_image(e.x, e.y)
        r = self.brush_size.get() / self._rinfo[2] / 2  # tamaño en pantalla -> píxeles de imagen
        fill = 0 if self.eraser.get() else 255
        d = ImageDraw.Draw(self._mask)
        if self._last_pt:
            d.line([self._last_pt, (ix, iy)], fill=fill, width=max(1, int(2 * r)))
        d.ellipse((ix - r, iy - r, ix + r, iy + r), fill=fill)
        self._last_pt = (ix, iy)
        self.refresh_preview()
        self._brush_cursor(e)

    def _brush_cursor(self, e):
        c = self.canvas
        c.delete("cursor")
        if self.brush.get():
            r = self.brush_size.get() / 2
            c.create_oval(e.x - r, e.y - r, e.x + r, e.y + r, outline="white", width=2, tags="cursor")
            c.create_oval(e.x - r - 1, e.y - r - 1, e.x + r + 1, e.y + r + 1, outline="#333", tags="cursor")

    def clear_mask(self):
        if self._mask is not None:
            self._mask = Image.new("L", self._mask.size, 0)
        self.refresh_preview()

    def run_zone(self, method):
        t = self._selected_task()
        if not t or self._mask is None or not self._mask.getbbox():
            messagebox.showinfo("Corregir zona", "Activa «🖌 Corregir zona», selecciona una imagen "
                                                 "y pinta encima de lo que quieres corregir.")
            return
        if method == "ia" and not self.api_key():
            messagebox.showwarning("Sin clave", "Configura tu clave de API (Configuración → Proveedor de IA).")
            return
        base_path = t.result or t.path
        mask = self._mask.copy()
        p = self.cfg["provider"]
        args = dict(prompt=self.zone_prompt.get().strip(), provider=p, api_key=self.api_key(),
                    model=self.cfg["providers"][p]["model"], ai_quality=self.ai_quality.get())
        out_dir, ext, q = Path(self.out_dir.get()), FORMATS[self.fmt.get()][1], self.quality.get()
        for b in (self.btn_zone_local, self.btn_zone_ai):
            b.config(state="disabled")
        self.status.set("Corrigiendo zona con IA…" if method == "ia" else "Rellenando zona…")
        res = []

        def work():
            try:
                base = Image.open(base_path)
                base.load()
                m = mask.resize(base.size, Image.BILINEAR).point(lambda v: 255 if v > 127 else 0)
                out = apply_zone(base, m, method, **args)
                out_dir.mkdir(parents=True, exist_ok=True)
                path = out_dir / f"{t.path.stem}_zona_{time.strftime('%Y%m%d_%H%M%S')}{ext}"
                save_image(out, path, q)
                res.append(path)
            except Exception as e:
                res.append(e)
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not res:
                self.after(150, poll)
                return
            for b in (self.btn_zone_local, self.btn_zone_ai):
                b.config(state="normal")
            if isinstance(res[0], Exception):
                self.status.set("Error al corregir la zona")
                messagebox.showerror("Corregir zona", str(res[0]))
                return
            t.history.append(t.result)
            t.result = res[0]
            if t.status != "Hecho":
                t.status = "Hecho"
            self.tree.item(str(self.tasks.index(t)), values=("Hecho · retocado",))
            self._mask = None  # trazos aplicados: empezar limpio
            self.status.set(f"Zona corregida y guardada: {res[0].name}  (Ctrl+Z para deshacer)")
            self.refresh_preview()
        poll()

    def undo_result(self):
        t = self._selected_task()
        if not t or not t.history:
            self.status.set("Nada que deshacer en esta imagen.")
            return
        t.result = t.history.pop()
        self._mask = None
        self.status.set("Deshecho: vuelve la versión anterior (el archivo nuevo sigue en la carpeta).")
        self.refresh_preview()

    # ---------- exportar
    def _need_result(self):
        t = self._selected_task()
        if not t or not t.result:
            messagebox.showinfo("Exportar", "Selecciona en la lista una imagen ya procesada.")
            return None
        return t

    def _ask_save(self, initial):
        return filedialog.asksaveasfilename(
            initialdir=self.out_dir.get(), initialfile=initial,
            defaultextension=Path(initial).suffix,
            filetypes=[("JPEG", "*.jpg"), ("PNG", "*.png"), ("WEBP", "*.webp")])

    def export_result(self):
        t = self._need_result()
        if not t:
            return
        p = self._ask_save(f"{t.path.stem}_editado{FORMATS[self.fmt.get()][1]}")
        if p:
            save_image(Image.open(t.result), p, self.quality.get())
            self.status.set(f"Exportado: {p}")

    def export_comparison(self):
        t = self._need_result()
        if not t:
            return
        p = self._ask_save(f"{t.path.stem}_antes_despues.jpg")
        if not p:
            return
        a = Image.open(t.path).convert("RGB")
        b = Image.open(t.result).convert("RGB").resize(a.size, Image.LANCZOS)
        gap, lab = max(8, a.width // 150), max(40, a.height // 18)
        out = Image.new("RGB", (a.width * 2 + gap, a.height + lab), "white")
        out.paste(a, (0, lab))
        out.paste(b, (a.width + gap, lab))
        d = ImageDraw.Draw(out)
        font = None
        for name in ("segoeuib.ttf", "arialbd.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                     "/Library/Fonts/Arial Bold.ttf", "DejaVuSans-Bold.ttf"):
            try:
                font = ImageFont.truetype(name, int(lab * 0.6))
                break
            except OSError:
                pass
        if font is None:
            font = ImageFont.load_default(size=int(lab * 0.6))
        for text, x in (("Antes", a.width / 2), ("Después", a.width * 1.5 + gap)):
            d.text((x, lab / 2), text, fill="#333", font=font, anchor="mm")
        save_image(out, p, self.quality.get())
        self.status.set(f"Comparación exportada: {p}")

    def export_all(self):
        done = [t for t in self.tasks if t.result]
        if not done:
            messagebox.showinfo("Exportar", "Todavía no hay imágenes procesadas.")
            return
        d = filedialog.askdirectory(title="Carpeta de destino", initialdir=self.out_dir.get())
        if not d:
            return
        ext = FORMATS[self.fmt.get()][1]
        for t in done:
            save_image(Image.open(t.result), Path(d) / f"{t.path.stem}_editado{ext}", self.quality.get())
        messagebox.showinfo("Exportar", f"{len(done)} imágenes exportadas a:\n{d}")

    def open_out_dir(self):
        p = Path(self.out_dir.get())
        p.mkdir(parents=True, exist_ok=True)
        open_path(p)

    def open_result(self):
        t = self._selected_task()
        if t and t.result:
            open_path(t.result)

    # ---------- procesamiento
    def start(self):
        if self.worker:
            return
        prompt = self.prompt.get("1.0", "end").strip()
        if not prompt:
            messagebox.showwarning("Falta instrucción", "Escribe un prompt o elige una opción de edición.")
            return
        if not self.api_key():
            messagebox.showwarning("Sin clave", "Configura el proveedor y tu clave de API "
                                                "(menú Configuración → Proveedor de IA).")
            self.open_settings()
            return
        pending = [i for i, t in enumerate(self.tasks) if t.status != "Hecho"]
        if not pending:
            messagebox.showinfo("Nada que hacer", "No hay tareas pendientes.")
            return
        chosen = self.selected_presets()
        # por pasos: una instrucción por opción (si el texto no se editó a mano)
        if self.step_mode.get() and len(chosen) > 1 and prompt == compose_prompt(chosen):
            steps = [PRESETS[n] for n in chosen]
        else:
            steps = [prompt]
        extra = (UHD_QUALITY if self.uhd.get() else "") + \
            (PROTECT_FACES if self.protect_prompt.get() else "")  # fidelidad al final: prioridad
        steps = [s + extra for s in steps]
        self.cfg["out_dir"] = self.out_dir.get()
        save_config(self.cfg)
        self.stop_evt.clear()
        self.pause_evt.set()
        self.btn_start.config(state="disabled")
        self.btn_pause.config(state="normal", text="Pausar")
        self.btn_stop.config(state="normal")
        opts = dict(steps=steps, size=SIZES[self.size.get()], fmt=FORMATS[self.fmt.get()],
                    quality=self.quality.get(), out_dir=Path(self.out_dir.get()),
                    provider=self.cfg["provider"], key=self.api_key(),
                    model=self.cfg["providers"][self.cfg["provider"]]["model"],
                    ai_quality=self.ai_quality.get(), restore=self.restore_faces.get(),
                    esrgan=self.use_esrgan.get() and esrgan_available(),
                    transparent="Eliminar fondo" in chosen and self.fmt.get() != "JPEG")
        self.worker = threading.Thread(target=self._run, args=(pending, opts), daemon=True)
        self.worker.start()

    def toggle_pause(self):
        if self.pause_evt.is_set():
            self.pause_evt.clear()
            self.btn_pause.config(text="Reanudar")
        else:
            self.pause_evt.set()
            self.btn_pause.config(text="Pausar")

    def stop(self):
        self.stop_evt.set()
        self.pause_evt.set()

    def _run(self, indices, o):
        o["out_dir"].mkdir(parents=True, exist_ok=True)
        total, done = len(indices), 0
        errors = []
        for idx in indices:
            self.pause_evt.wait()
            if self.stop_evt.is_set():
                break
            t = self.tasks[idx]
            self.after(0, self.set_task_status, idx, "Procesando…")
            try:
                src, n_steps = t.path, len(o["steps"])
                for si, step in enumerate(o["steps"]):  # 1 paso normalmente; varios en «por pasos»
                    if self.stop_evt.is_set():
                        raise RuntimeError("Detenido por el usuario")
                    if n_steps > 1:
                        self.after(0, self.set_task_status, idx, "Procesando…", f"Paso {si + 1}/{n_steps}…")
                    last = si == n_steps - 1  # el fondo transparente solo en la última pasada
                    src = edit_image(o["provider"], o["key"], o["model"], step, src,
                                     transparent=o["transparent"] and last, ai_quality=o["ai_quality"])
                img = src
                label = "Hecho"
                if o["restore"]:
                    self.after(0, self.set_task_status, idx, "Procesando…", "Rostros…")
                    try:
                        img, n, nf = restore_faces(t.path, img, sharpen=o["esrgan"])
                        label = f"Hecho · {n} rostro{'s' if n != 1 else ''}"
                        if n < nf:  # que se vea cuando la IA cambió caras que no se pudieron recuperar
                            label = f"Hecho · {n} de {nf} rostros"
                            errors.append(f"{t.path.name}: solo se restauraron {n} de {nf} rostros "
                                          "(la IA movió o redibujó demasiado a esas personas).")
                    except Exception as e:
                        errors.append(f"{t.path.name}: no se pudieron restaurar los rostros ({e})")
                if o["size"] == "max":
                    pass  # se queda la resolución que entregó la IA (hasta 3840 px)
                elif o["size"]:
                    s = o["size"] / max(img.size)
                    new = (round(img.width * s), round(img.height * s))
                    done_up = False
                    if s > 1.05 and o["esrgan"]:
                        self.after(0, self.set_task_status, idx, "Procesando…", "Ampliando (GPU)…")
                        try:
                            img, done_up = esrgan_upscale(img, new), True
                        except Exception as e:
                            errors.append(f"{t.path.name}: Real-ESRGAN falló, se usó ampliación normal ({e})")
                    if not done_up:
                        img = img.resize(new, Image.LANCZOS)
                        if s > 1:  # al ampliar, un enfoque suave evita que se vea blando
                            img = img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=2))
                else:  # «Tamaño original»: mismas dimensiones que la foto de entrada
                    with Image.open(t.path) as src:
                        if img.size != src.size:
                            if abs(img.width / img.height - src.width / src.height) < 0.01:
                                img = img.resize(src.size, Image.LANCZOS)
                            else:  # la IA cambió la proporción: no estirar a la gente
                                s = max(src.size) / max(img.size)
                                img = img.resize((round(img.width * s), round(img.height * s)),
                                                 Image.LANCZOS)
                out = o["out_dir"] / f"{t.path.stem}_ia_{time.strftime('%Y%m%d_%H%M%S')}{o['fmt'][1]}"
                save_image(img, out, o["quality"])
                t.result = out
                self.after(0, self.set_task_status, idx, "Hecho", label)
            except Exception as e:
                errors.append(f"{t.path.name}: {e}")
                self.after(0, self.set_task_status, idx, "Error")
            done += 1
            self.after(0, self._progress, done, total, int(done * 100 / total))
        self.after(0, self._finished, errors)

    def _progress(self, done, total, pct):
        self.status.set(f"Procesando {done} de {total} imágenes ({pct}% completado)")
        self.progress["value"] = pct
        self.refresh_preview()

    def _finished(self, errors):
        self.worker = None
        self.btn_start.config(state="normal")
        self.btn_pause.config(state="disabled", text="Pausar")
        self.btn_stop.config(state="disabled")
        if errors:
            messagebox.showerror("Avisos / errores", "\n\n".join(errors[:5]))


def self_test():
    """Autodiagnóstico: `--selftest`. Escribe el informe en selftest.txt (carpeta de datos)."""
    lines = [APP_NAME, f"Sistema: {sys.platform} | empaquetada: {FROZEN}", f"Recursos: {RES_DIR}", f"Datos: {DATA_DIR}"]
    try:
        import numpy as np
        img = Image.new("RGB", (640, 480), (200, 170, 150))
        lines.append(f"Detector de caras: OK ({YUNET_FILE.name}, {len(_detect_faces(np.asarray(img)))} caras en imagen vacía)")
    except Exception as e:
        lines.append(f"Detector de caras: ERROR {e}")
    if esrgan_available():
        try:
            gpu = esrgan_gpu()
            up = esrgan_batch([Image.new("RGB", (32, 32), (90, 120, 200))])[0]
            lines.append(f"Real-ESRGAN: OK (GPU {gpu[0]}: {gpu[1]}, 32px -> {up.width}px)")
        except Exception as e:
            lines.append(f"Real-ESRGAN: ERROR {e}")
    else:
        lines.append(f"Real-ESRGAN: no encontrado en {ESRGAN_EXE}")
    report = "\n".join(lines)
    (DATA_DIR / "selftest.txt").write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        self_test()
    else:
        App().mainloop()
