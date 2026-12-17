"""Adobe Camera Raw (ACR) XMP sidecar & DNG embedded XMP engine (crs: namespace)."""

from __future__ import annotations

import copy
import datetime
import json
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any

from lxml import etree

from .config import (
    ADOBE_PROFILES_DIR,
    ALL_RAW_EXTS,
    classify_image_format,
    find_exiftool,
)

NS_X = "adobe:ns:meta/"
NS_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
NS_CRS = "http://ns.adobe.com/camera-raw-settings/1.0/"
NS_XMP = "http://ns.adobe.com/xap/1.0/"
NS_PHOTOSHOP = "http://ns.adobe.com/photoshop/1.0/"
NS_XMPMM = "http://ns.adobe.com/xap/1.0/mm/"
NS_XML = "http://www.w3.org/XML/1998/namespace"

NSMAP = {
    "x": NS_X,
    "rdf": NS_RDF,
    "crs": NS_CRS,
    "xmp": NS_XMP,
    "photoshop": NS_PHOTOSHOP,
    "xmpMM": NS_XMPMM,
}

# Scalar ACR crs: parameters with (min, max, type_fmt) validation/formatting
# fmt: 'signed_float2' (+0.35), 'signed_int' (+20), 'int' (40), 'float1' (+1.0), 'str', 'bool_cap'
SCALAR_CRS_SCHEMA: dict[str, tuple[float | None, float | None, str]] = {
    # White balance
    "WhiteBalance": (None, None, "str"),
    "Temperature": (2000, 50000, "int"),
    "Tint": (-150, 150, "signed_int"),
    # Basic tone
    "Exposure2012": (-5.0, 5.0, "signed_float2"),
    "Contrast2012": (-100, 100, "signed_int"),
    "Highlights2012": (-100, 100, "signed_int"),
    "Shadows2012": (-100, 100, "signed_int"),
    "Whites2012": (-100, 100, "signed_int"),
    "Blacks2012": (-100, 100, "signed_int"),
    "Texture": (-100, 100, "signed_int"),
    "Clarity2012": (-100, 100, "signed_int"),
    "Dehaze": (-100, 100, "signed_int"),
    "Vibrance": (-100, 100, "signed_int"),
    "Saturation": (-100, 100, "signed_int"),
    # Parametric tone curve
    "ParametricShadows": (-100, 100, "signed_int"),
    "ParametricDarks": (-100, 100, "signed_int"),
    "ParametricLights": (-100, 100, "signed_int"),
    "ParametricHighlights": (-100, 100, "signed_int"),
    "ParametricShadowSplit": (10, 40, "int"),
    "ParametricMidtoneSplit": (30, 70, "int"),
    "ParametricHighlightSplit": (60, 90, "int"),
    # Detail / Sharpening / Noise Reduction
    "Sharpness": (0, 150, "int"),
    "SharpenRadius": (0.5, 3.0, "signed_float1"),
    "SharpenDetail": (0, 100, "int"),
    "SharpenEdgeMasking": (0, 100, "int"),
    "LuminanceSmoothing": (0, 100, "int"),
    "LuminanceNoiseReductionDetail": (0, 100, "int"),
    "LuminanceNoiseReductionContrast": (0, 100, "int"),
    "ColorNoiseReduction": (0, 100, "int"),
    "ColorNoiseReductionDetail": (0, 100, "int"),
    "ColorNoiseReductionSmoothness": (0, 100, "int"),
    # HSL - Hue
    "HueAdjustmentRed": (-100, 100, "signed_int"),
    "HueAdjustmentOrange": (-100, 100, "signed_int"),
    "HueAdjustmentYellow": (-100, 100, "signed_int"),
    "HueAdjustmentGreen": (-100, 100, "signed_int"),
    "HueAdjustmentAqua": (-100, 100, "signed_int"),
    "HueAdjustmentBlue": (-100, 100, "signed_int"),
    "HueAdjustmentPurple": (-100, 100, "signed_int"),
    "HueAdjustmentMagenta": (-100, 100, "signed_int"),
    # HSL - Saturation
    "SaturationAdjustmentRed": (-100, 100, "signed_int"),
    "SaturationAdjustmentOrange": (-100, 100, "signed_int"),
    "SaturationAdjustmentYellow": (-100, 100, "signed_int"),
    "SaturationAdjustmentGreen": (-100, 100, "signed_int"),
    "SaturationAdjustmentAqua": (-100, 100, "signed_int"),
    "SaturationAdjustmentBlue": (-100, 100, "signed_int"),
    "SaturationAdjustmentPurple": (-100, 100, "signed_int"),
    "SaturationAdjustmentMagenta": (-100, 100, "signed_int"),
    # HSL - Luminance
    "LuminanceAdjustmentRed": (-100, 100, "signed_int"),
    "LuminanceAdjustmentOrange": (-100, 100, "signed_int"),
    "LuminanceAdjustmentYellow": (-100, 100, "signed_int"),
    "LuminanceAdjustmentGreen": (-100, 100, "signed_int"),
    "LuminanceAdjustmentAqua": (-100, 100, "signed_int"),
    "LuminanceAdjustmentBlue": (-100, 100, "signed_int"),
    "LuminanceAdjustmentPurple": (-100, 100, "signed_int"),
    "LuminanceAdjustmentMagenta": (-100, 100, "signed_int"),
    # Color Grading (verified against ACR 17.5/18.0 XMP)
    "SplitToningShadowHue": (0, 360, "int"),
    "SplitToningShadowSaturation": (0, 100, "int"),
    "SplitToningHighlightHue": (0, 360, "int"),
    "SplitToningHighlightSaturation": (0, 100, "int"),
    "SplitToningBalance": (-100, 100, "signed_int"),
    "ColorGradeMidtoneHue": (0, 360, "int"),
    "ColorGradeMidtoneSat": (0, 100, "int"),
    "ColorGradeShadowLum": (-100, 100, "signed_int"),
    "ColorGradeMidtoneLum": (-100, 100, "signed_int"),
    "ColorGradeHighlightLum": (-100, 100, "signed_int"),
    "ColorGradeBlending": (0, 100, "int"),
    "ColorGradeGlobalHue": (0, 360, "int"),
    "ColorGradeGlobalSat": (0, 100, "int"),
    "ColorGradeGlobalLum": (-100, 100, "signed_int"),
    # Calibration
    "ShadowTint": (-100, 100, "signed_int"),
    "RedHue": (-100, 100, "signed_int"),
    "RedSaturation": (-100, 100, "signed_int"),
    "GreenHue": (-100, 100, "signed_int"),
    "GreenSaturation": (-100, 100, "signed_int"),
    "BlueHue": (-100, 100, "signed_int"),
    "BlueSaturation": (-100, 100, "signed_int"),
    # Effects
    "GrainAmount": (0, 100, "int"),
    "GrainSize": (0, 100, "int"),
    "GrainFrequency": (0, 100, "int"),
    "PostCropVignetteAmount": (-100, 100, "signed_int"),
    "PostCropVignetteMidpoint": (0, 100, "int"),
    "PostCropVignetteFeather": (0, 100, "int"),
    "PostCropVignetteRoundness": (-100, 100, "signed_int"),
    "PostCropVignetteStyle": (1, 3, "int"),
    "PostCropVignetteHighlightContrast": (0, 100, "int"),
    # Lossless XMP Crop & Geometry
    "HasCrop": (None, None, "bool_cap"),
    "CropTop": (0.0, 1.0, "float6"),
    "CropLeft": (0.0, 1.0, "float6"),
    "CropBottom": (0.0, 1.0, "float6"),
    "CropRight": (0.0, 1.0, "float6"),
    "CropAngle": (-45.0, 45.0, "float4"),
    "CropConstrainToWarp": (0, 1, "int"),
    "PerspectiveUpright": (0, 5, "int"),
    # Optics
    "AutoLateralCA": (0, 1, "int"),
    "LensProfileEnable": (0, 1, "int"),
    "LensManualDistortionAmount": (-100, 100, "signed_int"),
    "DefringePurpleAmount": (0, 20, "int"),
    "DefringeGreenAmount": (0, 20, "int"),
    # Monochrome / Gray Mixer
    "ConvertToGrayscale": (None, None, "bool_cap"),
    "GrayMixerRed": (-100, 100, "signed_int"),
    "GrayMixerOrange": (-100, 100, "signed_int"),
    "GrayMixerYellow": (-100, 100, "signed_int"),
    "GrayMixerGreen": (-100, 100, "signed_int"),
    "GrayMixerAqua": (-100, 100, "signed_int"),
    "GrayMixerBlue": (-100, 100, "signed_int"),
    "GrayMixerPurple": (-100, 100, "signed_int"),
    "GrayMixerMagenta": (-100, 100, "signed_int"),
    # Profile
    "CameraProfile": (None, None, "str"),
}

# Friendly aliases -> canonical ACR 18.0 XMP keys
FRIENDLY_ALIASES: dict[str, str] = {
    "Exposure": "Exposure2012",
    "Contrast": "Contrast2012",
    "Highlights": "Highlights2012",
    "Shadows": "Shadows2012",
    "Whites": "Whites2012",
    "Blacks": "Blacks2012",
    "Clarity": "Clarity2012",
    # Tone curve aliases
    "ToneCurve": "ToneCurvePV2012",
    "ToneCurveRGB": "ToneCurvePV2012",
    "ToneCurveRed": "ToneCurvePV2012Red",
    "ToneCurveGreen": "ToneCurvePV2012Green",
    "ToneCurveBlue": "ToneCurvePV2012Blue",
    # Color grading aliases
    "ColorGradeShadowHue": "SplitToningShadowHue",
    "ColorGradeShadowSat": "SplitToningShadowSaturation",
    "ColorGradeShadowSaturation": "SplitToningShadowSaturation",
    "ColorGradeHighlightHue": "SplitToningHighlightHue",
    "ColorGradeHighlightSat": "SplitToningHighlightSaturation",
    "ColorGradeHighlightSaturation": "SplitToningHighlightSaturation",
    "ColorGradeMidtoneSaturation": "ColorGradeMidtoneSat",
    "ColorGradeGlobalSaturation": "ColorGradeGlobalSat",
    "ColorGradeBalance": "SplitToningBalance",
    # Calibration aliases
    "CalibrationShadowTint": "ShadowTint",
    "CalibrationRedHue": "RedHue",
    "CalibrationRedSat": "RedSaturation",
    "CalibrationRedSaturation": "RedSaturation",
    "CalibrationGreenHue": "GreenHue",
    "CalibrationGreenSat": "GreenSaturation",
    "CalibrationGreenSaturation": "GreenSaturation",
    "CalibrationBlueHue": "BlueHue",
    "CalibrationBlueSat": "BlueSaturation",
    "CalibrationBlueSaturation": "BlueSaturation",
    # Effects aliases
    "Grain": "GrainAmount",
    "GrainRoughness": "GrainFrequency",
    "Vignette": "PostCropVignetteAmount",
    "VignetteAmount": "PostCropVignetteAmount",
    "VignetteMidpoint": "PostCropVignetteMidpoint",
    "VignetteFeather": "PostCropVignetteFeather",
    "VignetteRoundness": "PostCropVignetteRoundness",
    "VignetteStyle": "PostCropVignetteStyle",
    "VignetteHighlights": "PostCropVignetteHighlightContrast",
    "VignetteHighlightContrast": "PostCropVignetteHighlightContrast",
}

CURVE_TAGS = (
    "ToneCurvePV2012",
    "ToneCurvePV2012Red",
    "ToneCurvePV2012Green",
    "ToneCurvePV2012Blue",
)

# Logical style groups for series synchronization & section reporting
STYLE_GROUP_KEYS: dict[str, tuple[str, ...]] = {
    "profile_look": ("CameraProfile",),
    "wb_offset": ("WhiteBalance", "Temperature", "Tint"),
    "presence": ("Contrast2012", "Texture", "Clarity2012", "Dehaze", "Vibrance", "Saturation"),
    "tone_curve": (
        "ToneCurveName2012",
        "ToneCurvePV2012",
        "ToneCurvePV2012Red",
        "ToneCurvePV2012Green",
        "ToneCurvePV2012Blue",
        "ParametricShadows",
        "ParametricDarks",
        "ParametricLights",
        "ParametricHighlights",
        "ParametricShadowSplit",
        "ParametricMidtoneSplit",
        "ParametricHighlightSplit",
    ),
    "hsl": (
        "HueAdjustmentRed", "HueAdjustmentOrange", "HueAdjustmentYellow", "HueAdjustmentGreen",
        "HueAdjustmentAqua", "HueAdjustmentBlue", "HueAdjustmentPurple", "HueAdjustmentMagenta",
        "SaturationAdjustmentRed", "SaturationAdjustmentOrange", "SaturationAdjustmentYellow", "SaturationAdjustmentGreen",
        "SaturationAdjustmentAqua", "SaturationAdjustmentBlue", "SaturationAdjustmentPurple", "SaturationAdjustmentMagenta",
        "LuminanceAdjustmentRed", "LuminanceAdjustmentOrange", "LuminanceAdjustmentYellow", "LuminanceAdjustmentGreen",
        "LuminanceAdjustmentAqua", "LuminanceAdjustmentBlue", "LuminanceAdjustmentPurple", "LuminanceAdjustmentMagenta",
        "ConvertToGrayscale",
        "GrayMixerRed", "GrayMixerOrange", "GrayMixerYellow", "GrayMixerGreen",
        "GrayMixerAqua", "GrayMixerBlue", "GrayMixerPurple", "GrayMixerMagenta",
    ),
    "color_grading": (
        "SplitToningShadowHue", "SplitToningShadowSaturation",
        "SplitToningHighlightHue", "SplitToningHighlightSaturation",
        "SplitToningBalance",
        "ColorGradeMidtoneHue", "ColorGradeMidtoneSat",
        "ColorGradeShadowLum", "ColorGradeMidtoneLum", "ColorGradeHighlightLum",
        "ColorGradeBlending",
        "ColorGradeGlobalHue", "ColorGradeGlobalSat", "ColorGradeGlobalLum",
    ),
    "calibration": (
        "ShadowTint",
        "RedHue", "RedSaturation",
        "GreenHue", "GreenSaturation",
        "BlueHue", "BlueSaturation",
    ),
    "grain": ("GrainAmount", "GrainSize", "GrainFrequency"),
    "vignette": (
        "PostCropVignetteAmount", "PostCropVignetteMidpoint", "PostCropVignetteFeather",
        "PostCropVignetteRoundness", "PostCropVignetteStyle", "PostCropVignetteHighlightContrast",
    ),
    "detail_optics": (
        "Sharpness", "SharpenRadius", "SharpenDetail", "SharpenEdgeMasking",
        "LuminanceSmoothing", "LuminanceNoiseReductionDetail", "LuminanceNoiseReductionContrast",
        "ColorNoiseReduction", "ColorNoiseReductionDetail", "ColorNoiseReductionSmoothness",
        "AutoLateralCA", "LensProfileEnable", "DefringePurpleAmount", "DefringeGreenAmount",
    ),
}

DEFAULT_SYNC_GROUPS: tuple[str, ...] = (
    "profile_look",
    "wb_offset",
    "presence",
    "tone_curve",
    "hsl",
    "color_grading",
    "calibration",
    "grain",
    "vignette",
    "detail_optics",
)

# Per-photo exposure & crop keys that sync_series_style NEVER overwrites by default
PROTECTED_PER_PHOTO_KEYS: frozenset[str] = frozenset({
    "Exposure2012",
    "Highlights2012",
    "Shadows2012",
    "Whites2012",
    "Blacks2012",
    "HasCrop",
    "CropTop",
    "CropLeft",
    "CropBottom",
    "CropRight",
    "CropAngle",
    "CropConstrainToWarp",
    "CropConstrainToUnitSquare",
    "PerspectiveUpright",
})


def _format_crs_value(key: str, val: Any) -> str:
    if key not in SCALAR_CRS_SCHEMA:
        return str(val)
    vmin, vmax, fmt = SCALAR_CRS_SCHEMA[key]
    if fmt == "str":
        return str(val)
    if fmt == "bool_cap":
        if isinstance(val, bool):
            return "True" if val else "False"
        return "True" if str(val).strip().lower() in ("true", "1", "yes") else "False"

    num = float(val)
    if vmin is not None:
        num = max(vmin, num)
    if vmax is not None:
        num = min(vmax, num)

    if fmt == "signed_float2":
        if abs(num) < 1e-6:
            return "0.00"
        return f"{num:+.2f}"
    if fmt == "signed_float1":
        return f"{num:+.1f}"
    if fmt == "float4":
        return f"{num:.4f}"
    if fmt == "float6":
        return f"{num:.6f}"
    if fmt == "signed_int":
        iv = int(round(num))
        if iv == 0:
            return "0"
        return f"{iv:+d}"
    if fmt == "int":
        return str(int(round(num)))
    return str(val)


def _flatten_structured_params(params: dict[str, Any]) -> dict[str, Any]:
    """
    Expand optional structured v2.0 parameter blocks into flat canonical/alias keys.
    Supported structured blocks:
      - camera_calibration / calibration: {shadow_tint, red_hue, red_saturation, green_hue, green_saturation, blue_hue, blue_saturation}
      - color_grading: {shadows: {hue, sat, lum}, midtones: {hue, sat, lum}, highlights: {hue, sat, lum}, global: {hue, sat, lum}, blending, balance}
      - tone_curve: [[0,0], ...] or {rgb/master: [...], red: [...], green: [...], blue: [...]}
      - grain: {amount, size, frequency/roughness}
      - vignette / post_crop_vignette: {amount, midpoint, roundness, feather, style, highlights/highlight_contrast}
      - crop: {top, left, bottom, right, angle, has_crop}
    """
    flat: dict[str, Any] = {}
    for raw_k, raw_v in params.items():
        if raw_v is None:
            continue
        lk = raw_k.strip().lower()

        if lk in ("camera_calibration", "calibration") and isinstance(raw_v, dict):
            cal_map = {
                "shadow_tint": "ShadowTint", "shadowtint": "ShadowTint",
                "red_hue": "RedHue", "redhue": "RedHue",
                "red_sat": "RedSaturation", "red_saturation": "RedSaturation", "redsaturation": "RedSaturation",
                "green_hue": "GreenHue", "greenhue": "GreenHue",
                "green_sat": "GreenSaturation", "green_saturation": "GreenSaturation", "greensaturation": "GreenSaturation",
                "blue_hue": "BlueHue", "bluehue": "BlueHue",
                "blue_sat": "BlueSaturation", "blue_saturation": "BlueSaturation", "bluesaturation": "BlueSaturation",
            }
            for ck, cv in raw_v.items():
                if cv is None:
                    continue
                target = cal_map.get(ck.strip().lower(), ck)
                flat[target] = cv
            continue

        if lk == "color_grading" and isinstance(raw_v, dict):
            wheel_map = {
                "shadows": ("SplitToningShadowHue", "SplitToningShadowSaturation", "ColorGradeShadowLum"),
                "shadow": ("SplitToningShadowHue", "SplitToningShadowSaturation", "ColorGradeShadowLum"),
                "midtones": ("ColorGradeMidtoneHue", "ColorGradeMidtoneSat", "ColorGradeMidtoneLum"),
                "midtone": ("ColorGradeMidtoneHue", "ColorGradeMidtoneSat", "ColorGradeMidtoneLum"),
                "highlights": ("SplitToningHighlightHue", "SplitToningHighlightSaturation", "ColorGradeHighlightLum"),
                "highlight": ("SplitToningHighlightHue", "SplitToningHighlightSaturation", "ColorGradeHighlightLum"),
                "global": ("ColorGradeGlobalHue", "ColorGradeGlobalSat", "ColorGradeGlobalLum"),
            }
            for gk, gv in raw_v.items():
                if gv is None:
                    continue
                glk = gk.strip().lower()
                if glk in wheel_map and isinstance(gv, dict):
                    hue_k, sat_k, lum_k = wheel_map[glk]
                    for wk, wv in gv.items():
                        if wv is None:
                            continue
                        wlk = wk.strip().lower()
                        if wlk in ("hue", "h"):
                            flat[hue_k] = wv
                        elif wlk in ("sat", "saturation", "s"):
                            flat[sat_k] = wv
                        elif wlk in ("lum", "luminance", "l"):
                            flat[lum_k] = wv
                elif glk in ("blending", "colorgradeblending"):
                    flat["ColorGradeBlending"] = gv
                elif glk in ("balance", "colorgradebalance", "splittoningbalance"):
                    flat["SplitToningBalance"] = gv
                else:
                    flat[gk] = gv
            continue

        if lk in ("tone_curve", "tone_curves"):
            if isinstance(raw_v, list):
                flat["ToneCurvePV2012"] = raw_v
            elif isinstance(raw_v, dict):
                tc_map = {
                    "rgb": "ToneCurvePV2012",
                    "master": "ToneCurvePV2012",
                    "composite": "ToneCurvePV2012",
                    "luma": "ToneCurvePV2012",
                    "red": "ToneCurvePV2012Red",
                    "r": "ToneCurvePV2012Red",
                    "green": "ToneCurvePV2012Green",
                    "g": "ToneCurvePV2012Green",
                    "blue": "ToneCurvePV2012Blue",
                    "b": "ToneCurvePV2012Blue",
                }
                for tk, tv in raw_v.items():
                    if tv is None:
                        continue
                    flat[tc_map.get(tk.strip().lower(), tk)] = tv
            continue

        if lk == "grain" and isinstance(raw_v, dict):
            g_map = {
                "amount": "GrainAmount",
                "size": "GrainSize",
                "frequency": "GrainFrequency",
                "roughness": "GrainFrequency",
            }
            for gk, gv in raw_v.items():
                if gv is not None:
                    flat[g_map.get(gk.strip().lower(), gk)] = gv
            continue

        if lk in ("vignette", "post_crop_vignette") and isinstance(raw_v, dict):
            v_map = {
                "amount": "PostCropVignetteAmount",
                "midpoint": "PostCropVignetteMidpoint",
                "feather": "PostCropVignetteFeather",
                "roundness": "PostCropVignetteRoundness",
                "style": "PostCropVignetteStyle",
                "highlights": "PostCropVignetteHighlightContrast",
                "highlight_contrast": "PostCropVignetteHighlightContrast",
            }
            for vk, vv in raw_v.items():
                if vv is not None:
                    flat[v_map.get(vk.strip().lower(), vk)] = vv
            continue

        if lk == "crop" and isinstance(raw_v, dict):
            c_map = {
                "top": "CropTop",
                "left": "CropLeft",
                "bottom": "CropBottom",
                "right": "CropRight",
                "angle": "CropAngle",
                "has_crop": "HasCrop",
                "constrain_to_warp": "CropConstrainToWarp",
            }
            has_bounds = False
            for ck, cv in raw_v.items():
                if cv is not None:
                    mapped = c_map.get(ck.strip().lower(), ck)
                    flat[mapped] = cv
                    if mapped in ("CropTop", "CropLeft", "CropBottom", "CropRight"):
                        has_bounds = True
            if has_bounds and "HasCrop" not in flat:
                flat["HasCrop"] = True
            continue

        flat[raw_k] = raw_v
    return flat


def list_local_adobe_profiles() -> dict[str, str]:
    """Discover installed Adobe Raw & creative Look XMP profiles on this machine."""
    profiles: dict[str, str] = {}
    if not ADOBE_PROFILES_DIR.exists():
        return profiles
    for xmp_file in ADOBE_PROFILES_DIR.rglob("*.xmp"):
        profiles[xmp_file.stem] = str(xmp_file)
    return profiles


def _build_look_element_from_profile(profile_name: str, amount: float = 1.0) -> etree._Element | None:
    """Build exact ACR 18.0 <crs:Look> element by reading the local Adobe Profile .xmp definition."""
    profiles = list_local_adobe_profiles()
    # Case-insensitive match
    matched_path = None
    for name, fpath in profiles.items():
        if name.lower() == profile_name.strip().lower():
            matched_path = Path(fpath)
            profile_name = name
            break
    if not matched_path or not matched_path.exists():
        return None

    try:
        parser = etree.XMLParser(remove_blank_text=True, recover=True)
        tree = etree.parse(str(matched_path), parser)
        src_desc = tree.find(f".//{{{NS_RDF}}}Description")
        if src_desc is None:
            return None

        look_el = etree.Element(f"{{{NS_CRS}}}Look")
        look_desc = etree.SubElement(look_el, f"{{{NS_RDF}}}Description")
        look_desc.set(f"{{{NS_CRS}}}Name", profile_name)
        look_desc.set(f"{{{NS_CRS}}}Amount", f"{amount:g}")
        if src_desc.get(f"{{{NS_CRS}}}UUID"):
            look_desc.set(f"{{{NS_CRS}}}UUID", src_desc.get(f"{{{NS_CRS}}}UUID"))
        look_desc.set(f"{{{NS_CRS}}}SupportsAmount", (src_desc.get(f"{{{NS_CRS}}}SupportsAmount") or "False").lower())
        look_desc.set(f"{{{NS_CRS}}}SupportsMonochrome", (src_desc.get(f"{{{NS_CRS}}}SupportsMonochrome") or "False").lower())
        look_desc.set(f"{{{NS_CRS}}}SupportsOutputReferred", (src_desc.get(f"{{{NS_CRS}}}SupportsOutputReferred") or "False").lower())

        # Group
        grp = etree.SubElement(look_desc, f"{{{NS_CRS}}}Group")
        alt = etree.SubElement(grp, f"{{{NS_RDF}}}Alt")
        li = etree.SubElement(alt, f"{{{NS_RDF}}}li")
        li.set(f"{{{NS_XML}}}lang", "x-default")
        li.text = "Profiles"

        # Parameters
        params_el = etree.SubElement(look_desc, f"{{{NS_CRS}}}Parameters")
        p_desc = etree.SubElement(params_el, f"{{{NS_RDF}}}Description")
        p_desc.set(f"{{{NS_CRS}}}Version", "18.0")
        p_desc.set(f"{{{NS_CRS}}}ProcessVersion", "15.4")
        for attr in ("ConvertToGrayscale", "CameraProfile", "LookTable"):
            v = src_desc.get(f"{{{NS_CRS}}}{attr}")
            if v is not None:
                p_desc.set(f"{{{NS_CRS}}}{attr}", v)

        # Copy ToneCurvePV2012 inside the profile if present
        tc = src_desc.find(f"{{{NS_CRS}}}ToneCurvePV2012")
        if tc is not None:
            p_desc.append(etree.fromstring(etree.tostring(tc)))

        return look_el
    except Exception:
        return None


def _create_blank_xmp_tree(raw_ext: str) -> etree._ElementTree:
    root = etree.Element(f"{{{NS_X}}}xmpmeta", nsmap={"x": NS_X})
    root.set(f"{{{NS_X}}}xmptk", "Adobe XMP Core 7.0-c000 (photoshop-acr-mcp)")
    rdf = etree.SubElement(root, f"{{{NS_RDF}}}RDF", nsmap={"rdf": NS_RDF})
    desc = etree.SubElement(
        rdf,
        f"{{{NS_RDF}}}Description",
        nsmap={
            "xmp": NS_XMP,
            "photoshop": NS_PHOTOSHOP,
            "xmpMM": NS_XMPMM,
            "crs": NS_CRS,
        },
    )
    desc.set(f"{{{NS_RDF}}}about", "")
    desc.set(f"{{{NS_PHOTOSHOP}}}SidecarForExtension", raw_ext.lstrip(".").upper())
    desc.set(f"{{{NS_CRS}}}Version", "18.0")
    desc.set(f"{{{NS_CRS}}}ProcessVersion", "15.4")
    desc.set(f"{{{NS_CRS}}}WhiteBalance", "As Shot")
    desc.set(f"{{{NS_CRS}}}CameraProfile", "Adobe Standard")
    desc.set(f"{{{NS_CRS}}}ToneCurveName2012", "Linear")
    desc.set(f"{{{NS_CRS}}}HasSettings", "True")
    desc.set(f"{{{NS_CRS}}}AlreadyApplied", "False")
    return etree.ElementTree(root)


def _normalize_curve_points(points: list[Any]) -> list[str]:
    """Accept [[0,0], [128,135], [255,255]] or ['0, 0', '255, 255'] and return deduplicated sorted ACR strings."""
    by_x: dict[int, int] = {}
    for pt in points:
        if isinstance(pt, str):
            parts = [p.strip() for p in pt.split(",")]
            if len(parts) != 2:
                raise ValueError(f"Invalid tone curve point string: {pt}")
            x, y = int(round(float(parts[0]))), int(round(float(parts[1])))
        elif isinstance(pt, (list, tuple)) and len(pt) == 2:
            x, y = int(round(float(pt[0]))), int(round(float(pt[1])))
        else:
            raise ValueError(f"Invalid tone curve point: {pt}")
        x = max(0, min(255, x))
        y = max(0, min(255, y))
        by_x[x] = y
    parsed = sorted(by_x.items(), key=lambda t: t[0])
    if len(parsed) < 2:
        raise ValueError("Tone curve must contain at least 2 distinct X points")
    return [f"{x}, {y}" for x, y in parsed]


def _set_curve_element(desc: etree._Element, tag_name: str, points: list[Any]) -> None:
    qname = f"{{{NS_CRS}}}{tag_name}"
    existing = desc.find(qname)
    if existing is not None:
        desc.remove(existing)
    curve_el = etree.SubElement(desc, qname)
    seq = etree.SubElement(curve_el, f"{{{NS_RDF}}}Seq")
    for pt_str in _normalize_curve_points(points):
        li = etree.SubElement(seq, f"{{{NS_RDF}}}li")
        li.text = pt_str


def _summarize_applied_sections(
    applied_scalars: dict[str, str],
    applied_curves: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Group applied keys into logical ACR sections for clearer feedback."""
    sections: dict[str, list[str]] = {}
    for grp, keys in STYLE_GROUP_KEYS.items():
        hits = [k for k in keys if k in applied_scalars or k in applied_curves]
        if hits:
            sections[grp] = hits
    exposure_hits = [k for k in ("Exposure2012", "Highlights2012", "Shadows2012", "Whites2012", "Blacks2012") if k in applied_scalars]
    if exposure_hits:
        sections["exposure_tone"] = exposure_hits
    crop_hits = [k for k in ("HasCrop", "CropTop", "CropLeft", "CropBottom", "CropRight", "CropAngle") if k in applied_scalars]
    if crop_hits:
        sections["crop"] = crop_hits
    return sections


def read_xmp_settings(image_path: str | Path) -> dict[str, Any]:
    """Read current ACR crs: settings from sibling .xmp (proprietary RAW) or embedded XMP (DNG)."""
    path = Path(image_path).resolve()
    fmt = classify_image_format(path)

    if fmt == "dng":
        et = find_exiftool()
        if not et:
            raise FileNotFoundError("ExifTool required to read embedded XMP from DNG")
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".args", delete=False) as tf:
            tf.write(f"-charset\nfilename=utf8\n-j\n-s\n-XMP-crs:All\n{path}\n")
            argfile = tf.name
        try:
            proc = subprocess.run(
                [et, "-@", argfile],
                capture_output=True,
                timeout=25,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        finally:
            Path(argfile).unlink(missing_ok=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", errors="replace"))
        items = json.loads(proc.stdout.decode("utf-8", errors="replace"))
        data = items[0] if items else {}
        data.pop("SourceFile", None)
        return {"format_class": "dng", "source": str(path), "storage": "embedded_dng", "exists": bool(data), "settings": data}

    sidecar = path.with_suffix(".xmp")
    if not sidecar.exists():
        return {"format_class": fmt, "source": str(sidecar), "storage": "sidecar_xmp", "exists": False, "settings": {}}

    parser = etree.XMLParser(remove_blank_text=True, recover=True)
    tree = etree.parse(str(sidecar), parser)
    desc = tree.find(f".//{{{NS_RDF}}}Description")
    settings: dict[str, Any] = {}
    if desc is not None:
        for k, v in desc.attrib.items():
            if k.startswith(f"{{{NS_CRS}}}"):
                settings[k.split("}", 1)[1]] = v
        for cname in CURVE_TAGS:
            el = desc.find(f"{{{NS_CRS}}}{cname}")
            if el is not None:
                pts = [li.text for li in el.findall(f".//{{{NS_RDF}}}li") if li.text]
                settings[cname] = pts
        look = desc.find(f"{{{NS_CRS}}}Look/{{{NS_RDF}}}Description")
        if look is not None:
            settings["LookName"] = look.get(f"{{{NS_CRS}}}Name")
            settings["LookAmount"] = look.get(f"{{{NS_CRS}}}Amount")
    return {"format_class": fmt, "source": str(sidecar), "storage": "sidecar_xmp", "exists": True, "settings": settings}


def write_xmp_settings(
    image_path: str | Path,
    params: dict[str, Any],
    *,
    camera_profile: str | None = None,
    look_amount: float = 1.0,
    reset_existing: bool = False,
    backup_original: bool = True,
    look_element: etree._Element | None = None,
) -> dict[str, Any]:
    """
    Write or update Adobe Camera Raw (ACR) settings non-destructively.
    Supports both flat ACR crs: keys and v2.0 structured blocks (camera_calibration, color_grading,
    tone_curve, grain, vignette, crop).
    - Proprietary RAW (.cr3/.cr2/.arw/.nef/.raf/.orf/.rw2/.pef/...): writes sibling .xmp sidecar (never touches RAW!).
    - DNG (.dng): writes embedded XMP-crs metadata via ExifTool (creating a one-time .orig.bak backup when backup_original=True).
    """
    path = Path(image_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {path}")

    fmt = classify_image_format(path)
    if fmt == "raster":
        raise ValueError(
            f"'{path.name}' is a raster image ({path.suffix}), not a RAW file. "
            "Use Route B (apply_acr_smart_filter) or Photoshop adjustment layers instead."
        )

    # Expand structured v2.0 blocks and canonicalize keys via aliases
    expanded = _flatten_structured_params(params)
    canon_params: dict[str, Any] = {}
    curves: dict[str, list[Any]] = {}
    unknown_keys: list[str] = []
    for k, v in expanded.items():
        if v is None:
            continue
        ck = FRIENDLY_ALIASES.get(k, k)
        if ck in CURVE_TAGS:
            curves[ck] = v
        else:
            canon_params[ck] = v
            if ck not in SCALAR_CRS_SCHEMA and ck not in ("ToneCurveName2012",):
                unknown_keys.append(ck)

    # Critical ACR rule: if Temperature or Tint is explicitly provided and WhiteBalance isn't set,
    # force WhiteBalance="Custom" so ACR doesn't ignore Temperature/Tint!
    if ("Temperature" in canon_params or "Tint" in canon_params) and "WhiteBalance" not in canon_params:
        canon_params["WhiteBalance"] = "Custom"

    if fmt == "dng":
        res = _write_dng_embedded_xmp(
            path,
            canon_params,
            curves,
            camera_profile=camera_profile,
            reset_existing=reset_existing,
            backup_original=backup_original,
        )
        res["sections_applied"] = _summarize_applied_sections(res["applied_scalars"], res["applied_curves"])
        if unknown_keys:
            res["unknown_keys_warning"] = unknown_keys
        return res

    # Proprietary RAW -> sibling .xmp sidecar
    sidecar = path.with_suffix(".xmp")
    backup_path: Path | None = None
    if sidecar.exists() and backup_original:
        bak = path.with_suffix(".xmp.orig.bak")
        if not bak.exists():
            shutil.copy2(sidecar, bak)
            backup_path = bak

    if sidecar.exists() and not reset_existing:
        parser = etree.XMLParser(remove_blank_text=True, recover=True)
        tree = etree.parse(str(sidecar), parser)
        desc = tree.find(f".//{{{NS_RDF}}}Description")
        if desc is None:
            tree = _create_blank_xmp_tree(path.suffix)
            desc = tree.find(f".//{{{NS_RDF}}}Description")
    else:
        tree = _create_blank_xmp_tree(path.suffix)
        desc = tree.find(f".//{{{NS_RDF}}}Description")

    assert desc is not None

    # Update version/timestamp metadata so ACR always recognizes fresh edits
    now_iso = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    desc.set(f"{{{NS_XMP}}}MetadataDate", now_iso)
    desc.set(f"{{{NS_XMPMM}}}InstanceID", f"xmp.iid:{uuid.uuid4()}")
    desc.set(f"{{{NS_CRS}}}Version", "18.0")
    desc.set(f"{{{NS_CRS}}}ProcessVersion", "15.4")
    desc.set(f"{{{NS_CRS}}}HasSettings", "True")
    desc.set(f"{{{NS_CRS}}}AlreadyApplied", "False")

    # Handle CameraProfile / Look
    applied_profile = None
    profile_req = camera_profile or canon_params.pop("CameraProfile", None)
    if look_element is not None:
        old_look = desc.find(f"{{{NS_CRS}}}Look")
        if old_look is not None:
            desc.remove(old_look)
        desc.append(copy.deepcopy(look_element))
        look_desc = look_element.find(f"{{{NS_RDF}}}Description")
        look_name = look_desc.get(f"{{{NS_CRS}}}Name") if look_desc is not None else "ClonedLook"
        desc.set(f"{{{NS_CRS}}}CameraProfile", str(profile_req or "Adobe Standard"))
        applied_profile = f"Look:{look_name}"
    elif profile_req:
        look_el = _build_look_element_from_profile(str(profile_req), amount=look_amount)
        old_look = desc.find(f"{{{NS_CRS}}}Look")
        if old_look is not None:
            desc.remove(old_look)
        if look_el is not None:
            desc.set(f"{{{NS_CRS}}}CameraProfile", "Adobe Standard")
            desc.append(look_el)
            applied_profile = f"Look:{profile_req}"
        else:
            desc.set(f"{{{NS_CRS}}}CameraProfile", str(profile_req))
            applied_profile = f"CameraProfile:{profile_req}"

    # Apply scalar crs parameters
    applied_scalars: dict[str, str] = {}
    for k, v in canon_params.items():
        formatted = _format_crs_value(k, v)
        desc.set(f"{{{NS_CRS}}}{k}", formatted)
        applied_scalars[k] = formatted

    # Apply tone curves
    applied_curves: dict[str, list[str]] = {}
    if curves:
        desc.set(f"{{{NS_CRS}}}ToneCurveName2012", "Custom")
        for cname, pts in curves.items():
            norm_pts = _normalize_curve_points(pts)
            _set_curve_element(desc, cname, pts)
            applied_curves[cname] = norm_pts

    # Write cleanly with UTF-8
    xml_bytes = etree.tostring(tree, pretty_print=True, xml_declaration=False, encoding="utf-8")
    sidecar.write_bytes(xml_bytes)

    result: dict[str, Any] = {
        "status": "ok",
        "storage": "sidecar_xmp",
        "raw_file": str(path),
        "xmp_path": str(sidecar),
        "original_xmp_backup": str(backup_path) if backup_path else None,
        "applied_profile": applied_profile,
        "applied_scalars_count": len(applied_scalars),
        "applied_scalars": applied_scalars,
        "applied_curves": applied_curves,
        "sections_applied": _summarize_applied_sections(applied_scalars, applied_curves),
    }
    if unknown_keys:
        result["unknown_keys_warning"] = unknown_keys
    return result


def _write_dng_embedded_xmp(
    dng_path: Path,
    canon_params: dict[str, Any],
    curves: dict[str, list[Any]],
    *,
    camera_profile: str | None = None,
    reset_existing: bool = False,
    backup_original: bool = True,
) -> dict[str, Any]:
    """Write embedded XMP-crs tags directly into a DNG container using ExifTool."""
    et = find_exiftool()
    if not et:
        raise FileNotFoundError("ExifTool is required for embedded DNG XMP writing")

    backup_path: Path | None = None
    if backup_original:
        bak = dng_path.with_suffix(".dng.orig.bak")
        if not bak.exists():
            shutil.copy2(dng_path, bak)
            backup_path = bak

    arg_lines: list[str] = ["-charset", "filename=utf8", "-overwrite_original"]
    if reset_existing:
        arg_lines.append("-XMP-crs:All=")

    arg_lines.extend([
        "-XMP-crs:Version=18.0",
        "-XMP-crs:ProcessVersion=15.4",
        "-XMP-crs:HasSettings=True",
        "-XMP-crs:AlreadyApplied=False",
    ])

    applied_scalars: dict[str, str] = {}
    if camera_profile:
        arg_lines.append(f"-XMP-crs:CameraProfile={camera_profile}")
        applied_scalars["CameraProfile"] = camera_profile

    for k, v in canon_params.items():
        formatted = _format_crs_value(k, v)
        arg_lines.append(f"-XMP-crs:{k}={formatted}")
        applied_scalars[k] = formatted

    applied_curves: dict[str, list[str]] = {}
    if curves:
        arg_lines.append("-XMP-crs:ToneCurveName2012=Custom")
        for cname, pts in curves.items():
            norm_pts = _normalize_curve_points(pts)
            arg_lines.append(f"-XMP-crs:{cname}=")
            for p_str in norm_pts:
                arg_lines.append(f"-XMP-crs:{cname}+={p_str}")
            applied_curves[cname] = norm_pts

    arg_lines.append(str(dng_path))
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".args", delete=False) as tf:
        tf.write("\n".join(arg_lines) + "\n")
        argfile = tf.name
    try:
        proc = subprocess.run(
            [et, "-@", argfile],
            capture_output=True,
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    finally:
        Path(argfile).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"ExifTool DNG XMP write failed: {proc.stderr.decode('utf-8', errors='replace')}"
        )

    return {
        "status": "ok",
        "storage": "embedded_dng",
        "raw_file": str(dng_path),
        "original_dng_backup": str(backup_path) if backup_path else None,
        "applied_scalars_count": len(applied_scalars),
        "applied_scalars": applied_scalars,
        "applied_curves": applied_curves,
    }
