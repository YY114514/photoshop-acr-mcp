---
name: "photoshop-acr-retoucher"
description: "Autonomous non-destructive single-photo retoucher workflow for Adobe Photoshop + Camera Raw (ACR) MCP: personal taste memory, 5-step retouch SOP, lossless XMP grading, non-destructive cropping & distraction cleanup, proactive Photoshop advanced masking (AI Subject/Sky, 16-bit gradients, luminosity masks, Color Range, boolean ops), and Anti-AI self-check."
---

# Photoshop + Camera Raw (ACR) Retoucher Workflow

Compatible with any multimodal MCP client (Antigravity, Claude Code, Claude Desktop, Cursor, Codex) connected to the `photoshop-acr` MCP server (16 core tools).

## 0. Mandatory Pre-Flight Checks

1. **Load Taste Profile**: Read `taste_profile.json` in the skill directory (falling back to `taste_profile.example.json` if not initialized) as your default aesthetic baseline.
2. **Non-Destructive Red Lines**:
   - **Never modify, overwrite, or rename original RAW files** (`.CR3`/`.CR2`/`.ARW`/`.NEF`/`.RAF` write sibling `.xmp` sidecars; `.DNG` writes embedded XMP with a one-time `.dng.orig.bak` backup).
   - **All Photoshop edits remain non-destructive** (`crop_and_straighten` uses `delete_cropped_pixels=False`; `cleanup_distractions` creates a locally masked top repair layer; `apply_local_adjustment` creates feathered Adjustment Layers).
   - **Export outputs into a dedicated output folder**; never overwrite source files.

---

## 1. MCP Tool Reference (16 Tools, Server: `photoshop-acr`)

| Stage | Tools | Responsibility |
| :--- | :--- | :--- |
| Perception | `ps_env_check` / `raw_inspect` | Verify Photoshop/ACR/ExifTool readiness; 3-tier universal RAW decode with EXIF, 1024px preview & RGB/luma histogram |
| Composition & Cleanup | `crop_and_straighten` / `cleanup_distractions` | Non-destructive aspect-ratio/`bbox`/center crop + horizon straightening; feathered Content-Aware Fill on top repair layer |
| Global ACR / XMP | `acr_list_profiles` / `acr_read_xmp` / `acr_write_xmp` / `acr_render_raw` | Lossless XMP read/write (`tone_curve`, `color_grading`, `camera_calibration`, `grain`, `vignette`, HSL, optics, crop) & silent ACR render |
| Advanced PS Masks | `apply_local_adjustment` | AI `subject`/`sky` (+ invert), **16-bit linear/radial gradients**, **halo-free luminosity masks (`lights/darks/midtones`)**, **Color Range masks**, and **`combine_with` boolean ops** (`intersect`/`subtract`/`add`) |
| Raster / Extras | `ps_open_document` / `ps_apply_acr_smart_filter` / `ps_add_adjustment_layer` | Route B Smart Filter ACR for raster images; radial-masked adjustment layers |
| Export & QA | `ps_export_preview` / `ps_compare_before_after` / `ps_get_document_info` / `ps_close_document` | 8-bit sRGB export (`jpg`/`png`/`tif`/`psd`), Before/After split view + histogram diff, clean document close |

---

## 2. Mandatory 5-Step Retouching SOP

### Step 1: Aesthetic Diagnosis (Look Before Touching)
1. Call `raw_inspect(image_path=...)` and visually inspect the 1024px preview.
2. Output a concise **3-sentence diagnosis**:
   - **Subject & Mood**: Core subject and target mood aligned with `taste_profile.json`.
   - **Composition & Clutter**: Horizon tilt, framing balance, or distracting edge objects/dust.
   - **Light & Color Pain Points**: Highlight/shadow clipping, WB cast, flat contrast, or color distractions.

### Step 2: Subtraction & Composition (Skeleton Before Color)
- If Step 1 identifies tilt, loose framing, or edge distractions:
  - Open in Photoshop (`keep_open_in_ps=True`) and run `crop_and_straighten` (`delete_cropped_pixels=False`).
  - **Single-Edge Anti-Clip Rule**: When trimming single-side clutter (edge pole, stray object), prefer an explicit aspect-preserving `bbox=[x1, y1, x2, y2]` and verify `crop_box_px` so the opposite edge of the subject is never sliced.
  - Run `cleanup_distractions` with normalized boxes `[[x1,y1,x2,y2], ...]` and `feather_px: 6~12`.
- Skip cropping/cleanup if framing is already clean and level.

### Step 3: Global Tone & Color (Lossless ACR / XMP)
- **RAW -> Route A** (`acr_write_xmp` + `acr_render_raw`); **Raster -> Route B** (`ps_open_document` + `ps_apply_acr_smart_filter`).
- Follow **Correction -> Stylization** order (full key dictionary in [references/acr_xmp_dictionary.md](./references/acr_xmp_dictionary.md)):
  1. `camera_profile` -> White Balance (`Temperature`/`Tint`, auto-setting `WhiteBalance="Custom"`) -> Exposure/Highlights/Shadows/Whites/Blacks.
  2. `tone_curve` (smooth highlight roll-off `[255, 246~250]` + gentle shadow lift `[0, 8~14]`), `color_grading` (restrained sat `4~16`), `camera_calibration`, restrained `grain` & `vignette`.
- **Mandatory Skin-Tone Protection (whenever people appear)**:
  - Lock `HueAdjustmentOrange` to `[-8, +8]`, `HueAdjustmentRed` to `[-10, +10]`, `SaturationAdjustmentOrange` to `[-12, +10]`, and calibration `RedHue` to `[-10, +12]`. Brighten skin via `LuminanceAdjustmentOrange (+5 ~ +18)`.

### Step 4: Proactive Local Masking & Light Sculpting (Autonomous)
- **Proactive Masking Rule**: Never rely solely on global sliders or wait for the user to ask for masks. Automatically apply `apply_local_adjustment` whenever subject/background separation, sky transitions, highlight taming, or color isolation improves depth:
  - **Subject emphasis**: `subject` + gentle `curves` or `exposure` (`+0.15 ~ +0.35 EV`), `feather_px: 4~15`, `opacity: 40~80`.
  - **Landscapes / Skies**: `sky` combined with `linear_gradient` (`combine_with: {"mask_target": "linear_gradient", "op": "intersect"}`) to protect skylines/trees with seamless gradient falloff.
  - **High-Contrast / Bright Petals or Feathers**: `luminosity` (`lights_2` / `darks_2` / `midtones`) or `subject ∩ luminosity(lights_2)` for 100% halo-free tonal control.
  - **Targeted Color Control**: `color_range` (`rgb` + `fuzziness` or preset) to adjust distracting color casts without affecting the subject.
- **Hard Guardrails**:
  - Keep background/sky darkening strictly within **`-0.3 ~ -0.7 EV`** with smooth feathering (`feather_px: 8~30`) and optional `expand_px: -1 ~ -2`.
  - **Unclipped Sky Rule**: If the original sky has zero highlight clipping (`highlight_dead_255 == 0%` and `p99 < 235`), do not mechanically darken the sky.

### Step 5: Anti-AI Restraint Self-Check (Up to 2 Iterations)
1. Call `ps_compare_before_after` and visually inspect the side-by-side comparison.
2. Audit all 4 checkpoints:
   - **[1] Tonal Integrity**: No clipped white bands (`highlight_dead_255`) or dead black crushes (`shadow_dead_0`).
   - **[2] Color Restraint**: No oversaturated blue/purple/cyan-black skies or neon-green foliage.
   - **[3] Mask Cleanliness**: Zero bright/dark halos along subject silhouettes, tree tops, or skylines.
   - **[4] Natural Look (Pull-Back Rule)**: If anything looks over-processed or artificial, pull back adjustment intensity by **20%–30%** and re-verify visually.
3. Export full-resolution 8-bit sRGB final (`ps_export_preview` with `max_long_edge=null`) and call `ps_close_document`.

---

## 3. Evolving the Taste Profile

Whenever the user gives concrete aesthetic feedback after reviewing outputs, apply the refinement, update `taste_profile.json` (`global_preferences` / `scene_presets` / `avoid_list` + append to `feedback_history`), and briefly confirm the preference is saved.
