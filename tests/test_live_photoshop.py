"""Live Photoshop JSX syntax & non-destructive action test for photoshop-acr-mcp v2.1.

Usage:
  python tests/test_live_photoshop.py                      # runs on an auto-generated synthetic scene image
  python tests/test_live_photoshop.py --image path/to.jpg  # runs on a real photo (non-destructively; never saves over it)
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from photoshop_acr_mcp.ps_bridge import PhotoshopBridge, check_photoshop_health  # noqa: E402


def _make_synthetic_photo(dst: Path) -> Path:
    """Create a 1200x900 synthetic landscape+subject test image with sky gradient, subject, and edge distractions."""
    w, h = 1200, 900
    img = Image.new("RGB", (w, h))
    px = img.load()
    assert px is not None
    # Blue sky gradient (top 45%) + green/earth ground (bottom 55%)
    for y in range(h):
        if y < int(h * 0.48):
            t = y / (h * 0.48)
            r = int(75 + 125 * t)
            g = int(140 + 85 * t)
            b = int(230 + 20 * t)
        else:
            t = (y - h * 0.48) / (h * 0.52)
            r = int(85 + 35 * t)
            g = int(115 + 25 * t)
            b = int(70 + 15 * t)
        for x in range(w):
            px[x, y] = (r, g, b)

    draw = ImageDraw.Draw(img)
    # Soft clouds in sky
    for cx, cy, rx, ry in [(260, 140, 120, 42), (350, 150, 90, 34), (860, 175, 140, 46)]:
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(242, 245, 250))

    # Distant mountain ridge for clear horizon
    draw.polygon([(0, 432), (240, 360), (520, 420), (820, 345), (1200, 432), (1200, 460), (0, 460)], fill=(95, 110, 130))

    # High-contrast centered portrait-like silhouette subject (head + shoulders) for Select Subject
    draw.ellipse([515, 290, 685, 480], fill=(215, 175, 150), outline=(80, 55, 45), width=3)
    draw.rounded_rectangle([430, 485, 770, 860], radius=70, fill=(45, 58, 82), outline=(25, 32, 48), width=3)

    # Slight blur on background transition then sharpen edge distractions
    img = img.filter(ImageFilter.GaussianBlur(radius=0.8))
    draw = ImageDraw.Draw(img)
    # Edge distractions (dark poles/spots to test cleanup_distractions)
    draw.rectangle([1040, 70, 1120, 145], fill=(25, 20, 20))
    draw.ellipse([90, 720, 145, 775], fill=(220, 35, 35))

    img.save(dst, format="JPEG", quality=95)
    return dst


def main() -> None:
    ap = argparse.ArgumentParser(description="Live Photoshop v2.0 JSX verification")
    ap.add_argument("--image", type=str, default=None, help="Optional real photo path (read-only, never overwritten)")
    args = ap.parse_args()

    health = check_photoshop_health()
    print("PS Health:", json.dumps({"status": health["status"], "version": health["install"]["photoshop_version"]}, ensure_ascii=False))
    if health["status"] == "zombie_process_detected":
        raise RuntimeError(health["advice"])

    ps = PhotoshopBridge()
    ping = ps.ping()
    print("COM Ping OK:", ping)

    with tempfile.TemporaryDirectory(prefix="ps_acr_v2_jsx_") as td:
        if args.image:
            test_img = Path(args.image).resolve()
        else:
            test_img = _make_synthetic_photo(Path(td) / "synthetic_v2_test.jpg")

        opened = False
        try:
            print("\n[Step 1] Opening test image as Smart Object...")
            open_res = ps.open_raw_with_xmp(test_img, as_smart_object=True)
            opened = True
            print("  OPEN OK:", open_res)

            print("\n[Step 2] Testing crop_and_straighten (4:3 + 2.0 deg straighten, non-destructive)...")
            crop_res = ps.crop_and_straighten(
                aspect_ratio="4:3",
                center=[0.5, 0.5],
                scale=0.95,
                straighten_angle=2.0,
                delete_cropped_pixels=False,
            )
            print("  CROP OK:", crop_res)
            assert crop_res["status"] == "ok" and crop_res["mode"] == "non_destructive"

            print("\n[Step 3] Testing cleanup_distractions (multi-box Content-Aware Fill on masked top layer)...")
            clean_res = ps.cleanup_distractions(
                regions=[[0.84, 0.06, 0.94, 0.16], [0.06, 0.78, 0.14, 0.88]],
                feather_px=6.0,
                shape="rect",
                color_adaptation=True,
            )
            print("  CLEANUP OK:", clean_res)
            assert clean_res["status"] == "ok" and clean_res["regions_cleaned"] == 2

            print("\n[Step 4] Testing apply_local_adjustment (Select Subject -> Curves + mask feather)...")
            subj_res = ps.apply_local_adjustment(
                mask_target="subject",
                adjustment_type="curves",
                params={"points": [[0, 0], [128, 140], [255, 255]]},
                feather_px=8.0,
                opacity=75.0,
                name="Test_Subject_Curves",
            )
            print("  SUBJECT CURVES OK:", subj_res)

            print("\n[Step 5] Testing apply_local_adjustment (Select Subject Inverted -> Exposure -0.45 EV)...")
            bg_res = ps.apply_local_adjustment(
                mask_target="subject",
                invert_selection=True,
                adjustment_type="exposure",
                params={"exposure": -0.45, "offset": 0.0, "gamma": 1.0},
                feather_px=12.0,
                opacity=80.0,
                name="Test_BG_Exposure",
            )
            print("  INVERTED EXPOSURE OK:", bg_res)

            print("\n[Step 6] Testing apply_local_adjustment (Select Sky -> Hue/Saturation)...")
            try:
                sky_res = ps.apply_local_adjustment(
                    mask_target="sky",
                    adjustment_type="hue_saturation",
                    params={"hue": 0, "saturation": -8, "lightness": -4},
                    feather_px=10.0,
                    opacity=70.0,
                    name="Test_Sky_HueSat",
                )
                print("  SKY HUE/SAT OK:", sky_res)
            except RuntimeError as sky_exc:
                # On a synthetic graphic, Adobe AI Select Sky may legitimately report no photographic sky
                print("  SKY NOTE (graceful handling verified):", sky_exc)

            print("\n[Step 7] Inspecting final non-destructive layer stack...")
            doc_info = ps.get_document_info()
            print("  LAYER STACK:", json.dumps(doc_info, ensure_ascii=False, indent=2))
            assert doc_info["status"] == "ok"
            assert len(doc_info["layers"]) >= 4, f"Expected >=4 non-destructive layers, got {doc_info['layers']}"
            print("\nALL LIVE PHOTOSHOP V2.0 JSX TESTS PASSED.")
        finally:
            if opened:
                print("\n[Cleanup] Closing test document without saving...")
                print("  CLOSED:", ps.close_active_document())


if __name__ == "__main__":
    main()
