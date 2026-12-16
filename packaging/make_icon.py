"""Genera el icono de JCM Remove Watermark (icon.png, icon.ico para Windows, icon.icns para Mac)."""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent
S = 1024

# fondo: cuadrado redondeado con degradado verde azulado -> azul
grad = Image.new("RGB", (S, S))
top, bottom = (17, 153, 142), (58, 96, 213)
px = grad.load()
for y in range(S):
    for x in range(S):
        t = (x + y) / (2 * S)
        px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((40, 40, S - 40, S - 40), radius=220, fill=255)
icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
icon.paste(grad, (0, 0), mask)

# destello de 4 puntas (edición con IA) + uno pequeño
def sparkle(draw, cx, cy, r, w):
    pts = [(cx, cy - r), (cx + w, cy - w), (cx + r, cy), (cx + w, cy + w),
           (cx, cy + r), (cx - w, cy + w), (cx - r, cy), (cx - w, cy - w)]
    draw.polygon(pts, fill=(255, 255, 255, 255))

layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(layer)
sparkle(d, 470, 540, 300, 70)
sparkle(d, 740, 290, 120, 30)
shadow = layer.split()[3].filter(ImageFilter.GaussianBlur(18))
icon.paste((0, 0, 0, 70), (10, 16), shadow)
icon.alpha_composite(layer)

OUT.mkdir(parents=True, exist_ok=True)
icon.save(OUT / "icon.png")
icon.save(OUT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
try:
    icon.save(OUT / "icon.icns")
except Exception as e:  # algunas versiones de Pillow solo escriben ICNS en macOS
    print("Aviso: no se pudo crear icon.icns aquí:", e)
print("Iconos creados en", OUT)
