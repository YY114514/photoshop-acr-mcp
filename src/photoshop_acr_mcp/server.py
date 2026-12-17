"""FastMCP Stdio Server for Adobe Photoshop + Camera Raw (ACR) Single-Photo Retouching."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore

# Allow running both as `python -m photoshop_acr_mcp.server` and `python src/photoshop_acr_mcp/server.py`
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from photoshop_acr_mcp.ps_bridge import PhotoshopBridge, check_photoshop_health
    from photoshop_acr_mcp.raw_inspector import create_before_after_comparison, inspect_image
    from photoshop_acr_mcp.xmp_engine import (
        list_local_adobe_profiles,
        read_xmp_settings,
        write_xmp_settings,
    )
else:
    from .ps_bridge import PhotoshopBridge, check_photoshop_health
    from .raw_inspector import create_before_after_comparison, inspect_image
    from .xmp_engine import (
        list_local_adobe_profiles,
        read_xmp_settings,
        write_xmp_settings,
    )

mcp = _MCPServer("photoshop-acr")
_ps = PhotoshopBridge()


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _err(tool_name: str, exc: Exception) -> str:
    return _json({
        "status": "error",
        "tool": tool_name,
        "error_type": type(exc).__name__,
        "error": str(exc),
    })


@mcp.tool()
def ps_env_check(test_com: bool = False) -> str:
    """Detect local Photoshop installation, Camera Raw plugin version, ExifTool, and process/COM readiness."""
    health = check_photoshop_health()
    has_win = any(p.get("has_window") for p in health.get("processes", []))
    if health["status"] == "running" and (has_win or test_com):
        try:
            health["com_ping"] = _ps.ping()
        except Exception as exc:
            health["com_ping_error"] = str(exc)
    return _json(health)


@mcp.tool()
def raw_inspect(
    image_path: str,
    preview_output_path: str | None = None,
    max_long_edge: int = 1024,
    prefer_raw_decode: bool = False,
) -> str:
    """
    Universal multi-vendor RAW & image perception tool (.CR3 incl. C-RAW, .CR2, .ARW, .NEF, .RAF, .ORF, .RW2, .PEF, .DNG, JPG/PNG/TIFF).
    Extracts complete EXIF, decodes a 1024px sRGB preview via 3-tier fallback (ExifTool -> rawpy -> PS/ACR),
    and calculates RGB/luminance histogram + highlight/shadow clipping percentages + color-cast hints.
    """
    def _ps_fallback(src: str, dst: str, edge: int) -> None:
        _ps.render_raw_via_acr(src, dst, max_long_edge=edge, jpeg_quality=90, format="jpg", keep_open=False)

    res = inspect_image(
        image_path,
        preview_output_path=preview_output_path,
        max_long_edge=max_long_edge,
        prefer_raw_decode=prefer_raw_decode,
        ps_fallback_fn=_ps_fallback,
    )
    return _json(res)


@mcp.tool()
def acr_list_profiles(filter_keyword: str | None = None) -> str:
    """List installed Adobe Camera Raw profiles & Looks available on this machine."""
    profiles = list_local_adobe_profiles()
    names = sorted(profiles.keys())
    if filter_keyword:
        kw = filter_keyword.lower()
        names = [n for n in names if kw in n.lower()]
    return _json({
        "count": len(names),
        "profiles": names,
        "recommended_camera_profiles": [
            "Adobe Color",
            "Adobe Portrait",
            "Adobe Landscape",
            "Adobe Neutral",
            "Adobe Vivid",
            "Adobe Monochrome",
            "Adobe Standard",
            "Camera Standard",
            "Camera Portrait",
            "Camera Neutral",
            "Camera Faithful",
        ],
    })


@mcp.tool()
def acr_read_xmp(image_path: str) -> str:
    """Read current Adobe Camera Raw (crs:) XMP settings from sibling .xmp (proprietary RAW) or embedded XMP (.DNG)."""
    return _json(read_xmp_settings(image_path))


@mcp.tool()
def acr_write_xmp(
    image_path: str,
    params: dict[str, Any],
    camera_profile: str | None = None,
    look_amount: float = 1.0,
    reset_existing: bool = False,
) -> str:
    """
    Route A (Lossless XMP): Write or update Adobe Camera Raw settings for any RAW format.
    - Proprietary RAW (.CR3/.CR2/.ARW/.NEF/.RAF/...): writes sibling .xmp sidecar (never modifies RAW).
    - .DNG: writes embedded XMP-crs metadata via ExifTool (auto-backing up .dng.orig.bak once).
    Supports flat crs: keys AND structured blocks: tone_curve, color_grading, camera_calibration,
    grain, vignette, crop, HSL, and Detail/Optics.
    """
    try:
        res = write_xmp_settings(
            image_path,
            params,
            camera_profile=camera_profile,
            look_amount=look_amount,
            reset_existing=reset_existing,
            backup_original=True,
        )
        return _json(res)
    except Exception as exc:
        return _err("acr_write_xmp", exc)


@mcp.tool()
def acr_render_raw(
    raw_path: str,
    output_path: str,
    params: dict[str, Any] | None = None,
    camera_profile: str | None = None,
    reset_existing: bool = False,
    max_long_edge: int | None = 1280,
    jpeg_quality: int = 92,
    output_format: str = "jpg",
    keep_open_in_ps: bool = False,
    as_smart_object: bool = True,
) -> str:
    """
    End-to-end lossless Route A RAW grading & render:
    1) Optionally updates sibling .xmp (or embedded DNG XMP) with `params` and `camera_profile`.
    2) Silently opens RAW in local Photoshop via Camera Raw (`DialogModes.NO`) with XMP settings applied.
    3) Exports an 8-bit sRGB preview or full-res image (`max_long_edge=None` for full resolution).
    Set `keep_open_in_ps=True` if you plan to add local Photoshop adjustment layers/masks next.
    """
    xmp_res = None
    if params or camera_profile or reset_existing:
        xmp_res = write_xmp_settings(
            raw_path,
            params or {},
            camera_profile=camera_profile,
            reset_existing=reset_existing,
            backup_original=True,
        )
    render_res = _ps.render_raw_via_acr(
        raw_path,
        output_path,
        max_long_edge=max_long_edge,
        jpeg_quality=jpeg_quality,
        format=output_format,
        keep_open=keep_open_in_ps,
        as_smart_object=as_smart_object,
    )
    return _json({"status": "ok", "xmp": xmp_res, "render": render_res})


@mcp.tool()
def ps_open_document(image_path: str, as_smart_object: bool = True) -> str:
    """Silently open any RAW (loading its XMP via ACR) or raster image in Photoshop."""
    return _json(_ps.open_raw_with_xmp(image_path, as_smart_object=as_smart_object))


@mcp.tool()
def ps_apply_acr_smart_filter(params: dict[str, Any]) -> str:
    """
    Route B (Smart Filter): Convert active layer to a Smart Object and apply Adobe Camera Raw Filter
    non-destructively via ActionManager. Ideal for raster images or secondary localized ACR grading.
    """
    return _json(_ps.apply_acr_smart_filter(params))


@mcp.tool()
def ps_add_adjustment_layer(
    layer_type: str,
    name: str | None = None,
    opacity: float = 100.0,
    blend_mode: str = "NORMAL",
    params: dict[str, Any] | None = None,
    radial_mask: dict[str, Any] | None = None,
) -> str:
    """
    Add a non-destructive Photoshop Adjustment Layer ('curves' | 'exposure' | 'hue_saturation' |
    'color_balance' | 'solid_color' | 'brightness_contrast') with optional feathered radial mask.
    """
    try:
        return _json(
            _ps.add_adjustment_layer(
                layer_type,
                name=name,
                opacity=opacity,
                blend_mode=blend_mode,
                params=params,
                radial_mask=radial_mask,
            )
        )
    except Exception as exc:
        return _err("ps_add_adjustment_layer", exc)


@mcp.tool()
def crop_and_straighten(
    aspect_ratio: str | None = None,
    bbox: list[float] | None = None,
    center: list[float] | None = None,
    scale: float = 1.0,
    straighten_angle: float = 0.0,
    delete_cropped_pixels: bool = False,
) -> str:
    """
    Composition & geometry tool (non-destructive by default, delete_cropped_pixels=False):
    - aspect_ratio: target ratio such as '3:4', '4:3', '16:9', '1:1', '2:3', '4:5'
    - bbox: normalized crop box [x1, y1, x2, y2] in [0.0, 1.0]
    - center: normalized [cx, cy] focal center used with aspect_ratio and scale (0.1..1.0)
    - straighten_angle: horizon correction in degrees (-45..+45); automatically tightens crop inside rotated bounds
    """
    try:
        return _json(
            _ps.crop_and_straighten(
                aspect_ratio=aspect_ratio,
                bbox=bbox,
                center=center,
                scale=scale,
                straighten_angle=straighten_angle,
                delete_cropped_pixels=delete_cropped_pixels,
            )
        )
    except Exception as exc:
        return _err("crop_and_straighten", exc)


@mcp.tool()
def apply_local_adjustment(
    mask_target: str,
    adjustment_type: str,
    params: dict[str, Any] | None = None,
    mask_params: dict[str, Any] | None = None,
    combine_with: dict[str, Any] | None = None,
    invert_selection: bool = False,
    feather_px: float = 4.0,
    expand_px: float = 0.0,
    density: float = 100.0,
    opacity: float = 100.0,
    blend_mode: str = "NORMAL",
    name: str | None = None,
) -> str:
    """
    Non-destructive advanced Photoshop local lighting & masking tool:
    - mask_target:
      - AI selections: 'subject' | 'sky' | 'subject_inverted' ('background') | 'sky_inverted' ('foreground')
      - 16-bit smooth gradients: 'linear_gradient' (mask_params: {"start":[x1,y1], "end":[x2,y2]}) |
        'radial_gradient' (mask_params: {"center":[cx,cy], "edge":[ex,ey]})
      - Halo-free tonal masks: 'luminosity' (mask_params: {"zone": "lights"|"lights_2"|"lights_3"|"darks"|"darks_2"|"midtones"})
      - Selective color masks: 'color_range' (mask_params: {"rgb":[R,G,B], "fuzziness":45} OR {"preset":"reds"|"greens"|"blues"|...})
    - combine_with (optional boolean composition):
      {"mask_target": "...", "mask_params": {...}, "op": "intersect"|"subtract"|"add", "invert": false}
    - adjustment_type: 'curves' | 'exposure' | 'hue_saturation' | 'color_balance' | 'brightness_contrast'
    - feather_px: non-destructive layer mask feather; density: mask density (0..100%); expand_px: selection expand/contract.
    """
    try:
        return _json(
            _ps.apply_local_adjustment(
                mask_target=mask_target,
                adjustment_type=adjustment_type,
                params=params,
                mask_params=mask_params,
                combine_with=combine_with,
                invert_selection=invert_selection,
                feather_px=feather_px,
                expand_px=expand_px,
                density=density,
                opacity=opacity,
                blend_mode=blend_mode,
                name=name,
            )
        )
    except Exception as exc:
        return _err("apply_local_adjustment", exc)


@mcp.tool()
def cleanup_distractions(
    regions: list[Any],
    feather_px: float = 8.0,
    shape: str = "rect",
    color_adaptation: bool = True,
    layer_name: str = "AI_Cleanup_Distractions",
) -> str:
    """
    Non-destructive distraction & dust spot cleanup via Photoshop Content-Aware Fill:
    - regions: single normalized box [x1, y1, x2, y2] OR list of boxes [[x1, y1, x2, y2], ...] in [0.0, 1.0]
    - Always creates a dedicated locally masked top repair layer so the underlying RAW Smart Object stays untouched.
    """
    try:
        return _json(
            _ps.cleanup_distractions(
                regions=regions,
                feather_px=feather_px,
                shape=shape,
                color_adaptation=color_adaptation,
                layer_name=layer_name,
            )
        )
    except Exception as exc:
        return _err("cleanup_distractions", exc)


@mcp.tool()
def ps_export_preview(
    output_path: str,
    format: str = "jpg",
    max_long_edge: int | None = 1280,
    jpeg_quality: int = 92,
    close_after_export: bool = False,
) -> str:
    """Export the active Photoshop document as an 8-bit sRGB preview JPEG/PNG or full-res JPG/TIFF/PSD."""
    return _json(
        _ps.export_active_document(
            output_path,
            format=format,
            max_long_edge=max_long_edge,
            jpeg_quality=jpeg_quality,
            convert_to_srgb=True,
            close_after_export=close_after_export,
        )
    )


@mcp.tool()
def ps_compare_before_after(
    before_image_path: str,
    after_image_path: str,
    output_path: str,
    before_label: str = "BEFORE (Original)",
    after_label: str = "AFTER (Graded)",
) -> str:
    """Create a side-by-side Before/After comparison JPEG plus before/after RGB histogram statistics for visual QA."""
    return _json(
        create_before_after_comparison(
            before_image_path,
            after_image_path,
            output_path,
            labels=(before_label, after_label),
        )
    )


@mcp.tool()
def ps_get_document_info() -> str:
    """Inspect active Photoshop document size, bit depth, color profile, and layer stack."""
    return _json(_ps.get_document_info())


@mcp.tool()
def ps_close_document() -> str:
    """Close active Photoshop document without modifying the original RAW file."""
    return _json(_ps.close_active_document())


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
