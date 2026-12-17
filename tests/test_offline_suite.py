"""Offline unit & MCP stdio test suite for photoshop-acr-mcp (16-tool streamlined open-source edition)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from photoshop_acr_mcp.ps_bridge import _build_mask_to_channel_js, _rgb_to_lab  # noqa: E402
from photoshop_acr_mcp.raw_inspector import create_before_after_comparison, inspect_image  # noqa: E402
from photoshop_acr_mcp.xmp_engine import read_xmp_settings, write_xmp_settings  # noqa: E402


def test_advanced_xmp_blocks() -> None:
    print("[1/3] Testing structured XMP write/read (calibration, color_grading, tone_curve, grain, vignette, crop)...")
    with tempfile.TemporaryDirectory(prefix="ps_acr_oss_xmp_") as td:
        raw_file = Path(td) / "IMG_TEST_0001.CR3"
        raw_file.write_bytes(b"MOCK_CR3_HEADER")

        res = write_xmp_settings(
            raw_file,
            {
                "Temperature": 5600,
                "Tint": 6,
                "Exposure": 0.35,
                "Highlights": -45,
                "Shadows": 25,
                "tone_curve": {
                    "rgb": [[0, 10], [64, 60], [128, 134], [128, 136], [255, 248]],
                    "red": [[0, 0], [128, 130], [255, 255]],
                    "blue": [[0, 6], [128, 128], [255, 250]],
                },
                "color_grading": {
                    "shadows": {"hue": 214, "sat": 8, "lum": 2},
                    "midtones": {"hue": 42, "sat": 4, "lum": 2},
                    "highlights": {"hue": 46, "sat": 6, "lum": 0},
                    "blending": 70,
                    "balance": 10,
                },
                "camera_calibration": {
                    "shadow_tint": 0,
                    "red_hue": 4,
                    "red_saturation": 4,
                    "green_hue": 6,
                    "green_saturation": -4,
                    "blue_hue": -6,
                    "blue_saturation": 6,
                },
                "grain": {"amount": 10, "size": 24, "roughness": 45},
                "vignette": {"amount": -8, "midpoint": 50, "feather": 75, "roundness": 0, "style": 1, "highlights": 25},
                "crop": {"top": 0.05, "left": 0.08, "bottom": 0.95, "right": 0.92, "angle": 1.25},
                "FakeTypoKey": 123,
            },
            camera_profile="Adobe Color",
        )
        assert res["status"] == "ok"
        assert "FakeTypoKey" in res.get("unknown_keys_warning", [])
        s = read_xmp_settings(raw_file)["settings"]
        assert s["WhiteBalance"] == "Custom"
        assert s["Temperature"] == "5600"
        assert s["Tint"] == "+6"
        assert s["ToneCurvePV2012"] == ["0, 10", "64, 60", "128, 136", "255, 248"]
        assert s["HasCrop"] == "True" and s["CropTop"] == "0.050000"
        print("  PASS: Structured XMP blocks, curve deduplication, crop, and warnings verified.")


def test_inspector_and_ps_mask_generators() -> None:
    print("[2/3] Testing image perception, Before/After comparison, and PS advanced mask JSX generators...")
    with tempfile.TemporaryDirectory(prefix="ps_acr_oss_insp_") as td:
        root = Path(td)
        p1 = root / "before.jpg"
        p2 = root / "after.jpg"
        im1 = Image.new("RGB", (600, 400), (110, 130, 150))
        ImageDraw.Draw(im1).rectangle([200, 120, 400, 280], fill=(220, 180, 140))
        im1.save(p1, quality=92)
        im2 = Image.new("RGB", (600, 400), (125, 145, 165))
        im2.save(p2, quality=92)

        insp = inspect_image(p1, preview_output_path=root / "prev.jpg")
        assert insp["status"] == "ok" and Path(insp["preview_path"]).exists()
        assert "luminance" in insp["histogram"]

        cmp_res = create_before_after_comparison(p1, p2, root / "cmp.jpg")
        assert cmp_res["status"] == "ok" and Path(cmp_res["comparison_path"]).exists()

        # Verify PS mask JSX generator covers linear, radial, luminosity, color_range, subject, sky
        for mtarget, mparams in [
            ("subject", None),
            ("sky", None),
            ("linear_gradient", {"start": [0.5, 0.0], "end": [0.5, 0.5]}),
            ("radial_gradient", {"center": [0.5, 0.5], "edge": [0.8, 0.5]}),
            ("luminosity", {"zone": "midtones"}),
            ("color_range", {"rgb": [80, 150, 220], "fuzziness": 45}),
        ]:
            kind, js = _build_mask_to_channel_js(mtarget, mparams, False, 0.0, "__TEST_CH__")
            assert kind == mtarget and "__TEST_CH__" in js
        L, a, b = _rgb_to_lab(255, 255, 255)
        assert L > 99.0 and abs(a) < 1.0 and abs(b) < 1.0
        print("  PASS: Perception, Before/After QA, and all 6 PS mask JSX generators verified.")


def test_mcp_stdio_16_tools() -> None:
    print("[3/3] Verifying MCP stdio server exposes exactly 16 streamlined core tools...")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC)
    proc = subprocess.Popen(
        [sys.executable, "-u", "-B", "-m", "photoshop_acr_mcp.server"],
        cwd=str(ROOT),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdin and proc.stdout

    def send(msg: dict) -> None:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()

    def recv() -> dict:
        line = proc.stdout.readline()
        if not line:
            err = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(f"Server closed stdout prematurely:\n{err}")
        return json.loads(line)

    try:
        send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "oss-core-test", "version": "2.2"},
            },
        })
        assert "result" in recv()
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools_resp = recv()
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}

        stripped = {
            "ps_run_extendscript",
            "cull_generate_contact_sheets",
            "cull_check_sharpness",
            "batch_render_series",
            "sync_series_style",
            "acr_manage_masks",
            "ps_manage_layer_mask",
            "ps_add_soft_glow",
        }
        leaked = tool_names & stripped
        assert not leaked, f"Stripped tools must not be exposed in streamlined open-source build: {leaked}"

        expected = {
            "ps_env_check",
            "raw_inspect",
            "acr_list_profiles",
            "acr_read_xmp",
            "acr_write_xmp",
            "acr_render_raw",
            "crop_and_straighten",
            "cleanup_distractions",
            "apply_local_adjustment",
            "ps_open_document",
            "ps_apply_acr_smart_filter",
            "ps_add_adjustment_layer",
            "ps_export_preview",
            "ps_compare_before_after",
            "ps_get_document_info",
            "ps_close_document",
        }
        assert tool_names == expected, f"Tool mismatch. Extra={tool_names - expected}, Missing={expected - tool_names}"
        print(f"  PASS: Verified exact {len(tool_names)} core MCP tools and confirmed all 8 stripped tools absent.")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    test_advanced_xmp_blocks()
    test_inspector_and_ps_mask_generators()
    test_mcp_stdio_16_tools()
    print("\nALL STREAMLINED OPEN-SOURCE TESTS PASSED.")
