# photoshop-acr-mcp

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform: Windows](https://img.shields.io/badge/Platform-Windows%2010%2F11-blue.svg)](#requirements)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](pyproject.toml)
[![MCP: Stdio](https://img.shields.io/badge/MCP-16%20Tools-orange.svg)](#mcp-tools-16-core-primitives)

[English](README.md) | [简体中文](README_zh-CN.md)

**Lightweight Windows-native Model Context Protocol (MCP) Server & Reusable Agent Skill** bridging **universal multi-vendor RAW perception**, **lossless Adobe Camera Raw (ACR) XMP grading**, and **non-destructive Adobe Photoshop retouching** via Windows COM + ExtendScript ActionManager.

> Turn any multimodal AI agent (Antigravity, Claude Code, Claude Desktop, Cursor, Codex) into a restrained, non-destructive photo retoucher that looks at your photo, cleans distractions, grades RAW files losslessly, sculpts local light with advanced Photoshop masks, and verifies its own output against over-processing.

---

## Highlights

- **100% Non-Destructive by Design**:
  - Proprietary RAWs (`.CR3` incl. C-RAW, `.CR2`, `.ARW`, `.NEF`, `.RAF`, `.ORF`, `.RW2`, `.PEF`, etc.) are never modified—only sibling `.xmp` sidecars are written.
  - `.DNG` files write embedded XMP metadata with a one-time `.dng.orig.bak` backup.
  - All Photoshop operations use Smart Objects, non-destructive `delete_cropped_pixels=False` cropping, feathered Adjustment Layers, and locally masked repair layers.
- **Universal 3-Tier RAW Perception**:
  - `raw_inspect` decodes full EXIF, 1024px sRGB previews, and RGB/luminance histograms + clipping diagnostics via ExifTool -> LibRaw (`rawpy`) -> Photoshop/ACR headless fallback.
- **Full Lossless ACR / XMP Grading**:
  - Supports Camera Profiles/Looks, White Balance, Basic Tone, 8-channel HSL, RGB & per-channel `tone_curve`, 3-way `color_grading`, `camera_calibration`, `grain`, highlight-protected `vignette`, optics, and lossless crop.
- **Advanced Non-Destructive Photoshop Retouching & Proactive Masking**:
  - `crop_and_straighten`: Aspect-ratio, exact `bbox`, or center cropping + inscribed auto-straightening.
  - `cleanup_distractions`: Multi-region feathered Content-Aware Fill on a locally masked top repair layer.
  - `apply_local_adjustment`: Photoshop AI `Select Subject` / `Select Sky` (+ invert), **true 16-bit linear & radial gradients**, **halo-free Luminosity Masks** (`lights`/`lights_2`/`lights_3`/`darks`/`darks_2`/`midtones`), **native Color Range masks**, and **`combine_with` boolean composition** (`intersect`/`subtract`/`add`).
- **Security-Hardened Surface (16 Typed Tools)**:
  - No arbitrary ExtendScript runner is exposed; every Photoshop action is typed, bounded, and non-destructive.
- **Cross-Client Retoucher Skill Included (`skill/`)**:
  - Clean 5-step retouch SOP (`SKILL.md`) with proactive local masking rules, skin-tone protection, 4-point Anti-AI Check, and a customizable `taste_profile.example.json`.

---

## Architecture

```text
Multimodal AI Agent (Antigravity / Claude / Cursor / Codex)
        │  MCP (stdio JSON-RPC, 16 typed tools)
        ▼
photoshop-acr-mcp (Python 3.10+)
  ├── raw_inspector.py  ──▶ 3-tier RAW decode (ExifTool -> rawpy -> PS/ACR) + histograms
  ├── xmp_engine.py     ──▶ Lossless ACR crs: XMP sidecar / DNG metadata writer
  └── ps_bridge.py      ──▶ Windows COM + ActionManager (ACR open, crop, Content-Aware Fill,
                             AI/Gradient/Luminosity/ColorRange/Boolean masks, sRGB export)
        │
        ▼
Local Adobe Photoshop + Camera Raw (Windows)
```

---

## Requirements

- **OS**: Windows 10 / 11
- **Adobe Software**: Adobe Photoshop (CC 2022–2026 / Beta) + Adobe Camera Raw plugin
- **Python**: 3.10+ (`mcp`, `pywin32`, `pillow`, `numpy`, `lxml`; optional `rawpy`)
- **ExifTool** *(strongly recommended for fast multi-vendor RAW EXIF & embedded previews)*:
  ```powershell
  winget install OliverBetz.ExifTool
  ```
  Or point `PS_ACR_EXIFTOOL_PATH` to your local `exiftool.exe`.

---

## Installation

```powershell
git clone https://github.com/YY114514/photoshop-acr-mcp.git
cd photoshop-acr-mcp

python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -e .
# Optional LibRaw fallback:
# pip install -e ".[raw]"
```

---

## MCP Client Configuration

Copy [examples/mcp_config.example.json](examples/mcp_config.example.json) into your MCP client config (pointing `command` to your `.venv\Scripts\python.exe`):

```json
{
  "mcpServers": {
    "photoshop-acr": {
      "command": "C:\\path\\to\\photoshop-acr-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-u", "-B", "-m", "photoshop_acr_mcp.server"],
      "env": {
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

### Installing the Retoucher Skill (`skill/`)

Copy `skill/` into your agent's skills folder and initialize your personal taste profile:

```powershell
Copy-Item skill/taste_profile.example.json skill/taste_profile.json
```

---

## MCP Tools (16 Core Primitives)

| Category | Tool | Description |
| :--- | :--- | :--- |
| **Perception** | `ps_env_check` | Detect Photoshop, Camera Raw, ExifTool, and zombie background processes |
| | `raw_inspect` | Extract full EXIF, 1024px sRGB preview, RGB/luma histogram, and clipping diagnostics |
| **Lossless ACR/XMP** | `acr_list_profiles` | List installed Adobe Camera Raw profiles & Looks |
| | `acr_read_xmp` | Read `crs:` settings from `.xmp` sidecar or embedded `.dng` |
| | `acr_write_xmp` | Write flat keys or structured blocks (`tone_curve`, `color_grading`, `camera_calibration`, `grain`, `vignette`, `crop`) |
| | `acr_render_raw` | Update XMP (optional) and silently open/render RAW via ACR to 8-bit sRGB JPG/PNG/TIF/PSD |
| **Photoshop Non-Destructive** | `crop_and_straighten` | Non-destructive aspect-ratio / `bbox` / center crop & horizon straightening |
| | `cleanup_distractions` | Feathered Content-Aware Fill on a dedicated locally masked top repair layer |
| | `apply_local_adjustment` | AI Subject/Sky, 16-bit linear/radial gradients, Luminosity Masks, Color Range, and `combine_with` boolean composition |
| | `ps_open_document` | Silently open RAW (with XMP) or raster document in Photoshop |
| | `ps_apply_acr_smart_filter` | Route B: Smart Object ACR Filter for raster images |
| | `ps_add_adjustment_layer` | Add Adjustment Layer with optional feathered radial mask |
| **Export & QA** | `ps_export_preview` | Export active document as 8-bit sRGB preview or full-res JPG/PNG/TIF/PSD |
| | `ps_compare_before_after` | Side-by-side Before/After comparison JPEG + before/after histogram statistics |
| | `ps_get_document_info` | Inspect active document dimensions, bit depth, color profile, and layer stack |
| | `ps_close_document` | Close active document cleanly without touching the source RAW |

---

## Testing

```powershell
# 1. Offline unit tests + MCP stdio 16-tool handshake verification (no Photoshop needed)
python tests/test_offline_suite.py

# 2. Optional live Photoshop non-destructive JSX verification
python tests/test_live_photoshop.py
```

---

## License

[MIT](LICENSE)
