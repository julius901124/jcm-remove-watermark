# JCM Remove Watermark

Editor de imágenes por lotes con IA para Windows y macOS (Python + Tkinter).
Envía tus fotos a un modelo de edición de imágenes (OpenAI o xAI) con instrucciones predefinidas o
propias, y añade herramientas locales para conservar los rostros y la nitidez.

> Uso personal. Úsala solo con imágenes sobre las que tengas derechos.

## Funciones

- **Edición con IA por lotes**: opciones combinables (limpiar marcas, mejorar, ampliar, artístico,
  eliminar fondo) o instrucción libre; en una sola pasada o por pasos.
- **Proveedores**: OpenAI (`gpt-image-2.6-sunburst` / `flare`) o xAI (Grok), con tu propia clave y
  botón *Probar conexión*.
- **Fidelidad de rostros**: detección de caras (YuNet) y restauración de las caras originales sobre
  el resultado.
- **Nitidez local** con [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) en la GPU, y salidas
  4K / 6K / 8K.
- **Corrección por zonas** con pincel: relleno local gratuito (OpenCV) o con IA solo en la zona pintada.
- Vista previa antes/después (deslizador, lado a lado), zoom, deshacer y exportación (resultado,
  comparación o todo el lote).

## Ejecutar desde el código

```bash
pip install -r requirements.txt
python mivisiomint.py
```

La primera vez: **Configuración → Proveedor de IA**, pega tu clave y pulsa *Probar conexión*.
La clave se guarda en `config.json` (excluido del repositorio por `.gitignore`).

Real-ESRGAN es opcional en modo código: descomprime la
[release oficial](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0) en una carpeta
`realesrgan/` junto al script (o deja que lo haga el script de compilación de Windows).

## Compilar

| Sistema | Comando | Resultado |
|---|---|---|
| Windows | `powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1` | `%USERPROFILE%\JCM-Remove-Watermark-export\` |
| macOS (en un Mac) | `bash packaging/build_mac.sh` | `dist-mac/JCM Remove Watermark.app` |

Los scripts descargan lo necesario (Real-ESRGAN, modelo de caras) y generan una app que no necesita
Python. Diagnóstico: ejecutar la app con `--selftest`.

## Créditos

- [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (BSD-3-Clause), versión ncnn-vulkan.
- [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) (MIT), vía OpenCV.
- Pillow, OpenCV, NumPy, Requests, PyInstaller.
