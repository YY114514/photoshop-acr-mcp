# Adobe Camera Raw (ACR 18.0 / ProcessVersion 15.4) XMP Parameter Dictionary

Aligned with `photoshop-acr-mcp` (`acr_write_xmp`, `acr_render_raw`).

---

## 1. Supported XMP `crs:` Parameters (Flat Keys + Structured Blocks)

### 1.1 Profile & White Balance
| Parameter | Range / Format | Notes |
| :--- | :--- | :--- |
| `camera_profile` (arg) | `"Adobe Color"`, `"Adobe Portrait"`, `"Adobe Landscape"`, `"Adobe Neutral"`, `"Adobe Vivid"`, `"Adobe Monochrome"`, `"Camera Standard"`, etc. | Modern Adobe profiles write `<crs:Look>`; camera matching profiles write `crs:CameraProfile` |
| `WhiteBalance` | `"As Shot"` / `"Custom"` / `"Auto"` / `"Daylight"` / `"Cloudy"` / `"Shade"` / `"Tungsten"` / `"Fluorescent"` / `"Flash"` | Automatically set to `"Custom"` whenever `Temperature` or `Tint` is passed |
| `Temperature` | `2000` – `50000` (K) | Lower = cooler/bluer, higher = warmer/yellower |
| `Tint` | `-150` – `+150` | Negative = green, positive = magenta |

### 1.2 Basic Tone & Presence (with Friendly Aliases)
| Canonical Key | Alias | Range | Notes |
| :--- | :--- | :--- | :--- |
| `Exposure2012` | `Exposure` | `-5.00` – `+5.00` | Global EV |
| `Contrast2012` | `Contrast` | `-100` – `+100` | Airy pastel: `-6..-16`; street: `+15..+30` |
| `Highlights2012` | `Highlights` | `-100` – `+100` | Highlight recovery (`-35..-80`) |
| `Shadows2012` | `Shadows` | `-100` – `+100` | Shadow lift (`+15..+65`) |
| `Whites2012` | `Whites` | `-100` – `+100` | White point |
| `Blacks2012` | `Blacks` | `-100` – `+100` | Black point |
| `Texture` | - | `-100` – `+100` | Fine micro-contrast |
| `Clarity2012` | `Clarity` | `-100` – `+100` | Midtone local contrast (avoid positive values on portraits) |
| `Dehaze` | - | `-100` – `+100` | Gentle `+4..+10` removes atmospheric haze cleanly |
| `Vibrance` | - | `-100` – `+100` | Smart saturation protecting skin tones |
| `Saturation` | - | `-100` – `+100` | Global saturation (keep restrained) |

### 1.3 Structured Parameter Blocks (`acr_write_xmp`)

```json
{
  "tone_curve": {
    "rgb": [[0, 10], [58, 54], [128, 132], [198, 202], [255, 248]],
    "red": [[0, 0], [128, 128], [255, 255]],
    "blue": [[0, 6], [128, 128], [255, 250]]
  },
  "color_grading": {
    "shadows": {"hue": 212, "sat": 10, "lum": -2},
    "midtones": {"hue": 42, "sat": 4, "lum": 2},
    "highlights": {"hue": 46, "sat": 8, "lum": 0},
    "blending": 68,
    "balance": 10
  },
  "camera_calibration": {
    "shadow_tint": 0,
    "red_hue": 4,
    "red_saturation": 4,
    "green_hue": 6,
    "green_saturation": -4,
    "blue_hue": -8,
    "blue_saturation": 6
  },
  "grain": {"amount": 12, "size": 24, "roughness": 48},
  "vignette": {"amount": -10, "midpoint": 50, "feather": 75, "roundness": 0, "style": 1, "highlights": 25}
}
```

### 1.4 HSL Mixer, Detail, Optics & Lossless Crop
- **HSL Channels**: `Red`, `Orange`, `Yellow`, `Green`, `Aqua`, `Blue`, `Purple`, `Magenta` with prefixes `HueAdjustment*`, `SaturationAdjustment*`, `LuminanceAdjustment*` (`-100..+100`).
- **Detail & Optics**: `Sharpness` (`0..150`), `SharpenRadius` (`0.5..3.0`), `SharpenDetail` (`0..100`), `SharpenEdgeMasking` (`0..100`), `LuminanceSmoothing` (`0..100`), `ColorNoiseReduction` (`0..100`), `LensProfileEnable` (`0/1`), `AutoLateralCA` (`0/1`), `DefringePurpleAmount` (`0..20`), `DefringeGreenAmount` (`0..20`).
- **Lossless XMP Crop**: `HasCrop` (`True`/`False`), `CropTop`/`CropLeft`/`CropBottom`/`CropRight` (`0.0..1.0`), `CropAngle` (`-45.0..+45.0`).

---

## 2. Aesthetic Restraint & Safety Guardrails

| Dimension | Safe Range | Risk If Exceeded |
| :--- | :--- | :--- |
| `HueAdjustmentOrange` (Portraits) | `-8 .. +8` | Muddy reddish or greenish-yellow skin |
| `HueAdjustmentRed` (Portraits) | `-10 .. +10` | Unnatural lip & cheek hues |
| `SaturationAdjustmentOrange` (Portraits) | `-12 .. +10` | Greasy orange or lifeless pale skin |
| `RedHue` Calibration (Portraits) | `-10 .. +12` | Global skin color breakdown |
| Local Sky/Background Darkening (PS Exposure) | `-0.3 .. -0.7 EV` (only if clipped) | HDR halos; skip if original sky `highlight_dead_255=0` and `p99<235` |
| Outdoor Blue/Green Saturation | `<= +18` | Purple/cyan-black sky or neon-green grass |
| Airy Sky Blue Protection | `HueAdjustmentBlue: -6..-3`, `BlueHue: -4..-2`, `ColorGradeShadowHue: 212..216` | Stacking strong negative blue hue + cyan shadows turns skies/water muddy teal-green |
