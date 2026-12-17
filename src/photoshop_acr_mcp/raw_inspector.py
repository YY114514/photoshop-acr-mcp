"""Multi-tier universal RAW & image perception engine (ExifTool -> rawpy -> Photoshop/ACR fallback)."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from .config import (
    ALL_RAW_EXTS,
    classify_image_format,
    default_work_dir,
    find_exiftool,
)

# Important EXIF fields to normalize for camera/exposure/scene diagnosis
_EXIF_KEYS = [
    ("Make", ["EXIF:Make", "Make"]),
    ("Model", ["EXIF:Model", "Model"]),
    ("LensModel", ["EXIF:LensModel", "Composite:LensID", "MakerNotes:LensType", "XMP:Lens", "LensModel", "LensID"]),
    ("FocalLength", ["EXIF:FocalLength", "FocalLength"]),
    ("FocalLengthIn35mm", ["EXIF:FocalLengthIn35mmFormat", "Composite:FocalLength35efl"]),
    ("FNumber", ["EXIF:FNumber", "Composite:Aperture", "FNumber"]),
    ("ExposureTime", ["EXIF:ExposureTime", "Composite:ShutterSpeed", "ExposureTime"]),
    ("ISO", ["EXIF:ISO", "MakerNotes:BaseISO", "ISO"]),
    ("ExposureCompensation", ["EXIF:ExposureCompensation", "ExposureCompensation"]),
    ("WhiteBalance", ["EXIF:WhiteBalance", "MakerNotes:WhiteBalance", "WhiteBalance"]),
    ("ColorTemperature", ["MakerNotes:ColorTemperature", "EXIF:ColorTemperature", "ColorTemperature"]),
    ("MeteringMode", ["EXIF:MeteringMode", "MeteringMode"]),
    ("ExposureProgram", ["EXIF:ExposureProgram", "ExposureProgram"]),
    ("PictureStyle", ["MakerNotes:PictureStyle", "MakerNotes:FilmMode", "MakerNotes:CreativeStyle"]),
    ("HighlightTonePriority", ["MakerNotes:HighlightTonePriority"]),
    ("ColorSpace", ["EXIF:ColorSpace", "MakerNotes:ColorSpace", "ColorSpace"]),
    ("Compression", ["EXIF:Compression", "MakerNotes:Quality", "MakerNotes:CanonFileType"]),
    ("ImageWidth", ["EXIF:ImageWidth", "File:ImageWidth", "Composite:ImageSize"]),
    ("ImageHeight", ["EXIF:ImageHeight", "File:ImageHeight"]),
    ("DateTimeOriginal", ["EXIF:DateTimeOriginal", "CreateDate"]),
    ("Orientation", ["EXIF:Orientation", "Orientation"]),
    ("FileType", ["File:FileType", "FileType"]),
    ("MIMEType", ["File:MIMEType", "MIMEType"]),
]


def _run_exiftool(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    et = find_exiftool()
    if not et:
        raise FileNotFoundError("ExifTool not found (bundled or PATH)")
    # Use UTF-8 argfile (-@) so Windows Perl/ExifTool handles Chinese/Unicode paths cleanly
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".args", delete=False) as tf:
        tf.write("-charset\nfilename=utf8\n")
        for a in args:
            tf.write(f"{a}\n")
        argfile = tf.name
    try:
        return subprocess.run(
            [et, "-@", argfile],
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    finally:
        Path(argfile).unlink(missing_ok=True)


def extract_exif(image_path: str | Path) -> dict[str, Any]:
    """Extract normalized EXIF metadata across Canon CR3/CR2, Sony ARW, Nikon NEF, Fuji RAF, DNG, etc."""
    path = Path(image_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {path}")

    info: dict[str, Any] = {
        "file_path": str(path),
        "file_name": path.name,
        "extension": path.suffix.lower(),
        "format_class": classify_image_format(path),
        "file_size_mb": round(path.stat().st_size / (1024 * 1024), 2),
        "exif_engine": None,
        "camera": {},
        "shooting": {},
        "raw_tags_sample": {},
    }

    # Tier 1: ExifTool
    et = find_exiftool()
    if et:
        try:
            proc = _run_exiftool(["-j", "-G", "-s", str(path)], timeout=25)
            if proc.returncode == 0 and proc.stdout:
                data_list = json.loads(proc.stdout.decode("utf-8", errors="replace"))
                if data_list and isinstance(data_list, list):
                    raw_tags: dict[str, Any] = data_list[0]
                    info["exif_engine"] = "exiftool"
                    norm: dict[str, Any] = {}
                    for out_key, candidates in _EXIF_KEYS:
                        for c in candidates:
                            if c in raw_tags and raw_tags[c] not in (None, "", "Unknown"):
                                norm[out_key] = raw_tags[c]
                                break

                    # Detect Canon C-RAW specifically when present
                    if path.suffix.lower() == ".cr3":
                        for k, v in raw_tags.items():
                            if "craw" in str(v).lower() or "c-raw" in str(v).lower():
                                norm["CanonRawSubformat"] = str(v)
                                break

                    info["camera"] = {
                        "make": norm.get("Make"),
                        "model": norm.get("Model"),
                        "lens": norm.get("LensModel"),
                        "file_type": norm.get("FileType"),
                        "compression_or_quality": norm.get("Compression"),
                        "canon_subformat": norm.get("CanonRawSubformat"),
                        "picture_style_or_film_sim": norm.get("PictureStyle"),
                        "color_space": norm.get("ColorSpace"),
                        "dimensions": f"{norm.get('ImageWidth', '?')}x{norm.get('ImageHeight', '?')}",
                    }
                    info["shooting"] = {
                        "focal_length": norm.get("FocalLength"),
                        "focal_length_35mm": norm.get("FocalLengthIn35mm"),
                        "aperture_f": norm.get("FNumber"),
                        "shutter_speed": norm.get("ExposureTime"),
                        "iso": norm.get("ISO"),
                        "exposure_bias": norm.get("ExposureCompensation"),
                        "white_balance_mode": norm.get("WhiteBalance"),
                        "color_temperature_k": norm.get("ColorTemperature"),
                        "metering_mode": norm.get("MeteringMode"),
                        "exposure_program": norm.get("ExposureProgram"),
                        "highlight_tone_priority": norm.get("HighlightTonePriority"),
                        "date_time_original": norm.get("DateTimeOriginal"),
                        "orientation": norm.get("Orientation"),
                    }
                    # Keep any existing XMP-crs tags as summary if embedded (e.g. DNG)
                    crs_embedded = {k: v for k, v in raw_tags.items() if k.startswith("XMP:crs") or "Exposure2012" in k}
                    if crs_embedded:
                        info["embedded_crs_count"] = len(crs_embedded)
                    return info
        except Exception as exc:
            info["exiftool_error"] = str(exc)

    # Tier 2: Pillow fallback for standard raster images
    try:
        with Image.open(path) as img:
            info["exif_engine"] = "pillow"
            info["camera"] = {"dimensions": f"{img.width}x{img.height}", "mode": img.mode}
    except Exception as exc:
        info["pillow_error"] = str(exc)

    return info


def _extract_exiftool_preview(image_path: Path, min_long_edge: int = 600) -> tuple[Image.Image | None, str]:
    """Extract the largest embedded JPEG preview from a RAW file using ExifTool."""
    if not find_exiftool():
        return None, "exiftool_unavailable"

    # Try PreviewImage first (usually 1620px-full res on Canon CR3/Nikon/Sony/Fuji), then JpgFromRaw, then OtherImage
    for tag in ("-PreviewImage", "-JpgFromRaw", "-OtherImage"):
        try:
            proc = _run_exiftool(["-b", tag, str(image_path)], timeout=25)
            if proc.returncode == 0 and proc.stdout and len(proc.stdout) > 8192:
                with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tf:
                    tf.write(proc.stdout)
                    tmp_path = Path(tf.name)
                try:
                    with Image.open(tmp_path) as im:
                        im.load()
                        # Check orientation from parent RAW via ExifTool if embedded preview lacks orientation
                        img = ImageOps.exif_transpose(im).convert("RGB")
                    if max(img.size) >= min_long_edge:
                        return img, f"exiftool:{tag.lstrip('-')}"
                finally:
                    tmp_path.unlink(missing_ok=True)
        except Exception:
            continue
    return None, "no_large_embedded_preview"


def _apply_raw_orientation(img: Image.Image, orientation_str: Any) -> Image.Image:
    """Apply orientation from RAW EXIF when embedded preview lacks an EXIF Orientation tag."""
    if not orientation_str:
        return img
    s = str(orientation_str).lower()
    if "rotate 90 cw" in s or s == "6":
        return img.rotate(-90, expand=True)
    if "rotate 270 cw" in s or "rotate 90 ccw" in s or s == "8":
        return img.rotate(90, expand=True)
    if "rotate 180" in s or s == "3":
        return img.rotate(180, expand=True)
    return img


def _decode_rawpy_preview(image_path: Path, half_size: bool = True) -> tuple[Image.Image | None, str]:
    """Decode universal RAW using LibRaw (rawpy) with camera white balance and linear preservation."""
    try:
        import rawpy  # type: ignore
    except ImportError:
        return None, "rawpy_not_installed"

    try:
        with rawpy.imread(str(image_path)) as raw:
            rgb = raw.postprocess(
                use_camera_wb=True,
                no_auto_bright=True,
                half_size=half_size,
                output_bps=8,
                output_color=rawpy.ColorSpace.sRGB,
                demosaic_algorithm=rawpy.DemosaicAlgorithm.AHD,
            )
            img = Image.fromarray(rgb, mode="RGB")
            return img, "rawpy:libraw"
    except Exception as exc:
        return None, f"rawpy_error:{exc}"


def compute_histogram_stats(img: Image.Image) -> dict[str, Any]:
    """Compute RGB & luminance histogram, clipping percentages, dynamic range, and color cast metrics."""
    rgb = img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    # Rec.709 luminance
    luma = (0.2126 * r + 0.7152 * g + 0.0722 * b).astype(np.float32)

    total_px = float(luma.size)
    p1, p5, p25, p50, p75, p95, p99 = [float(x) for x in np.percentile(luma, [1, 5, 25, 50, 75, 95, 99])]

    # Clipping ratios (%)
    hi_clip_luma_pct = float(np.sum(luma >= 252.0) / total_px * 100.0)
    hi_dead_luma_pct = float(np.sum(luma >= 254.5) / total_px * 100.0)
    sh_clip_luma_pct = float(np.sum(luma <= 3.0) / total_px * 100.0)
    sh_dead_luma_pct = float(np.sum(luma <= 0.5) / total_px * 100.0)

    r_hi = float(np.sum(r >= 253) / total_px * 100.0)
    g_hi = float(np.sum(g >= 253) / total_px * 100.0)
    b_hi = float(np.sum(b >= 253) / total_px * 100.0)
    r_lo = float(np.sum(r <= 2) / total_px * 100.0)
    g_lo = float(np.sum(g <= 2) / total_px * 100.0)
    b_lo = float(np.sum(b <= 2) / total_px * 100.0)

    mean_r, mean_g, mean_b = float(r.mean()), float(g.mean()), float(b.mean())
    mean_luma = float(luma.mean())
    std_luma = float(luma.std())

    # 16-bin luminance distribution (%)
    hist_16, _ = np.histogram(luma, bins=16, range=(0, 256))
    hist_16_pct = [round(float(x) / total_px * 100.0, 2) for x in hist_16]

    # Exposure & cast heuristics
    exposure_hints: list[str] = []
    if mean_luma < 65:
        exposure_hints.append("overall_dark_or_underexposed")
    elif mean_luma > 190:
        exposure_hints.append("overall_bright_or_high_key")
    else:
        exposure_hints.append("balanced_midtone_average")

    if hi_clip_luma_pct > 2.5 or max(r_hi, g_hi, b_hi) > 5.0:
        exposure_hints.append("highlight_clipping_detected")
    if sh_clip_luma_pct > 5.0:
        exposure_hints.append("deep_shadow_clipping_detected")
    if std_luma < 38:
        exposure_hints.append("low_contrast_flat")
    elif std_luma > 75:
        exposure_hints.append("high_contrast_hard_light")

    # White balance cast hint
    rb_diff = mean_r - mean_b
    gm_diff = mean_g - 0.5 * (mean_r + mean_b)
    cast_hints: list[str] = []
    if rb_diff > 14:
        cast_hints.append("warm_yellow_red_bias")
    elif rb_diff < -14:
        cast_hints.append("cool_blue_bias")
    if gm_diff > 8:
        cast_hints.append("green_tint_bias")
    elif gm_diff < -8:
        cast_hints.append("magenta_tint_bias")
    if not cast_hints:
        cast_hints.append("near_neutral_balance")

    return {
        "image_size_analyzed": {"width": rgb.width, "height": rgb.height},
        "luminance": {
            "mean": round(mean_luma, 2),
            "std": round(std_luma, 2),
            "percentiles": {
                "p1": round(p1, 1),
                "p5": round(p5, 1),
                "p25": round(p25, 1),
                "p50": round(p50, 1),
                "p75": round(p75, 1),
                "p95": round(p95, 1),
                "p99": round(p99, 1),
            },
            "hist_16_bins_pct": hist_16_pct,
        },
        "rgb_means": {
            "r": round(mean_r, 2),
            "g": round(mean_g, 2),
            "b": round(mean_b, 2),
            "r_minus_b": round(rb_diff, 2),
            "g_minus_rb_avg": round(gm_diff, 2),
        },
        "clipping_pct": {
            "highlight_luma_ge252": round(hi_clip_luma_pct, 3),
            "highlight_dead_255": round(hi_dead_luma_pct, 3),
            "shadow_luma_le3": round(sh_clip_luma_pct, 3),
            "shadow_dead_0": round(sh_dead_luma_pct, 3),
            "channel_highlight_ge253": {"r": round(r_hi, 3), "g": round(g_hi, 3), "b": round(b_hi, 3)},
            "channel_shadow_le2": {"r": round(r_lo, 3), "g": round(g_lo, 3), "b": round(b_lo, 3)},
        },
        "diagnostic_hints": {
            "exposure": exposure_hints,
            "color_cast": cast_hints,
        },
    }


def inspect_image(
    image_path: str | Path,
    preview_output_path: str | Path | None = None,
    max_long_edge: int = 1024,
    prefer_raw_decode: bool = False,
    ps_fallback_fn: Any | None = None,
) -> dict[str, Any]:
    """
    Universal multi-tier RAW/image perception tool.
    Tier 1: ExifTool EXIF + embedded JPEG preview (fast, accurate camera WB/orientation, supports brand-new bodies)
    Tier 2: rawpy / LibRaw RAW demosaic (used when prefer_raw_decode=True or embedded preview missing/small)
    Tier 3: Local Photoshop / Camera Raw headless render fallback (for ultra-new proprietary RAW codecs)
    """
    path = Path(image_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {path}")

    exif_info = extract_exif(path)
    ext = path.suffix.lower()
    is_raw = ext in ALL_RAW_EXTS

    img: Image.Image | None = None
    decode_chain: list[str] = []
    decode_engine = "unknown"

    if not is_raw:
        with Image.open(path) as im:
            img = ImageOps.exif_transpose(im).convert("RGB")
            decode_engine = "pillow:raster"
            decode_chain.append(decode_engine)
    else:
        if prefer_raw_decode:
            img, status = _decode_rawpy_preview(path, half_size=True)
            decode_chain.append(status)
            if img is not None:
                decode_engine = status
        if img is None:
            img, status = _extract_exiftool_preview(path, min_long_edge=600)
            decode_chain.append(status)
            if img is not None:
                decode_engine = status
                # Ensure orientation matches parent RAW if preview wasn't rotated
                raw_ori = exif_info.get("shooting", {}).get("orientation")
                # Check aspect ratio vs EXIF dimensions to avoid double-rotating
                raw_w_str = str(exif_info.get("camera", {}).get("dimensions", "")).split("x")[0]
                if raw_ori and ("90" in str(raw_ori) or "270" in str(raw_ori)):
                    # Embedded previews in Canon CR3 are often stored unrotated landscape; rotate if still landscape
                    if img.width > img.height:
                        img = _apply_raw_orientation(img, raw_ori)
        if img is None and not prefer_raw_decode:
            img, status = _decode_rawpy_preview(path, half_size=True)
            decode_chain.append(status)
            if img is not None:
                decode_engine = status
        if img is None and ps_fallback_fn is not None:
            try:
                tmp_dir = default_work_dir(path)
                tmp_jpg = tmp_dir / f"{path.stem}_ps_fallback_preview.jpg"
                ps_fallback_fn(str(path), str(tmp_jpg), max_long_edge)
                if tmp_jpg.exists():
                    with Image.open(tmp_jpg) as im:
                        img = ImageOps.exif_transpose(im).convert("RGB")
                    decode_engine = "photoshop_acr:fallback"
                    decode_chain.append(decode_engine)
            except Exception as exc:
                decode_chain.append(f"photoshop_fallback_error:{exc}")

    if img is None:
        raise RuntimeError(f"All RAW decode tiers failed for {path}. Chain: {decode_chain}")

    # Resize to max_long_edge preserving aspect ratio
    orig_preview_size = (img.width, img.height)
    if max(img.width, img.height) > max_long_edge:
        img.thumbnail((max_long_edge, max_long_edge), Image.Resampling.LANCZOS)

    # Save preview JPEG
    if preview_output_path:
        out_path = Path(preview_output_path).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = default_work_dir(path)
        out_path = out_dir / f"{path.stem}_preview_{max_long_edge}px.jpg"

    img.save(out_path, format="JPEG", quality=92, optimize=True)
    hist_stats = compute_histogram_stats(img)

    # Check if sibling .xmp sidecar exists
    sidecar = path.with_suffix(".xmp")
    return {
        "status": "ok",
        "exif": exif_info,
        "decode": {
            "engine_used": decode_engine,
            "tier_chain": decode_chain,
            "decoded_preview_size": {"width": orig_preview_size[0], "height": orig_preview_size[1]},
            "saved_preview_size": {"width": img.width, "height": img.height},
        },
        "preview_path": str(out_path),
        "has_xmp_sidecar": sidecar.exists(),
        "xmp_sidecar_path": str(sidecar),
        "histogram": hist_stats,
    }


def create_before_after_comparison(
    before_path: str | Path,
    after_path: str | Path,
    output_path: str | Path,
    max_each_width: int = 960,
    labels: tuple[str, str] = ("BEFORE (Original)", "AFTER (Edited)"),
) -> dict[str, Any]:
    """Generate a side-by-side comparison JPEG with labels for visual self-check."""
    p_before = Path(before_path).resolve()
    p_after = Path(after_path).resolve()
    p_out = Path(output_path).resolve()
    p_out.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(p_before) as im1, Image.open(p_after) as im2:
        img1 = ImageOps.exif_transpose(im1).convert("RGB")
        img2 = ImageOps.exif_transpose(im2).convert("RGB")

    # Normalize both to identical height
    scale1 = min(1.0, max_each_width / max(img1.width, 1))
    w1, h1 = max(1, int(img1.width * scale1)), max(1, int(img1.height * scale1))
    img1 = img1.resize((w1, h1), Image.Resampling.LANCZOS)

    scale2 = h1 / max(img2.height, 1)
    w2 = max(1, int(img2.width * scale2))
    img2 = img2.resize((w2, h1), Image.Resampling.LANCZOS)

    bar_h = 36
    gap = 8
    canvas = Image.new("RGB", (w1 + gap + w2, h1 + bar_h), (24, 24, 28))
    canvas.paste(img1, (0, bar_h))
    canvas.paste(img2, (w1 + gap, bar_h))

    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("arial.ttf", 18)
    except Exception:
        font = ImageFont.load_default()
    draw.text((12, 8), labels[0], fill=(235, 235, 235), font=font)
    draw.text((w1 + gap + 12, 8), labels[1], fill=(120, 230, 160), font=font)

    canvas.save(p_out, format="JPEG", quality=92, optimize=True)
    return {
        "status": "ok",
        "comparison_path": str(p_out),
        "size": {"width": canvas.width, "height": canvas.height},
        "before_histogram": compute_histogram_stats(img1),
        "after_histogram": compute_histogram_stats(img2),
    }
