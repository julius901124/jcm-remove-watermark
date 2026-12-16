# JCM Remove Watermark

AI batch image editor for Windows and macOS. It removes watermarks, enhances and upscales photos
with OpenAI or xAI image models (bring your own API key), keeps faces identical to the original and
adds local GPU sharpening with Real-ESRGAN.

> Use it only with images you own or have the rights to edit.

## Example

![Before and after removing a watermark](docs/example-before-after.jpg)

*Remove watermark* preset with OpenAI, processed twice (*Reprocess result*).

When a watermark crosses a face, *Restore original faces* also brings back the mark on that
face, because it pastes the original face. A second pass removes it, but then the AI redraws the
face and it may change slightly (compare the smile).

## Features

- **Batch AI editing** with combinable presets (remove watermark, enhance, upscale, artistic,
  remove background) or your own prompt; in a single pass or step by step.
- **Providers**: OpenAI (`gpt-image-2.6-sunburst` / `flare`) or xAI (Grok), with your own API key
  and a *Test connection* button.
- **Face fidelity**: face detection (YuNet) and restoration of the original faces on top of the
  AI result, so nobody's appearance changes.
- **Local sharpening** with [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) on your GPU
  (NVIDIA recommended) and 4K / 6K / 8K output.
- **Brush zone correction**: paint over leftover marks and fix them with a free local fill
  (OpenCV) or with AI on that area only.
- Before/after preview (slider or side by side), zoom, undo, reprocess and export (result,
  comparison image or the whole batch).

## Download

Get the latest build from the [Releases](../../releases) page:

| System | File | How to open |
|---|---|---|
| Windows 10/11 | `JCM-Remove-Watermark-Windows.zip` | Unzip and run `JCM Remove Watermark.exe` |
| macOS | `JCM-Remove-Watermark-Mac-kit.zip` | Build it on the Mac (see [Build](#build)) |

No Python needed for the Windows build. The first time, Windows SmartScreen may warn about an
unknown publisher: click **More info → Run anyway**.

## Getting started

### 1. Get an API key

The app does **not** include any API key: every user uses their own. Image edits are billed by
the provider to your account.

- **OpenAI** (recommended): create a key at <https://platform.openai.com/api-keys>. Your
  organization may need to be verified to use the image models.
- **xAI**: create a key at <https://console.x.ai>.

### 2. Set up the provider

The interface is in Spanish. Labels are shown below as *Spanish label* (English meaning).

1. Open **Configuración → Proveedor de IA y clave de API…** (Settings → AI provider and API key).
2. Choose the **Proveedor** (provider) and the **Modelo** (model). For OpenAI,
   `gpt-image-2.6-sunburst` gives the best quality and fidelity; `flare` is faster and cheaper.
3. Paste your key in **Clave de API** and press **Probar conexión** (Test connection). It checks
   the key for free without generating images.
4. Press **Guardar** (Save).

The key is stored only on your computer:

- Windows: `%APPDATA%\JCM Remove Watermark\config.json`
- macOS: `~/Library/Application Support/JCM Remove Watermark/config.json`
- Running from source: `config.json` next to the script (excluded from git).

## How to use

### Remove a watermark

1. Add photos with **+ Añadir** (Add) or **Archivo → Añadir carpeta…** (File → Add folder).
2. In **Opciones de edición** (Edit options) check **Marca de agua** (Watermark).
   You can check several presets at once, e.g. *Marca de agua* + *Mejorar* (enhance) +
   *Ampliar* (upscale); they are combined into one instruction.
3. For photos of people keep these checked under **Rostros** (Faces):
   - *Pedir a la IA que no cambie los rostros*: ask the AI not to change faces.
   - *Restaurar rostros originales*: paste the original faces back onto the result.
4. Under **Salida** (Output) choose the size (*Máxima de la IA* is recommended), format and the
   folder where results are saved automatically.
5. Press **Iniciar** (Start). Each image shows its status in the task list.

### Review the result

- Switch views at the top of the preview: **Original**, **Resultado IA** (AI result),
  **Lado a lado** (side by side) or **Antes / Después** (before/after slider).
- Mouse wheel zooms, dragging pans, **Ajustar** fits the image and **100%** shows real pixels.

### Fix leftovers

- **Reprocess**: if some watermark remains, select the image and use
  **↻ Reprocesar resultado** (Ctrl+R). The result becomes the new input and is cleaned again.
  **↶ Deshacer** (Undo) goes back to the previous result.
- **Brush correction**:
  1. Turn on **🖌 Corregir zona (pincel)** (Fix zone, brush) and paint over the remaining marks
     (adjust **Tamaño**, size; **Goma** is the eraser).
  2. Press **Relleno local (gratis)** (Local fill, free) for small marks on plain areas, or
     **Corregir con IA** (Fix with AI) for marks on detailed areas such as faces, hair or text.
  3. Only the painted area changes; the rest of the image stays identical.

### Export

- **Exportar…** (Export) or Ctrl+S saves the selected result.
- **Archivo → Exportar comparación antes/después…** saves a before/after image side by side.
- **Archivo → Exportar todos los resultados…** copies the whole batch to a folder.

### Tips

- *Salida UHD muy nítida* asks the AI for a highly detailed, non-pixelated result.
- *Nitidez local Real-ESRGAN* sharpens faces and upscales on your GPU for free.
  It is much faster on an NVIDIA card.
- *Aplicar por pasos* (Apply step by step) runs one AI pass per preset. It is slower and costs
  more, but can give cleaner results with several presets.
- *Calidad IA* `high` gives the best detail; `medium` / `low` are cheaper.

## Run from source

Requires Python 3.10+.

```bash
pip install -r requirements.txt
python mivisiomint.py
```

Real-ESRGAN is optional when running from source: unzip the
[official release](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0) into a
`realesrgan/` folder next to the script (the Windows build script does it for you).

## Build

| System | Command | Output |
|---|---|---|
| Windows | `powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1` | `%USERPROFILE%\JCM-Remove-Watermark-export\` |
| macOS (on a Mac) | `bash packaging/build_mac.sh` | `dist-mac/JCM Remove Watermark.app` |

The scripts download what they need (Real-ESRGAN, face model) and produce an app that does not
need Python. Run the app with `--selftest` to check the face detector and the GPU.

## Privacy

Your photos are sent only to the provider you choose (OpenAI or xAI) to be edited. Face
restoration, Real-ESRGAN and local fill run on your computer. No API key is included in this
repository or in the builds.

## Credits

- [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN) (BSD-3-Clause), ncnn-vulkan version.
- [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) (MIT), via OpenCV.
- Pillow, OpenCV, NumPy, Requests, PyInstaller.
- Example photo: [U.S. Department of Agriculture](https://commons.wikimedia.org/wiki/File:Mallory_mcdevitt1_-_Flickr_-_USDAgov.jpg)
  (public domain), with a sample watermark added for the demo.
