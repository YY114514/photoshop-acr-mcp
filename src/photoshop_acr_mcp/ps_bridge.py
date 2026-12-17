"""Windows COM + ExtendScript ActionManager bridge for Adobe Photoshop & Camera Raw."""

from __future__ import annotations

import json
import math
import subprocess
import time
from pathlib import Path
from typing import Any

from .config import detect_photoshop_install

# Photoshop ACR Filter ActionManager 4-char keys (Route B: Smart Filter on Smart Object)
ACR_FILTER_CHAR_KEYS: dict[str, tuple[str, str]] = {
    # key_name: (charID, type: 'int' | 'double' | 'bool')
    "Temperature": ("Temp", "int"),
    "Tint": ("Tint", "int"),
    "Exposure": ("Ex12", "double"),
    "Exposure2012": ("Ex12", "double"),
    "Contrast": ("Cr12", "int"),
    "Contrast2012": ("Cr12", "int"),
    "Highlights": ("Hi12", "int"),
    "Highlights2012": ("Hi12", "int"),
    "Shadows": ("Sh12", "int"),
    "Shadows2012": ("Sh12", "int"),
    "Whites": ("Wh12", "int"),
    "Whites2012": ("Wh12", "int"),
    "Blacks": ("Bk12", "int"),
    "Blacks2012": ("Bk12", "int"),
    "Texture": ("CrTx", "int"),
    "Clarity": ("Cl12", "int"),
    "Clarity2012": ("Cl12", "int"),
    "Dehaze": ("Dhze", "int"),
    "Vibrance": ("Vibr", "int"),
    "Saturation": ("Strt", "int"),
    "Sharpness": ("Shrp", "int"),
    "LuminanceSmoothing": ("LNR ", "int"),
    "ColorNoiseReduction": ("CNR ", "int"),
    "GrainAmount": ("Grna", "int"),
    "PostCropVignetteAmount": ("PCVA", "int"),
    "AutoTone": ("AuTn", "bool"),
}


def _js_str(val: str) -> str:
    """Safely serialize any Unicode string (including Chinese paths) into an ASCII-escaped JS literal."""
    return json.dumps(val, ensure_ascii=True)


def _rgb_to_lab(r: float, g: float, b: float) -> tuple[float, float, float]:
    """Convert sRGB (0..255) to CIE L*a*b* (D65) for Photoshop Color Range ActionManager descriptors."""
    def _lin(c: float) -> float:
        v = max(0.0, min(1.0, c / 255.0))
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    rl, gl, bl = _lin(r), _lin(g), _lin(b)
    x = (rl * 0.4124564 + gl * 0.3575761 + bl * 0.1804375) / 0.95047
    y = (rl * 0.2126729 + gl * 0.7151522 + bl * 0.0721750) / 1.00000
    z = (rl * 0.0193339 + gl * 0.1191920 + bl * 0.9503041) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_val = 200.0 * (fy - fz)
    return (round(L, 2), round(a, 2), round(b_val, 2))


def _build_mask_to_channel_js(
    mask_target: str,
    mask_params: dict[str, Any] | None,
    invert_flag: bool,
    expand_px: float,
    channel_name: str,
) -> tuple[str, str]:
    """
    Generate ExtendScript snippet that computes a mask of type:
      'subject' | 'sky' | 'subject_inverted' | 'sky_inverted' |
      'linear_gradient' | 'radial_gradient' | 'luminosity' | 'color_range'
    and stores it into an Alpha channel named `channel_name`.
    Returns (canonical_kind, js_code).
    """
    mp = mask_params or {}
    raw_target = mask_target.lower().strip()
    inv = bool(invert_flag) or bool(mp.get("invert", False))

    if raw_target in ("subject_inverted", "background", "not_subject"):
        kind = "subject"
        inv = not inv
    elif raw_target in ("sky_inverted", "not_sky", "foreground"):
        kind = "sky"
        inv = not inv
    elif raw_target in ("linear", "linear_gradient", "gradient"):
        kind = "linear_gradient"
    elif raw_target in ("radial", "radial_gradient"):
        kind = "radial_gradient"
    elif raw_target in ("luminosity", "luma", "luminance"):
        kind = "luminosity"
    elif raw_target in ("color_range", "color", "colorrange"):
        kind = "color_range"
    elif raw_target in ("subject", "sky"):
        kind = raw_target
    else:
        raise ValueError(
            f"Unsupported mask_target '{mask_target}'. Choose: 'subject', 'sky', 'subject_inverted', "
            "'sky_inverted', 'linear_gradient', 'radial_gradient', 'luminosity', 'color_range'."
        )

    ch_js = _js_str(channel_name)

    # Gradient masks draw directly onto a fresh Alpha channel (true 16-bit smooth gradient!)
    if kind in ("linear_gradient", "radial_gradient"):
        if kind == "linear_gradient":
            start = mp.get("start", [0.5, 0.0])
            end = mp.get("end", [0.5, 0.55])
            grad_type_cid = "Lnr "
        else:
            start = mp.get("center", mp.get("start", [0.5, 0.5]))
            end = mp.get("edge", mp.get("end", [0.85, 0.5]))
            grad_type_cid = "Rdl "
        x1, y1 = float(start[0]), float(start[1])
        x2, y2 = float(end[0]), float(end[1])
        c0 = 0.0 if inv else 255.0
        c1 = 255.0 if inv else 0.0
        js = f"""
        (function() {{
            var W = doc.width.as("px");
            var H = doc.height.as("px");
            var ch = doc.channels.add();
            ch.name = {ch_js};
            ch.kind = ChannelType.MASKEDAREA;
            doc.activeChannels = [ch];
            try {{ doc.selection.deselect(); }} catch(de) {{}}

            var gDesc = new ActionDescriptor();
            var fromDesc = new ActionDescriptor();
            fromDesc.putUnitDouble(charIDToTypeID('Hrzn'), charIDToTypeID('#Pxl'), {x1:.6f} * W);
            fromDesc.putUnitDouble(charIDToTypeID('Vrtc'), charIDToTypeID('#Pxl'), {y1:.6f} * H);
            gDesc.putObject(charIDToTypeID('From'), charIDToTypeID('Pnt '), fromDesc);

            var toDesc = new ActionDescriptor();
            toDesc.putUnitDouble(charIDToTypeID('Hrzn'), charIDToTypeID('#Pxl'), {x2:.6f} * W);
            toDesc.putUnitDouble(charIDToTypeID('Vrtc'), charIDToTypeID('#Pxl'), {y2:.6f} * H);
            gDesc.putObject(charIDToTypeID('T   '), charIDToTypeID('Pnt '), toDesc);

            gDesc.putEnumerated(charIDToTypeID('Type'), charIDToTypeID('GrdT'), charIDToTypeID('{grad_type_cid}'));
            gDesc.putBoolean(charIDToTypeID('Dthr'), true);
            gDesc.putBoolean(charIDToTypeID('UsMs'), true);

            var gradObj = new ActionDescriptor();
            gradObj.putString(charIDToTypeID('Nm  '), "AI_Mask_Grad");
            gradObj.putEnumerated(charIDToTypeID('GrdF'), charIDToTypeID('GrdF'), charIDToTypeID('CstS'));
            gradObj.putDouble(charIDToTypeID('Intr'), 4096.0);

            var clrs = new ActionList();
            var cs0 = new ActionDescriptor();
            var clr0 = new ActionDescriptor();
            clr0.putDouble(charIDToTypeID('Rd  '), {c0:.1f});
            clr0.putDouble(charIDToTypeID('Grn '), {c0:.1f});
            clr0.putDouble(charIDToTypeID('Bl  '), {c0:.1f});
            cs0.putObject(charIDToTypeID('Clr '), charIDToTypeID('RGBC'), clr0);
            cs0.putEnumerated(charIDToTypeID('Type'), charIDToTypeID('Clry'), charIDToTypeID('UsrS'));
            cs0.putInteger(charIDToTypeID('Lctn'), 0);
            cs0.putInteger(charIDToTypeID('Mdpn'), 50);
            clrs.putObject(charIDToTypeID('Clrt'), cs0);

            var cs1 = new ActionDescriptor();
            var clr1 = new ActionDescriptor();
            clr1.putDouble(charIDToTypeID('Rd  '), {c1:.1f});
            clr1.putDouble(charIDToTypeID('Grn '), {c1:.1f});
            clr1.putDouble(charIDToTypeID('Bl  '), {c1:.1f});
            cs1.putObject(charIDToTypeID('Clr '), charIDToTypeID('RGBC'), clr1);
            cs1.putEnumerated(charIDToTypeID('Type'), charIDToTypeID('Clry'), charIDToTypeID('UsrS'));
            cs1.putInteger(charIDToTypeID('Lctn'), 4096);
            cs1.putInteger(charIDToTypeID('Mdpn'), 50);
            clrs.putObject(charIDToTypeID('Clrt'), cs1);
            gradObj.putList(charIDToTypeID('Clrs'), clrs);

            var trns = new ActionList();
            var ts0 = new ActionDescriptor();
            ts0.putUnitDouble(charIDToTypeID('Opct'), charIDToTypeID('#Prc'), 100.0);
            ts0.putInteger(charIDToTypeID('Lctn'), 0);
            ts0.putInteger(charIDToTypeID('Mdpn'), 50);
            trns.putObject(charIDToTypeID('TrnS'), ts0);
            var ts1 = new ActionDescriptor();
            ts1.putUnitDouble(charIDToTypeID('Opct'), charIDToTypeID('#Prc'), 100.0);
            ts1.putInteger(charIDToTypeID('Lctn'), 4096);
            ts1.putInteger(charIDToTypeID('Mdpn'), 50);
            trns.putObject(charIDToTypeID('TrnS'), ts1);
            gradObj.putList(charIDToTypeID('Trns'), trns);

            gDesc.putObject(charIDToTypeID('Grad'), charIDToTypeID('Grdn'), gradObj);
            executeAction(charIDToTypeID('Grdn'), gDesc, DialogModes.NO);

            // Restore composite RGB channels
            doc.activeChannels = doc.componentChannels;
        }})();
        """
        return kind, js

    # Selection-based masks (AI Subject, AI Sky, Luminosity, Color Range) -> save selection into Alpha channel
    expand_js = ""
    if expand_px > 0.05:
        expand_js = f"doc.selection.expand(UnitValue({expand_px:.2f}, 'px'));"
    elif expand_px < -0.05:
        expand_js = f"doc.selection.contract(UnitValue({abs(expand_px):.2f}, 'px'));"

    if kind == "subject":
        select_body = """
        var subjDesc = new ActionDescriptor();
        subjDesc.putBoolean(stringIDToTypeID('sampleAllLayers'), true);
        executeAction(stringIDToTypeID('autoCutout'), subjDesc, DialogModes.NO);
        """
    elif kind == "sky":
        select_body = """
        executeAction(stringIDToTypeID('selectSky'), new ActionDescriptor(), DialogModes.NO);
        """
    elif kind == "luminosity":
        zone = str(mp.get("zone", "lights")).strip().lower()
        if zone not in ("lights", "lights_2", "lights_3", "darks", "darks_2", "midtones"):
            raise ValueError(
                f"Unsupported luminosity zone '{zone}'. "
                "Choose: 'lights', 'lights_2', 'lights_3', 'darks', 'darks_2', 'midtones'."
            )
        # Load RGB luminosity channel as selection
        load_rgb = """
        var lDesc = new ActionDescriptor();
        var lRef1 = new ActionReference();
        lRef1.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
        lDesc.putReference(charIDToTypeID('null'), lRef1);
        var lRef2 = new ActionReference();
        lRef2.putEnumerated(charIDToTypeID('Chnl'), charIDToTypeID('Chnl'), charIDToTypeID('RGB '));
        lDesc.putReference(charIDToTypeID('T   '), lRef2);
        executeAction(charIDToTypeID('setd'), lDesc, DialogModes.NO);
        """
        intr_rgb = """
        var iDesc = new ActionDescriptor();
        var iRef1 = new ActionReference();
        iRef1.putEnumerated(charIDToTypeID('Chnl'), charIDToTypeID('Chnl'), charIDToTypeID('RGB '));
        iDesc.putReference(charIDToTypeID('null'), iRef1);
        var iRef2 = new ActionReference();
        iRef2.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
        iDesc.putReference(charIDToTypeID('With'), iRef2);
        executeAction(charIDToTypeID('Intr'), iDesc, DialogModes.NO);
        """
        if zone == "lights":
            select_body = load_rgb
        elif zone == "lights_2":
            select_body = load_rgb + intr_rgb
        elif zone == "lights_3":
            select_body = load_rgb + intr_rgb + intr_rgb
        elif zone == "darks":
            select_body = load_rgb + "\ndoc.selection.invert();\n"
        elif zone == "darks_2":
            select_body = load_rgb + """
            doc.selection.invert();
            var tmpD = doc.channels.add();
            tmpD.name = "__AI_TMP_DARK__";
            doc.selection.store(tmpD);
            var id2 = new ActionDescriptor();
            var ir1 = new ActionReference();
            ir1.putName(charIDToTypeID('Chnl'), "__AI_TMP_DARK__");
            id2.putReference(charIDToTypeID('null'), ir1);
            var ir2 = new ActionReference();
            ir2.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
            id2.putReference(charIDToTypeID('With'), ir2);
            executeAction(charIDToTypeID('Intr'), id2, DialogModes.NO);
            tmpD.remove();
            """
        else:  # midtones = lights INTERSECT darks
            select_body = load_rgb + """
            var tmpL = doc.channels.add();
            tmpL.name = "__AI_TMP_L__";
            doc.selection.store(tmpL);
            doc.selection.invert();
            var imDesc = new ActionDescriptor();
            var imR1 = new ActionReference();
            imR1.putName(charIDToTypeID('Chnl'), "__AI_TMP_L__");
            imDesc.putReference(charIDToTypeID('null'), imR1);
            var imR2 = new ActionReference();
            imR2.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
            imDesc.putReference(charIDToTypeID('With'), imR2);
            executeAction(charIDToTypeID('Intr'), imDesc, DialogModes.NO);
            tmpL.remove();
            """
    else:  # color_range
        preset = str(mp.get("preset", "")).strip().lower()
        fuzz = int(round(max(0.0, min(200.0, float(mp.get("fuzziness", 45.0))))))
        preset_map = {
            "reds": "Rds ",
            "yellows": "Ylws",
            "greens": "Grns",
            "cyans": "Cyns",
            "blues": "Bls ",
            "magentas": "Mgnt",
            "highlights": "Hghl",
            "midtones": "Mdtn",
            "shadows": "Shdw",
        }
        if preset:
            if preset not in preset_map:
                raise ValueError(f"Unsupported color_range preset '{preset}'. Valid: {sorted(preset_map.keys())}")
            cid = preset_map[preset]
            select_body = f"""
            var crDesc = new ActionDescriptor();
            crDesc.putEnumerated(charIDToTypeID('Clrs'), charIDToTypeID('Clrs'), charIDToTypeID('{cid}'));
            executeAction(charIDToTypeID('ClrR'), crDesc, DialogModes.NO);
            """
        else:
            rgb = mp.get("rgb", mp.get("color", [80, 150, 220]))
            if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
                raise ValueError("color_range requires 'rgb': [R, G, B] (0..255) or 'preset'.")
            L, a, b_val = _rgb_to_lab(float(rgb[0]), float(rgb[1]), float(rgb[2]))
            select_body = f"""
            var crDesc = new ActionDescriptor();
            crDesc.putInteger(charIDToTypeID('Fzns'), {fuzz});
            var minLab = new ActionDescriptor();
            minLab.putDouble(charIDToTypeID('Lmnc'), {L:.2f});
            minLab.putDouble(charIDToTypeID('A   '), {a:.2f});
            minLab.putDouble(charIDToTypeID('B   '), {b_val:.2f});
            crDesc.putObject(charIDToTypeID('Mnm '), charIDToTypeID('LbCl'), minLab);
            var maxLab = new ActionDescriptor();
            maxLab.putDouble(charIDToTypeID('Lmnc'), {L:.2f});
            maxLab.putDouble(charIDToTypeID('A   '), {a:.2f});
            maxLab.putDouble(charIDToTypeID('B   '), {b_val:.2f});
            crDesc.putObject(charIDToTypeID('Mxm '), charIDToTypeID('LbCl'), maxLab);
            crDesc.putInteger(stringIDToTypeID('colorModel'), 0);
            executeAction(charIDToTypeID('ClrR'), crDesc, DialogModes.NO);
            """

    js = f"""
    (function() {{
        try {{ doc.selection.deselect(); }} catch(de) {{}}
        // Ensure a visible pixel/SmartObject layer is active for selection commands
        for (var i = doc.artLayers.length - 1; i >= 0; i--) {{
            var cand = doc.artLayers[i];
            if (cand.visible && (cand.kind === LayerKind.NORMAL || cand.kind === LayerKind.SMARTOBJECT)) {{
                doc.activeLayer = cand;
                break;
            }}
        }}
        {select_body}
        var sb = null;
        try {{ sb = doc.selection.bounds; }} catch(be) {{ sb = null; }}
        if (!sb || sb.length !== 4) {{
            throw new Error("Empty selection produced by mask_target '{kind}'.");
        }}
        {expand_js}
        if ({'true' if inv else 'false'}) {{
            doc.selection.invert();
        }}
        var ch = doc.channels.add();
        ch.name = {ch_js};
        doc.selection.store(ch);
        try {{ doc.selection.deselect(); }} catch(de2) {{}}
    }})();
    """
    return kind, js


def _ps_path(path: str | Path) -> str:
    """Convert Windows path to forward-slash absolute string for ExtendScript File()."""
    return Path(path).resolve().as_posix()


def get_photoshop_processes() -> list[dict[str, Any]]:
    """Inspect running Photoshop.exe processes, detecting unresponsive/zombie background instances."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-Command",
        (
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
            "Get-Process -Name 'Photoshop' -ErrorAction SilentlyContinue | "
            "Select-Object Id, Responding, MainWindowHandle, MainWindowTitle, "
            "@{N='WorkingSetMB';E={[math]::Round($_.WorkingSet64/1MB,1)}} | ConvertTo-Json -Compress"
        ),
    ]
    try:
        raw_bytes = subprocess.check_output(
            cmd,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = raw_bytes.decode("utf-8", errors="replace").strip()
        if not out:
            return []
        parsed = json.loads(out)
        if isinstance(parsed, dict):
            parsed = [parsed]
        for p in parsed:
            has_win = int(p.get("MainWindowHandle") or 0) != 0
            p["has_window"] = has_win
            p["likely_zombie"] = (not has_win) and (float(p.get("WorkingSetMB") or 0) < 260.0)
        return parsed
    except Exception:
        return []


def check_photoshop_health() -> dict[str, Any]:
    """Check Photoshop installation, ACR plugin version, and running process/COM readiness."""
    install = detect_photoshop_install()
    procs = get_photoshop_processes()
    zombies = [p for p in procs if p.get("likely_zombie")]
    active = [p for p in procs if not p.get("likely_zombie")]

    status = "ready_to_launch"
    advice = None
    if active:
        status = "running"
    elif zombies:
        status = "zombie_process_detected"
        advice = (
            f"Detected background Photoshop.exe process without UI window (PID {[z['Id'] for z in zombies]}, "
            f"WS {[z['WorkingSetMB'] for z in zombies]} MB). This can block COM connection. "
            "Close/end the hung Photoshop.exe process or relaunch Photoshop."
        )

    return {
        "install": install,
        "processes": procs,
        "status": status,
        "advice": advice,
    }


class PhotoshopBridge:
    """Windows COM + ExtendScript bridge to local Adobe Photoshop."""

    def __init__(self, progid: str | None = None) -> None:
        self.progid = progid or "Photoshop.Application"

    def _connect(self, launch_if_closed: bool = True):
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        pythoncom.CoInitialize()
        procs = get_photoshop_processes()
        zombies = [p for p in procs if p.get("likely_zombie")]
        active = [p for p in procs if not p.get("likely_zombie")]

        if zombies and not active:
            raise RuntimeError(
                f"Detected hung/zombie Photoshop.exe without window (PID {[z['Id'] for z in zombies]}). "
                "Please close the stuck background Photoshop.exe (or call ps_restart_if_zombie) before connecting via COM."
            )

        if not active and not launch_if_closed:
            raise RuntimeError("Photoshop is not running and launch_if_closed=False.")

        if not active and launch_if_closed:
            install = detect_photoshop_install()
            exe = install.get("photoshop_exe")
            if exe and Path(exe).exists():
                subprocess.Popen([exe])
                # Wait up to 35s for Photoshop UI window to appear
                deadline = time.time() + 35.0
                while time.time() < deadline:
                    time.sleep(1.5)
                    cur = [p for p in get_photoshop_processes() if int(p.get("MainWindowHandle") or 0) != 0]
                    if cur:
                        time.sleep(2.5)
                        break

        # Prefer attaching to an already-running Photoshop instance via ROT before CoCreateInstance
        progids = [self.progid]
        cur_ver = detect_photoshop_install().get("com_progid")
        if cur_ver and cur_ver not in progids:
            progids.append(cur_ver)

        for pid in progids:
            try:
                return win32com.client.GetActiveObject(pid)
            except Exception:
                continue

        return win32com.client.Dispatch(self.progid)

    def run_extendscript(self, script: str, launch_if_closed: bool = True) -> str:
        """Execute ExtendScript (JSX) inside Photoshop and return its string result."""
        app = self._connect(launch_if_closed=launch_if_closed)
        # Wrap in safe IIFE returning JSON or string
        result = app.DoJavaScript(script)
        return "" if result is None else str(result)

    def ping(self) -> dict[str, Any]:
        """Verify live COM + ExtendScript communication with Photoshop."""
        jsx = r"""
(function() {
    var docs = [];
    for (var i = 0; i < app.documents.length; i++) {
        docs.push(app.documents[i].name);
    }
    return "OK|" + app.name + "|" + app.version + "|" + docs.length + "|" + docs.join(",");
})();
"""
        raw = self.run_extendscript(jsx)
        parts = raw.split("|", 4)
        return {
            "status": "ok",
            "raw": raw,
            "app_name": parts[1] if len(parts) > 1 else None,
            "app_version": parts[2] if len(parts) > 2 else None,
            "open_documents_count": int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0,
            "open_documents": parts[4].split(",") if len(parts) > 4 and parts[4] else [],
        }

    def open_raw_with_xmp(
        self,
        image_path: str | Path,
        *,
        as_smart_object: bool = True,
        close_existing_same_name: bool = True,
    ) -> dict[str, Any]:
        """
        Route A: Open a RAW file (.CR3/.ARW/.NEF/.RAF/.DNG/...) silently through Adobe Camera Raw,
        applying its .xmp sidecar (or embedded DNG XMP) with DialogModes.NO.
        """
        p_str = _ps_path(image_path)
        fname = Path(image_path).name
        jsx = f"""
(function() {{
    var origDialogs = app.displayDialogs;
    app.displayDialogs = DialogModes.NO;
    try {{
        var targetName = {_js_str(fname)};
        if ({'true' if close_existing_same_name else 'false'}) {{
            for (var i = app.documents.length - 1; i >= 0; i--) {{
                if (app.documents[i].name === targetName) {{
                    app.documents[i].close(SaveOptions.DONOTSAVECHANGES);
                }}
            }}
        }}
        var f = new File({_js_str(p_str)});
        if (!f.exists) {{
            return "ERR|File not found: " + f.fsName;
        }}
        var desc = new ActionDescriptor();
        desc.putPath(stringIDToTypeID("null"), f);
        if ({'true' if as_smart_object else 'false'}) {{
            desc.putBoolean(stringIDToTypeID("asSmartObject"), true);
        }}
        executeAction(stringIDToTypeID("open"), desc, DialogModes.NO);
        var doc = app.activeDocument;
        var w = Math.round(doc.width.as("px"));
        var h = Math.round(doc.height.as("px"));
        var bits = doc.bitsPerChannel.toString();
        var prof = "";
        try {{ prof = doc.colorProfileName; }} catch(e) {{ prof = "untagged"; }}
        var layerKind = doc.activeLayer.kind.toString();
        return "OK|" + doc.name + "|" + w + "x" + h + "|" + bits + "|" + prof + "|" + layerKind;
    }} catch (e) {{
        return "ERR|" + e.message + " (line " + e.line + ")";
    }} finally {{
        app.displayDialogs = origDialogs;
    }}
}})();
"""
        raw = self.run_extendscript(jsx)
        if raw.startswith("ERR|"):
            raise RuntimeError(raw[4:])
        parts = raw.split("|")
        return {
            "status": "ok",
            "document_name": parts[1] if len(parts) > 1 else fname,
            "dimensions": parts[2] if len(parts) > 2 else None,
            "bits_per_channel": parts[3] if len(parts) > 3 else None,
            "color_profile": parts[4] if len(parts) > 4 else None,
            "active_layer_kind": parts[5] if len(parts) > 5 else None,
            "as_smart_object": as_smart_object,
        }

    def export_active_document(
        self,
        output_path: str | Path,
        *,
        format: str = "jpg",
        max_long_edge: int | None = None,
        jpeg_quality: int = 92,
        convert_to_srgb: bool = True,
        close_after_export: bool = False,
    ) -> dict[str, Any]:
        """
        Export active Photoshop document non-destructively (duplicates internally before resizing/converting to sRGB,
        so the working document stays intact unless close_after_export=True).
        Supports: jpg, png, tif, psd.
        """
        out = Path(output_path).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out_str = _ps_path(out)
        fmt = format.lower().lstrip(".")
        if fmt == "jpeg":
            fmt = "jpg"
        if fmt == "tiff":
            fmt = "tif"
        ps_jpeg_q = max(1, min(12, round(jpeg_quality / 100.0 * 12)))

        jsx = f"""
(function() {{
    var origDialogs = app.displayDialogs;
    app.displayDialogs = DialogModes.NO;
    try {{
        if (app.documents.length === 0) return "ERR|No active document";
        var srcDoc = app.activeDocument;
        var outFile = new File({_js_str(out_str)});
        var fmt = {_js_str(fmt)};
        var maxEdge = {int(max_long_edge) if max_long_edge else 0};
        var toSrgb = {'true' if convert_to_srgb else 'false'};

        if (fmt === "psd") {{
            var psdOpts = new PhotoshopSaveOptions();
            psdOpts.layers = true;
            psdOpts.embedColorProfile = true;
            srcDoc.saveAs(outFile, psdOpts, true, Extension.LOWERCASE);
            var rw = Math.round(srcDoc.width.as("px"));
            var rh = Math.round(srcDoc.height.as("px"));
            if ({'true' if close_after_export else 'false'}) {{
                srcDoc.close(SaveOptions.DONOTSAVECHANGES);
            }}
            return "OK|" + outFile.fsName + "|" + rw + "x" + rh + "|psd";
        }}

        var dup = srcDoc.duplicate("ps_acr_export_tmp", false);
        try {{
            if (fmt === "jpg" || fmt === "png") {{
                dup.flatten();
            }}
            if (dup.bitsPerChannel !== BitsPerChannelType.EIGHT && (fmt === "jpg" || fmt === "png")) {{
                dup.bitsPerChannel = BitsPerChannelType.EIGHT;
            }}
            if (toSrgb && (fmt === "jpg" || fmt === "png")) {{
                try {{ dup.convertProfile("sRGB IEC61966-2.1", Intent.PERCEPTUAL, true, false); }} catch(e) {{}}
            }}
            if (maxEdge > 0) {{
                var cw = dup.width.as("px");
                var ch = dup.height.as("px");
                if (cw > maxEdge || ch > maxEdge) {{
                    if (cw >= ch) {{
                        dup.resizeImage(UnitValue(maxEdge, "px"), null, null, ResampleMethod.BICUBICSHARPER);
                    }} else {{
                        dup.resizeImage(null, UnitValue(maxEdge, "px"), null, ResampleMethod.BICUBICSHARPER);
                    }}
                }}
            }}
            var ew = Math.round(dup.width.as("px"));
            var eh = Math.round(dup.height.as("px"));
            if (fmt === "jpg") {{
                var jpgOpts = new JPEGSaveOptions();
                jpgOpts.quality = {ps_jpeg_q};
                jpgOpts.embedColorProfile = true;
                jpgOpts.formatOptions = FormatOptions.STANDARDBASELINE;
                dup.saveAs(outFile, jpgOpts, true, Extension.LOWERCASE);
            }} else if (fmt === "png") {{
                var pngOpts = new PNGSaveOptions();
                pngOpts.compression = 6;
                pngOpts.interlaced = false;
                dup.saveAs(outFile, pngOpts, true, Extension.LOWERCASE);
            }} else if (fmt === "tif") {{
                var tifOpts = new TiffSaveOptions();
                tifOpts.imageCompression = TIFFEncoding.TIFFLZW;
                tifOpts.embedColorProfile = true;
                tifOpts.layers = false;
                dup.saveAs(outFile, tifOpts, true, Extension.LOWERCASE);
            }} else {{
                return "ERR|Unsupported export format: " + fmt;
            }}
            dup.close(SaveOptions.DONOTSAVECHANGES);
            if ({'true' if close_after_export else 'false'}) {{
                srcDoc.close(SaveOptions.DONOTSAVECHANGES);
            }}
            return "OK|" + outFile.fsName + "|" + ew + "x" + eh + "|" + fmt;
        }} catch (inner) {{
            try {{ dup.close(SaveOptions.DONOTSAVECHANGES); }} catch(e2) {{}}
            throw inner;
        }}
    }} catch (e) {{
        return "ERR|" + e.message + " (line " + e.line + ")";
    }} finally {{
        app.displayDialogs = origDialogs;
    }}
}})();
"""
        raw = self.run_extendscript(jsx)
        if raw.startswith("ERR|"):
            raise RuntimeError(raw[4:])
        parts = raw.split("|")
        return {
            "status": "ok",
            "output_path": str(out),
            "dimensions": parts[2] if len(parts) > 2 else None,
            "format": fmt,
            "file_size_kb": round(out.stat().st_size / 1024.0, 1) if out.exists() else None,
        }

    def render_raw_via_acr(
        self,
        raw_path: str | Path,
        output_path: str | Path,
        *,
        max_long_edge: int | None = None,
        jpeg_quality: int = 92,
        format: str = "jpg",
        keep_open: bool = False,
        as_smart_object: bool = True,
    ) -> dict[str, Any]:
        """One-shot Route A pipeline: silently open RAW with current XMP in ACR 18.0 -> export preview/final."""
        opened = self.open_raw_with_xmp(raw_path, as_smart_object=as_smart_object)
        exported = self.export_active_document(
            output_path,
            format=format,
            max_long_edge=max_long_edge,
            jpeg_quality=jpeg_quality,
            convert_to_srgb=True,
            close_after_export=not keep_open,
        )
        return {
            "status": "ok",
            "opened": opened,
            "exported": exported,
        }

    def apply_acr_smart_filter(self, params: dict[str, Any]) -> dict[str, Any]:
        """
        Route B: Convert active layer to Smart Object (if not already) and apply
        Adobe Camera Raw Filter non-destructively via ExtendScript ActionManager.
        """
        put_lines: list[str] = []
        applied: dict[str, Any] = {}
        for k, v in params.items():
            if k not in ACR_FILTER_CHAR_KEYS or v is None:
                continue
            cid, vtype = ACR_FILTER_CHAR_KEYS[k]
            if vtype == "int":
                put_lines.append(f'desc.putInteger(charIDToTypeID("{cid}"), {int(round(float(v)))});')
                applied[k] = int(round(float(v)))
            elif vtype == "double":
                put_lines.append(f'desc.putDouble(charIDToTypeID("{cid}"), {float(v):.3f});')
                applied[k] = round(float(v), 3)
            elif vtype == "bool":
                bval = "true" if bool(v) else "false"
                put_lines.append(f'desc.putBoolean(charIDToTypeID("{cid}"), {bval});')
                applied[k] = bool(v)

        if not put_lines:
            raise ValueError(
                f"No supported ACR Filter keys provided. Supported: {sorted(ACR_FILTER_CHAR_KEYS.keys())}"
            )

        puts_js = "\n        ".join(put_lines)
        jsx = f"""
(function() {{
    var origDialogs = app.displayDialogs;
    app.displayDialogs = DialogModes.NO;
    try {{
        if (app.documents.length === 0) return "ERR|No active document";
        var doc = app.activeDocument;
        if (doc.activeLayer.kind !== LayerKind.SMARTOBJECT) {{
            executeAction(stringIDToTypeID("newPlacedLayer"), undefined, DialogModes.NO);
        }}
        var desc = new ActionDescriptor();
        {puts_js}
        executeAction(stringIDToTypeID("Adobe Camera Raw Filter"), desc, DialogModes.NO);
        return "OK|" + doc.activeLayer.name;
    }} catch (e) {{
        return "ERR|" + e.message + " (line " + e.line + ")";
    }} finally {{
        app.displayDialogs = origDialogs;
    }}
}})();
"""
        raw = self.run_extendscript(jsx)
        if raw.startswith("ERR|"):
            raise RuntimeError(raw[4:])
        return {"status": "ok", "layer": raw.split("|", 1)[1] if "|" in raw else None, "applied": applied}

    @staticmethod
    def _build_adjustment_layer_create_js(layer_type: str, params: dict[str, Any] | None = None) -> str:
        """Build ExtendScript ActionManager snippet to create a non-destructive adjustment layer."""
        ltype = layer_type.lower().strip()
        p = params or {}

        if ltype == "curves":
            channel_specs: list[tuple[str, list[Any]]] = []
            if "points" in p and p["points"]:
                channel_specs.append(("Cmps", p["points"]))
            if "red" in p and p["red"]:
                channel_specs.append(("Rd  ", p["red"]))
            if "green" in p and p["green"]:
                channel_specs.append(("Grn ", p["green"]))
            if "blue" in p and p["blue"]:
                channel_specs.append(("Bl  ", p["blue"]))
            if not channel_specs:
                channel_specs.append(("Cmps", [[0, 0], [128, 134], [255, 255]]))

            ch_blocks: list[str] = []
            for idx, (ch_cid, pts) in enumerate(channel_specs):
                pts_js = []
                for x, y in pts:
                    xv = max(0.0, min(255.0, float(x)))
                    yv = max(0.0, min(255.0, float(y)))
                    pts_js.append(
                        f"var pt_{idx} = new ActionDescriptor(); "
                        f"pt_{idx}.putDouble(charIDToTypeID('Hrzn'), {xv}); "
                        f"pt_{idx}.putDouble(charIDToTypeID('Vrtc'), {yv}); "
                        f"curvePts_{idx}.putObject(charIDToTypeID('Pnt '), pt_{idx});"
                    )
                ch_blocks.append(f"""
                var chCurve_{idx} = new ActionDescriptor();
                var chRef_{idx} = new ActionReference();
                chRef_{idx}.putEnumerated(charIDToTypeID('Chnl'), charIDToTypeID('Chnl'), charIDToTypeID('{ch_cid}'));
                chCurve_{idx}.putReference(charIDToTypeID('Chnl'), chRef_{idx});
                var curvePts_{idx} = new ActionList();
                {' '.join(pts_js)}
                chCurve_{idx}.putList(charIDToTypeID('Crv '), curvePts_{idx});
                adjList.putObject(charIDToTypeID('CrvA'), chCurve_{idx});
                """)

            return f"""
            var desc = new ActionDescriptor();
            var ref = new ActionReference();
            ref.putClass(charIDToTypeID('AdjL'));
            desc.putReference(charIDToTypeID('null'), ref);
            var adjDesc = new ActionDescriptor();
            var curveDesc = new ActionDescriptor();
            curveDesc.putEnumerated(stringIDToTypeID('presetKind'), stringIDToTypeID('presetKindType'), stringIDToTypeID('presetKindCustom'));
            var adjList = new ActionList();
            {' '.join(ch_blocks)}
            curveDesc.putList(charIDToTypeID('Adjs'), adjList);
            adjDesc.putObject(charIDToTypeID('Type'), charIDToTypeID('Crvs'), curveDesc);
            desc.putObject(charIDToTypeID('Usng'), charIDToTypeID('AdjL'), adjDesc);
            executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);
            """

        if ltype == "exposure":
            exposure = max(-20.0, min(20.0, float(p.get("exposure", 0.0))))
            offset = max(-0.5, min(0.5, float(p.get("offset", 0.0))))
            gamma = max(0.01, min(9.99, float(p.get("gamma", p.get("gamma_correction", 1.0)))))
            return f"""
            var desc = new ActionDescriptor();
            var ref = new ActionReference();
            ref.putClass(charIDToTypeID('AdjL'));
            desc.putReference(charIDToTypeID('null'), ref);
            var adjDesc = new ActionDescriptor();
            var expDesc = new ActionDescriptor();
            expDesc.putEnumerated(stringIDToTypeID('presetKind'), stringIDToTypeID('presetKindType'), stringIDToTypeID('presetKindCustom'));
            expDesc.putDouble(charIDToTypeID('Exps'), {exposure:.4f});
            expDesc.putDouble(charIDToTypeID('Ofst'), {offset:.4f});
            expDesc.putDouble(stringIDToTypeID('gammaCorrection'), {gamma:.4f});
            adjDesc.putObject(charIDToTypeID('Type'), charIDToTypeID('Exps'), expDesc);
            desc.putObject(charIDToTypeID('Usng'), charIDToTypeID('AdjL'), adjDesc);
            executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);
            """

        if ltype == "hue_saturation":
            hue = max(-180, min(180, int(round(float(p.get("hue", 0))))))
            sat = max(-100, min(100, int(round(float(p.get("saturation", 0))))))
            light = max(-100, min(100, int(round(float(p.get("lightness", 0))))))
            return f"""
            var desc = new ActionDescriptor();
            var ref = new ActionReference();
            ref.putClass(charIDToTypeID('AdjL'));
            desc.putReference(charIDToTypeID('null'), ref);
            var adjDesc = new ActionDescriptor();
            var hsDesc = new ActionDescriptor();
            hsDesc.putEnumerated(stringIDToTypeID('presetKind'), stringIDToTypeID('presetKindType'), stringIDToTypeID('presetKindCustom'));
            hsDesc.putBoolean(charIDToTypeID('Clrz'), false);
            var adjList = new ActionList();
            var item = new ActionDescriptor();
            item.putInteger(charIDToTypeID('H   '), {hue});
            item.putInteger(charIDToTypeID('Strt'), {sat});
            item.putInteger(charIDToTypeID('Lght'), {light});
            adjList.putObject(charIDToTypeID('Hst2'), item);
            hsDesc.putList(charIDToTypeID('Adjs'), adjList);
            adjDesc.putObject(charIDToTypeID('Type'), charIDToTypeID('HStr'), hsDesc);
            desc.putObject(charIDToTypeID('Usng'), charIDToTypeID('AdjL'), adjDesc);
            executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);
            """

        if ltype == "color_balance":
            sh = p.get("shadows", [0, 0, 0])
            md = p.get("midtones", [0, 0, 0])
            hi = p.get("highlights", [0, 0, 0])
            return f"""
            var desc = new ActionDescriptor();
            var ref = new ActionReference();
            ref.putClass(charIDToTypeID('AdjL'));
            desc.putReference(charIDToTypeID('null'), ref);
            var adjDesc = new ActionDescriptor();
            var cbDesc = new ActionDescriptor();
            var lSh = new ActionList(); lSh.putInteger({int(sh[0])}); lSh.putInteger({int(sh[1])}); lSh.putInteger({int(sh[2])});
            var lMd = new ActionList(); lMd.putInteger({int(md[0])}); lMd.putInteger({int(md[1])}); lMd.putInteger({int(md[2])});
            var lHi = new ActionList(); lHi.putInteger({int(hi[0])}); lHi.putInteger({int(hi[1])}); lHi.putInteger({int(hi[2])});
            cbDesc.putList(charIDToTypeID('ShdL'), lSh);
            cbDesc.putList(charIDToTypeID('MdtL'), lMd);
            cbDesc.putList(charIDToTypeID('HghL'), lHi);
            cbDesc.putBoolean(charIDToTypeID('PrsL'), true);
            adjDesc.putObject(charIDToTypeID('Type'), charIDToTypeID('ClrB'), cbDesc);
            desc.putObject(charIDToTypeID('Usng'), charIDToTypeID('AdjL'), adjDesc);
            executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);
            """

        if ltype == "solid_color":
            r = max(0, min(255, int(p.get("r", 255))))
            g = max(0, min(255, int(p.get("g", 240))))
            b = max(0, min(255, int(p.get("b", 220))))
            return f"""
            var desc = new ActionDescriptor();
            var ref = new ActionReference();
            ref.putClass(stringIDToTypeID('contentLayer'));
            desc.putReference(charIDToTypeID('null'), ref);
            var layerDesc = new ActionDescriptor();
            var colorDesc = new ActionDescriptor();
            var rgbDesc = new ActionDescriptor();
            rgbDesc.putDouble(charIDToTypeID('Rd  '), {r});
            rgbDesc.putDouble(charIDToTypeID('Grn '), {g});
            rgbDesc.putDouble(charIDToTypeID('Bl  '), {b});
            colorDesc.putObject(charIDToTypeID('Clr '), charIDToTypeID('RGBC'), rgbDesc);
            layerDesc.putObject(charIDToTypeID('Type'), stringIDToTypeID('solidColorLayer'), colorDesc);
            desc.putObject(charIDToTypeID('Usng'), stringIDToTypeID('contentLayer'), layerDesc);
            executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);
            """

        if ltype == "brightness_contrast":
            br = max(-150, min(150, int(p.get("brightness", 0))))
            co = max(-50, min(100, int(p.get("contrast", 0))))
            return f"""
            var desc = new ActionDescriptor();
            var ref = new ActionReference();
            ref.putClass(charIDToTypeID('AdjL'));
            desc.putReference(charIDToTypeID('null'), ref);
            var adjDesc = new ActionDescriptor();
            var bcDesc = new ActionDescriptor();
            bcDesc.putInteger(charIDToTypeID('Brgh'), {br});
            bcDesc.putInteger(charIDToTypeID('Cntr'), {co});
            bcDesc.putBoolean(stringIDToTypeID('useLegacy'), false);
            adjDesc.putObject(charIDToTypeID('Type'), charIDToTypeID('BrgC'), bcDesc);
            desc.putObject(charIDToTypeID('Usng'), charIDToTypeID('AdjL'), adjDesc);
            executeAction(charIDToTypeID('Mk  '), desc, DialogModes.NO);
            """

        raise ValueError(
            f"Unsupported layer_type '{layer_type}'. "
            "Choose: curves, exposure, hue_saturation, color_balance, solid_color, brightness_contrast."
        )

    @staticmethod
    def _parse_aspect_ratio(aspect_ratio: str | None) -> float | None:
        if not aspect_ratio:
            return None
        s = aspect_ratio.strip().replace("/", ":").replace("x", ":").replace("X", ":")
        if ":" in s:
            parts = [p.strip() for p in s.split(":", 1)]
            w_val, h_val = float(parts[0]), float(parts[1])
            if w_val <= 0 or h_val <= 0:
                raise ValueError(f"Invalid aspect_ratio '{aspect_ratio}': values must be positive")
            return w_val / h_val
        val = float(s)
        if val <= 0:
            raise ValueError(f"Invalid aspect_ratio '{aspect_ratio}': must be positive")
        return val

    def crop_and_straighten(
        self,
        *,
        aspect_ratio: str | None = None,
        bbox: list[float] | None = None,
        center: list[float] | None = None,
        scale: float = 1.0,
        straighten_angle: float = 0.0,
        delete_cropped_pixels: bool = False,
    ) -> dict[str, Any]:
        """
        Non-destructive crop and horizon straightening on the active Photoshop document.
        - aspect_ratio: e.g. '3:4', '4:3', '16:9', '1:1', '2:3', '3:2', '4:5'
        - bbox: normalized [x1, y1, x2, y2] in [0.0, 1.0]
        - center: normalized [cx, cy] in (0.0, 1.0) used with aspect_ratio + scale
        - scale: 0.1..1.0 fraction of maximal inscribed crop box around center
        - straighten_angle: rotation angle in degrees (-45..+45); automatically tightens crop inside
          the rotated image bounds to guarantee zero transparent/white corners.
        - delete_cropped_pixels: default False (non-destructive; unlocks Background layer if needed).
        """
        ratio_val = self._parse_aspect_ratio(aspect_ratio)
        angle = float(straighten_angle)
        if not (-45.0 <= angle <= 45.0):
            raise ValueError(f"straighten_angle must be between -45 and +45 degrees, got {angle}")
        sc = float(scale)
        if not (0.1 <= sc <= 1.0):
            raise ValueError(f"scale must be between 0.1 and 1.0, got {sc}")

        if bbox is not None:
            if len(bbox) != 4:
                raise ValueError("bbox must be a 4-element list [x1, y1, x2, y2] in [0, 1]")
            x1, y1, x2, y2 = [float(v) for v in bbox]
            if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
                raise ValueError(f"Invalid normalized bbox {bbox}: require 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1")
            bbox_js = f"[{x1:.6f}, {y1:.6f}, {x2:.6f}, {y2:.6f}]"
        else:
            bbox_js = "null"

        if center is not None:
            if len(center) != 2:
                raise ValueError("center must be a 2-element list [cx, cy] in (0, 1)")
            cx, cy = float(center[0]), float(center[1])
            if not (0.0 < cx < 1.0 and 0.0 < cy < 1.0):
                raise ValueError(f"Invalid normalized center {center}: values must be in (0, 1)")
        else:
            cx, cy = 0.5, 0.5

        if ratio_val is None and bbox is None and abs(angle) < 1e-4:
            raise ValueError("Provide at least one of aspect_ratio, bbox, or a non-zero straighten_angle.")

        ratio_js = f"{ratio_val:.8f}" if ratio_val is not None else "null"
        del_js = "true" if delete_cropped_pixels else "false"

        jsx = f"""
(function() {{
    var origDialogs = app.displayDialogs;
    var origUnits = app.preferences.rulerUnits;
    app.displayDialogs = DialogModes.NO;
    app.preferences.rulerUnits = Units.PIXELS;
    try {{
        if (app.documents.length === 0) return "ERR|No active document";
        var doc = app.activeDocument;
        var W = doc.width.as("px");
        var H = doc.height.as("px");
        var origDim = Math.round(W) + "x" + Math.round(H);

        // Unlock Background layer when preserving cropped pixels non-destructively
        var deletePixels = {del_js};
        if (!deletePixels) {{
            try {{
                if (doc.layers.length > 0) {{
                    var bottomLyr = doc.layers[doc.layers.length - 1];
                    if (bottomLyr.isBackgroundLayer) {{
                        bottomLyr.isBackgroundLayer = false;
                    }}
                }}
            }} catch(ue) {{}}
        }}

        var bbox = {bbox_js};
        var targetRatio = {ratio_js};
        var cx = {cx:.6f};
        var cy = {cy:.6f};
        var sc = {sc:.6f};
        var angle = {angle:.4f};

        var left = 0, top = 0, right = W, bottom = H;
        if (bbox !== null) {{
            left = bbox[0] * W;
            top = bbox[1] * H;
            right = bbox[2] * W;
            bottom = bbox[3] * H;
            if (targetRatio !== null) {{
                var bw0 = right - left;
                var bh0 = bottom - top;
                var bcx0 = (left + right) * 0.5;
                var bcy0 = (top + bottom) * 0.5;
                if (bw0 / bh0 > targetRatio) {{
                    bw0 = bh0 * targetRatio;
                }} else {{
                    bh0 = bw0 / targetRatio;
                }}
                left = bcx0 - bw0 * 0.5;
                right = bcx0 + bw0 * 0.5;
                top = bcy0 - bh0 * 0.5;
                bottom = bcy0 + bh0 * 0.5;
            }}
        }} else if (targetRatio !== null) {{
            var maxHW = Math.min(cx * W, (1.0 - cx) * W);
            var maxHH = Math.min(cy * H, (1.0 - cy) * H);
            var hh = Math.min(maxHH, maxHW / targetRatio) * sc;
            var hw = hh * targetRatio;
            left = cx * W - hw;
            right = cx * W + hw;
            top = cy * H - hh;
            bottom = cy * H + hh;
        }}

        // Tighten inscribed crop box when straightening so zero transparent corners appear
        if (Math.abs(angle) > 0.0001) {{
            var rad = Math.abs(angle) * Math.PI / 180.0;
            var cosA = Math.cos(rad);
            var sinA = Math.sin(rad);
            var bw = right - left;
            var bh = bottom - top;
            var bcx = (left + right) * 0.5;
            var bcy = (top + bottom) * 0.5;
            var dx = 0.5 * (bw * cosA + bh * sinA);
            var dy = 0.5 * (bw * sinA + bh * cosA);
            var availX = Math.min(bcx, W - bcx);
            var availY = Math.min(bcy, H - bcy);
            var k = Math.min(1.0, Math.min(availX / Math.max(dx, 1e-6), availY / Math.max(dy, 1e-6)));
            if (k < 1.0) {{
                var nbw = bw * k;
                var nbh = bh * k;
                left = bcx - nbw * 0.5;
                right = bcx + nbw * 0.5;
                top = bcy - nbh * 0.5;
                bottom = bcy + nbh * 0.5;
            }}
        }}

        if ((right - left) < 4 || (bottom - top) < 4) {{
            return "ERR|Computed crop rectangle is too small (<4px)";
        }}

        var cropDesc = new ActionDescriptor();
        var rectDesc = new ActionDescriptor();
        rectDesc.putUnitDouble(charIDToTypeID('Top '), charIDToTypeID('#Pxl'), top);
        rectDesc.putUnitDouble(charIDToTypeID('Left'), charIDToTypeID('#Pxl'), left);
        rectDesc.putUnitDouble(charIDToTypeID('Btom'), charIDToTypeID('#Pxl'), bottom);
        rectDesc.putUnitDouble(charIDToTypeID('Rght'), charIDToTypeID('#Pxl'), right);
        cropDesc.putObject(charIDToTypeID('T   '), charIDToTypeID('Rctn'), rectDesc);
        cropDesc.putUnitDouble(charIDToTypeID('Angl'), charIDToTypeID('#Ang'), angle);
        cropDesc.putBoolean(charIDToTypeID('Dlt '), deletePixels);
        cropDesc.putEnumerated(
            stringIDToTypeID('cropAspectRatioModeKey'),
            stringIDToTypeID('cropAspectRatioModeClass'),
            stringIDToTypeID('pureAspectRatio')
        );
        executeAction(charIDToTypeID('Crop'), cropDesc, DialogModes.NO);

        var nw = Math.round(doc.width.as("px"));
        var nh = Math.round(doc.height.as("px"));
        return "OK|" + origDim + "|" + nw + "x" + nh + "|" +
               Math.round(left) + "," + Math.round(top) + "," + Math.round(right) + "," + Math.round(bottom) + "|" +
               angle.toFixed(2) + "|" + (deletePixels ? "destructive" : "non_destructive");
    }} catch (e) {{
        return "ERR|" + e.message + " (line " + e.line + ")";
    }} finally {{
        app.preferences.rulerUnits = origUnits;
        app.displayDialogs = origDialogs;
    }}
}})();
"""
        raw = self.run_extendscript(jsx)
        if raw.startswith("ERR|"):
            raise RuntimeError(raw[4:])
        parts = raw.split("|")
        return {
            "status": "ok",
            "original_dimensions": parts[1] if len(parts) > 1 else None,
            "new_dimensions": parts[2] if len(parts) > 2 else None,
            "crop_box_px": parts[3] if len(parts) > 3 else None,
            "straighten_angle": float(parts[4]) if len(parts) > 4 else angle,
            "mode": parts[5] if len(parts) > 5 else ("destructive" if delete_cropped_pixels else "non_destructive"),
            "aspect_ratio": aspect_ratio,
        }

    def apply_local_adjustment(
        self,
        *,
        mask_target: str,
        adjustment_type: str,
        params: dict[str, Any] | None = None,
        mask_params: dict[str, Any] | None = None,
        combine_with: dict[str, Any] | None = None,
        invert_selection: bool = False,
        feather_px: float = 0.0,
        expand_px: float = 0.0,
        density: float = 100.0,
        opacity: float = 100.0,
        blend_mode: str = "NORMAL",
        name: str | None = None,
    ) -> dict[str, Any]:
        """
        Create a non-destructive masked Adjustment Layer ('curves' | 'exposure' | 'hue_saturation' |
        'color_balance' | 'brightness_contrast') using advanced Photoshop masking:
          - AI selections: 'subject', 'sky', 'subject_inverted' ('background'), 'sky_inverted' ('foreground')
          - 16-bit smooth gradients: 'linear_gradient', 'radial_gradient'
          - Halo-free tonal masks: 'luminosity' (zones: lights, lights_2, lights_3, darks, darks_2, midtones)
          - Selective color masks: 'color_range' (RGB + fuzziness OR preset reds/greens/blues/...)
          - Optional boolean mask composition via `combine_with`:
            {"mask_target": "...", "mask_params": {...}, "op": "intersect" | "subtract" | "add", "invert": false}
        """
        adj_type = adjustment_type.lower().strip()
        if adj_type not in ("curves", "exposure", "hue_saturation", "color_balance", "brightness_contrast"):
            raise ValueError(
                f"Unsupported adjustment_type '{adjustment_type}'. "
                "Choose: 'curves', 'exposure', 'hue_saturation', 'color_balance', 'brightness_contrast'."
            )

        primary_kind, primary_js = _build_mask_to_channel_js(
            mask_target=mask_target,
            mask_params=mask_params,
            invert_flag=invert_selection,
            expand_px=float(expand_px),
            channel_name="__AI_MASK_PRIMARY__",
        )

        combine_js = ""
        combine_summary = None
        if combine_with:
            c_target = str(combine_with.get("mask_target", ""))
            c_op = str(combine_with.get("op", "intersect")).strip().lower()
            op_map = {
                "intersect": "SelectionType.INTERSECT",
                "and": "SelectionType.INTERSECT",
                "subtract": "SelectionType.DIMINISH",
                "sub": "SelectionType.DIMINISH",
                "add": "SelectionType.EXTEND",
                "union": "SelectionType.EXTEND",
            }
            if c_op not in op_map:
                raise ValueError("combine_with.op must be 'intersect', 'subtract', or 'add'.")
            sel_type_js = op_map[c_op]
            c_kind, c_build_js = _build_mask_to_channel_js(
                mask_target=c_target,
                mask_params=combine_with.get("mask_params"),
                invert_flag=bool(combine_with.get("invert", False)),
                expand_px=float(combine_with.get("expand_px", 0.0)),
                channel_name="__AI_MASK_SECOND__",
            )
            combine_summary = {"mask_target": c_kind, "op": c_op}
            # Build second mask into __AI_MASK_SECOND__ FIRST, then load primary & combine via native DOM selection.load
            combine_js = f"""
            {c_build_js}
            doc.selection.load(doc.channels.getByName("__AI_MASK_PRIMARY__"), SelectionType.REPLACE, false);
            doc.selection.load(doc.channels.getByName("__AI_MASK_SECOND__"), {sel_type_js}, false);
            """

        create_js = self._build_adjustment_layer_create_js(adj_type, params)
        suffix = "_Inv" if invert_selection else ""
        comb_tag = f"_{combine_summary['op']}_{combine_summary['mask_target']}" if combine_summary else ""
        layer_name = name or f"AI_Mask_{primary_kind}{suffix}{comb_tag}_{adj_type}"
        bm = blend_mode.upper().strip()
        op = max(0.0, min(100.0, float(opacity)))
        feather = max(0.0, float(feather_px))
        dens = max(0.0, min(100.0, float(density)))

        mask_props_js = ""
        if feather > 0.05 or dens < 99.9:
            mask_props_js = f"""
            var fDesc = new ActionDescriptor();
            var fRef = new ActionReference();
            fRef.putEnumerated(charIDToTypeID('Lyr '), charIDToTypeID('Ordn'), charIDToTypeID('Trgt'));
            fDesc.putReference(charIDToTypeID('null'), fRef);
            var fProps = new ActionDescriptor();
            if ({feather:.2f} > 0.05) {{
                fProps.putUnitDouble(stringIDToTypeID('userMaskFeather'), charIDToTypeID('#Pxl'), {feather:.2f});
            }}
            if ({dens:.2f} < 99.9) {{
                fProps.putUnitDouble(stringIDToTypeID('userMaskDensity'), charIDToTypeID('#Prc'), {dens:.2f});
            }}
            fDesc.putObject(charIDToTypeID('T   '), charIDToTypeID('Lyr '), fProps);
            executeAction(charIDToTypeID('setd'), fDesc, DialogModes.NO);
            """

        jsx = f"""
(function() {{
    var origDialogs = app.displayDialogs;
    var origUnits = app.preferences.rulerUnits;
    app.displayDialogs = DialogModes.NO;
    app.preferences.rulerUnits = Units.PIXELS;
    function cleanupTempChannels(doc) {{
        var names = ["__AI_MASK_PRIMARY__", "__AI_MASK_SECOND__", "__AI_TMP_DARK__", "__AI_TMP_L__"];
        for (var k = 0; k < names.length; k++) {{
            try {{
                var ch = doc.channels.getByName(names[k]);
                ch.remove();
            }} catch(e) {{}}
        }}
    }}
    try {{
        if (app.documents.length === 0) return "ERR|No active document";
        var doc = app.activeDocument;
        cleanupTempChannels(doc);

        {primary_js}

        // Load primary channel into active selection
        var ldDesc = new ActionDescriptor();
        var ldRef1 = new ActionReference();
        ldRef1.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
        ldDesc.putReference(charIDToTypeID('null'), ldRef1);
        var ldRef2 = new ActionReference();
        ldRef2.putName(charIDToTypeID('Chnl'), "__AI_MASK_PRIMARY__");
        ldDesc.putReference(charIDToTypeID('T   '), ldRef2);
        executeAction(charIDToTypeID('setd'), ldDesc, DialogModes.NO);

        {combine_js}

        // Verify non-empty selection
        var selBounds = null;
        try {{ selBounds = doc.selection.bounds; }} catch(be) {{ selBounds = null; }}
        if (!selBounds || selBounds.length !== 4) {{
            cleanupTempChannels(doc);
            return "ERR|Final mask selection is empty after mask computation/combination.";
        }}
        var sx1 = Math.round(selBounds[0].as("px"));
        var sy1 = Math.round(selBounds[1].as("px"));
        var sx2 = Math.round(selBounds[2].as("px"));
        var sy2 = Math.round(selBounds[3].as("px"));

        // Place new adjustment layer at the top of the stack
        if (doc.layers.length > 0) {{
            doc.activeLayer = doc.layers[0];
        }}
        {create_js}
        var lyr = doc.activeLayer;
        lyr.name = {_js_str(layer_name)};
        lyr.opacity = {op:.2f};
        try {{ lyr.blendMode = BlendMode.{bm}; }} catch(bme) {{}}
        {mask_props_js}
        try {{ doc.selection.deselect(); }} catch(de3) {{}}
        cleanupTempChannels(doc);
        doc.activeChannels = doc.componentChannels;

        return "OK|" + lyr.name + "|" + lyr.opacity + "|" + lyr.blendMode.toString() + "|" +
               sx1 + "," + sy1 + "," + sx2 + "," + sy2;
    }} catch (e) {{
        try {{
            if (app.documents.length > 0) {{
                app.activeDocument.selection.deselect();
                cleanupTempChannels(app.activeDocument);
                app.activeDocument.activeChannels = app.activeDocument.componentChannels;
            }}
        }} catch(ce) {{}}
        return "ERR|" + e.message + " (line " + e.line + ")";
    }} finally {{
        app.preferences.rulerUnits = origUnits;
        app.displayDialogs = origDialogs;
    }}
}})();
"""
        raw = self.run_extendscript(jsx)
        if raw.startswith("ERR|"):
            raise RuntimeError(raw[4:])
        parts = raw.split("|")
        return {
            "status": "ok",
            "layer_name": parts[1] if len(parts) > 1 else layer_name,
            "mask_target": primary_kind,
            "combine_with": combine_summary,
            "inverted": bool(invert_selection),
            "adjustment_type": adj_type,
            "opacity": float(parts[2]) if len(parts) > 2 else op,
            "mask_density": dens,
            "mask_feather_px": feather,
            "blend_mode": parts[3] if len(parts) > 3 else bm,
            "selection_bounds_px": parts[4] if len(parts) > 4 else None,
            "non_destructive": True,
        }

    def cleanup_distractions(
        self,
        regions: list[Any],
        *,
        feather_px: float = 8.0,
        shape: str = "rect",
        color_adaptation: bool = True,
        layer_name: str = "AI_Cleanup_Distractions",
    ) -> dict[str, Any]:
        """
        Non-destructively remove edge distractions or dust spots via Content-Aware Fill.
        Accepts either a single normalized box [x1, y1, x2, y2] or a list of boxes [[x1, y1, x2, y2], ...].
        Always stamps visible pixels onto a dedicated top repair layer and masks it strictly to the
        repaired regions, keeping the underlying RAW Smart Object 100% untouched.
        """
        if not regions:
            raise ValueError("regions must be a non-empty [x1, y1, x2, y2] or list of [x1, y1, x2, y2] boxes")

        # Normalize single box vs list of boxes
        if isinstance(regions[0], (int, float)):
            boxes = [regions]
        else:
            boxes = list(regions)

        validated: list[list[float]] = []
        for idx, b in enumerate(boxes):
            if not isinstance(b, (list, tuple)) or len(b) != 4:
                raise ValueError(f"Region #{idx} must have 4 normalized coordinates [x1, y1, x2, y2], got {b}")
            x1, y1, x2, y2 = [float(v) for v in b]
            if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
                raise ValueError(
                    f"Region #{idx} out of range {b}: require 0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1"
                )
            validated.append([x1, y1, x2, y2])

        shape_clean = shape.lower().strip()
        if shape_clean not in ("rect", "ellipse"):
            raise ValueError("shape must be 'rect' or 'ellipse'")
        shape_cid = "Rctn" if shape_clean == "rect" else "Elps"
        feather = max(0.0, float(feather_px))
        color_adapt_js = "true" if color_adaptation else "false"
        boxes_json = json.dumps(validated)

        jsx = f"""
(function() {{
    var origDialogs = app.displayDialogs;
    var origUnits = app.preferences.rulerUnits;
    app.displayDialogs = DialogModes.NO;
    app.preferences.rulerUnits = Units.PIXELS;
    try {{
        if (app.documents.length === 0) return "ERR|No active document";
        var doc = app.activeDocument;
        var W = doc.width.as("px");
        var H = doc.height.as("px");
        try {{ doc.selection.deselect(); }} catch(de) {{}}

        // Create a dedicated stamped repair layer at the top so original RAW Smart Object stays untouched
        if (doc.layers.length > 0) {{
            doc.activeLayer = doc.layers[0];
        }}
        var repairLyr = doc.artLayers.add();
        repairLyr.name = {_js_str(layer_name)};
        doc.activeLayer = repairLyr;
        var stampDesc = new ActionDescriptor();
        stampDesc.putBoolean(charIDToTypeID('Dplc'), true);
        executeAction(stringIDToTypeID('mergeVisible'), stampDesc, DialogModes.NO);
        repairLyr = doc.activeLayer;
        repairLyr.name = {_js_str(layer_name)};

        var boxes = {boxes_json};
        var feather = {feather:.2f};
        var pxBoxes = [];

        for (var i = 0; i < boxes.length; i++) {{
            var b = boxes[i];
            var left = Math.max(0, Math.round(b[0] * W));
            var top = Math.max(0, Math.round(b[1] * H));
            var right = Math.min(W, Math.round(b[2] * W));
            var bottom = Math.min(H, Math.round(b[3] * H));
            if (right - left < 4) right = Math.min(W, left + 4);
            if (bottom - top < 4) bottom = Math.min(H, top + 4);
            pxBoxes.push([left, top, right, bottom]);

            // Create feathered selection for this region
            var selDesc = new ActionDescriptor();
            var selRef = new ActionReference();
            selRef.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
            selDesc.putReference(charIDToTypeID('null'), selRef);
            var bounds = new ActionDescriptor();
            bounds.putUnitDouble(charIDToTypeID('Top '), charIDToTypeID('#Pxl'), top);
            bounds.putUnitDouble(charIDToTypeID('Left'), charIDToTypeID('#Pxl'), left);
            bounds.putUnitDouble(charIDToTypeID('Btom'), charIDToTypeID('#Pxl'), bottom);
            bounds.putUnitDouble(charIDToTypeID('Rght'), charIDToTypeID('#Pxl'), right);
            selDesc.putObject(charIDToTypeID('T   '), charIDToTypeID('{shape_cid}'), bounds);
            selDesc.putUnitDouble(charIDToTypeID('Fthr'), charIDToTypeID('#Pxl'), feather);
            selDesc.putBoolean(charIDToTypeID('AntA'), true);
            executeAction(charIDToTypeID('setd'), selDesc, DialogModes.NO);

            // Content-Aware Fill on the dedicated repair layer
            var fillDesc = new ActionDescriptor();
            fillDesc.putEnumerated(charIDToTypeID('Usng'), charIDToTypeID('FlCn'), stringIDToTypeID('contentAware'));
            fillDesc.putUnitDouble(charIDToTypeID('Opct'), charIDToTypeID('#Prc'), 100.0);
            fillDesc.putEnumerated(charIDToTypeID('Md  '), charIDToTypeID('BlnM'), charIDToTypeID('Nrml'));
            fillDesc.putBoolean(stringIDToTypeID('contentAwareColorAdaptationFill'), {color_adapt_js});
            executeAction(charIDToTypeID('Fl  '), fillDesc, DialogModes.NO);
        }}

        // Build union feathered selection of all repaired regions to mask the repair layer locally
        try {{ doc.selection.deselect(); }} catch(de2) {{}}
        var maskMargin = Math.max(4, Math.round(feather * 1.5));
        for (var j = 0; j < pxBoxes.length; j++) {{
            var pb = pxBoxes[j];
            var mLeft = Math.max(0, pb[0] - maskMargin);
            var mTop = Math.max(0, pb[1] - maskMargin);
            var mRight = Math.min(W, pb[2] + maskMargin);
            var mBottom = Math.min(H, pb[3] + maskMargin);
            var mSel = new ActionDescriptor();
            var mRef = new ActionReference();
            mRef.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
            mSel.putReference(charIDToTypeID('null'), mRef);
            var mBounds = new ActionDescriptor();
            mBounds.putUnitDouble(charIDToTypeID('Top '), charIDToTypeID('#Pxl'), mTop);
            mBounds.putUnitDouble(charIDToTypeID('Left'), charIDToTypeID('#Pxl'), mLeft);
            mBounds.putUnitDouble(charIDToTypeID('Btom'), charIDToTypeID('#Pxl'), mBottom);
            mBounds.putUnitDouble(charIDToTypeID('Rght'), charIDToTypeID('#Pxl'), mRight);
            mSel.putObject(charIDToTypeID('T   '), charIDToTypeID('{shape_cid}'), mBounds);
            mSel.putUnitDouble(charIDToTypeID('Fthr'), charIDToTypeID('#Pxl'), feather);
            mSel.putBoolean(charIDToTypeID('AntA'), true);
            executeAction(charIDToTypeID(j === 0 ? 'setd' : 'AddT'), mSel, DialogModes.NO);
        }}
        var mkMask = new ActionDescriptor();
        mkMask.putClass(charIDToTypeID('Nw  '), charIDToTypeID('Chnl'));
        var atRef = new ActionReference();
        atRef.putEnumerated(charIDToTypeID('Chnl'), charIDToTypeID('Chnl'), charIDToTypeID('Msk '));
        mkMask.putReference(charIDToTypeID('At  '), atRef);
        mkMask.putEnumerated(charIDToTypeID('Usng'), charIDToTypeID('UsrM'), charIDToTypeID('RvlS'));
        executeAction(charIDToTypeID('Mk  '), mkMask, DialogModes.NO);
        try {{ doc.selection.deselect(); }} catch(de3) {{}}

        return "OK|" + repairLyr.name + "|" + pxBoxes.length + "|" + shape_label;
    }} catch (e) {{
        try {{ app.activeDocument.selection.deselect(); }} catch(ce) {{}}
        return "ERR|" + e.message + " (line " + e.line + ")";
    }} finally {{
        app.preferences.rulerUnits = origUnits;
        app.displayDialogs = origDialogs;
    }}
}})();
""".replace("shape_label", _js_str(shape_clean))
        raw = self.run_extendscript(jsx)
        if raw.startswith("ERR|"):
            raise RuntimeError(raw[4:])
        parts = raw.split("|")
        return {
            "status": "ok",
            "layer_name": parts[1] if len(parts) > 1 else layer_name,
            "regions_cleaned": int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else len(validated),
            "shape": shape_clean,
            "feather_px": feather,
            "color_adaptation": color_adaptation,
            "non_destructive": True,
        }

    def add_adjustment_layer(
        self,
        layer_type: str,
        *,
        name: str | None = None,
        opacity: float = 100.0,
        blend_mode: str = "NORMAL",
        params: dict[str, Any] | None = None,
        radial_mask: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Add a non-destructive Photoshop Adjustment Layer (curves, exposure, hue_saturation, color_balance,
        brightness_contrast, solid_color) with optional feathered elliptical mask.
        radial_mask example: {"cx": 0.5, "cy": 0.45, "rx": 0.35, "ry": 0.4, "feather_px": 180, "invert": false}
        """
        ltype = layer_type.lower().strip()
        layer_name = name or f"AI_{ltype}"
        bm = blend_mode.upper().strip()
        create_js = self._build_adjustment_layer_create_js(ltype, params)

        mask_js = ""
        if radial_mask:
            cx = float(radial_mask.get("cx", 0.5))
            cy = float(radial_mask.get("cy", 0.45))
            rx = float(radial_mask.get("rx", 0.35))
            ry = float(radial_mask.get("ry", 0.35))
            feather = float(radial_mask.get("feather_px", 150.0))
            invert = "true" if radial_mask.get("invert", False) else "false"
            mask_js = f"""
            var dw = doc.width.as("px");
            var dh = doc.height.as("px");
            var top = Math.max(0, ({cy} - {ry}) * dh);
            var left = Math.max(0, ({cx} - {rx}) * dw);
            var bottom = Math.min(dh, ({cy} + {ry}) * dh);
            var right = Math.min(dw, ({cx} + {rx}) * dw);
            // Delete default white mask first
            try {{
                var delRef = new ActionReference();
                delRef.putEnumerated(charIDToTypeID('Chnl'), charIDToTypeID('Chnl'), charIDToTypeID('Msk '));
                var delDesc = new ActionDescriptor();
                delDesc.putReference(charIDToTypeID('null'), delRef);
                executeAction(charIDToTypeID('Dlt '), delDesc, DialogModes.NO);
            }} catch(me) {{}}
            // Elliptical marquee selection + feather
            var selDesc = new ActionDescriptor();
            var selRef = new ActionReference();
            selRef.putProperty(charIDToTypeID('Chnl'), charIDToTypeID('fsel'));
            selDesc.putReference(charIDToTypeID('null'), selRef);
            var bounds = new ActionDescriptor();
            bounds.putUnitDouble(charIDToTypeID('Top '), charIDToTypeID('#Pxl'), top);
            bounds.putUnitDouble(charIDToTypeID('Left'), charIDToTypeID('#Pxl'), left);
            bounds.putUnitDouble(charIDToTypeID('Btom'), charIDToTypeID('#Pxl'), bottom);
            bounds.putUnitDouble(charIDToTypeID('Rght'), charIDToTypeID('#Pxl'), right);
            selDesc.putObject(charIDToTypeID('T   '), charIDToTypeID('Elps'), bounds);
            selDesc.putUnitDouble(charIDToTypeID('Fthr'), charIDToTypeID('#Pxl'), {feather});
            selDesc.putBoolean(charIDToTypeID('AntA'), true);
            executeAction(charIDToTypeID('setd'), selDesc, DialogModes.NO);
            if ({invert}) {{ doc.selection.invert(); }}
            // Add layer mask from selection
            var mkMask = new ActionDescriptor();
            mkMask.putClass(charIDToTypeID('Nw  '), charIDToTypeID('Chnl'));
            var atRef = new ActionReference();
            atRef.putEnumerated(charIDToTypeID('Chnl'), charIDToTypeID('Chnl'), charIDToTypeID('Msk '));
            mkMask.putReference(charIDToTypeID('At  '), atRef);
            mkMask.putEnumerated(charIDToTypeID('Usng'), charIDToTypeID('UsrM'), charIDToTypeID('RvlS'));
            executeAction(charIDToTypeID('Mk  '), mkMask, DialogModes.NO);
            doc.selection.deselect();
            """

        jsx = f"""
(function() {{
    var origDialogs = app.displayDialogs;
    app.displayDialogs = DialogModes.NO;
    try {{
        if (app.documents.length === 0) return "ERR|No active document";
        var doc = app.activeDocument;
        {create_js}
        var lyr = doc.activeLayer;
        lyr.name = {_js_str(layer_name)};
        lyr.opacity = {max(0.0, min(100.0, float(opacity)))};
        try {{ lyr.blendMode = BlendMode.{bm}; }} catch(be) {{}}
        {mask_js}
        return "OK|" + lyr.name + "|" + lyr.opacity + "|" + lyr.blendMode.toString();
    }} catch (e) {{
        return "ERR|" + e.message + " (line " + e.line + ")";
    }} finally {{
        app.displayDialogs = origDialogs;
    }}
}})();
"""
        raw = self.run_extendscript(jsx)
        if raw.startswith("ERR|"):
            raise RuntimeError(raw[4:])
        parts = raw.split("|")
        return {
            "status": "ok",
            "layer_name": parts[1] if len(parts) > 1 else layer_name,
            "opacity": parts[2] if len(parts) > 2 else opacity,
            "blend_mode": parts[3] if len(parts) > 3 else bm,
            "has_radial_mask": bool(radial_mask),
        }

    def get_document_info(self) -> dict[str, Any]:
        """Return active document dimensions, color profile, bit depth, and layer tree summary."""
        jsx = r"""
(function() {
    if (app.documents.length === 0) return "EMPTY";
    var doc = app.activeDocument;
    var layers = [];
    for (var i = 0; i < doc.layers.length; i++) {
        var l = doc.layers[i];
        layers.push(l.name + ":" + (l.visible ? "vis" : "hid") + ":" + Math.round(l.opacity) + "%:" + l.blendMode.toString());
    }
    var prof = "";
    try { prof = doc.colorProfileName; } catch(e) { prof = "untagged"; }
    return "OK|" + doc.name + "|" + Math.round(doc.width.as("px")) + "x" + Math.round(doc.height.as("px")) +
           "|" + doc.bitsPerChannel.toString() + "|" + prof + "|" + layers.join(";");
})();
"""
        raw = self.run_extendscript(jsx)
        if raw == "EMPTY":
            return {"status": "no_active_document"}
        parts = raw.split("|", 5)
        return {
            "status": "ok",
            "name": parts[1] if len(parts) > 1 else None,
            "dimensions": parts[2] if len(parts) > 2 else None,
            "bits_per_channel": parts[3] if len(parts) > 3 else None,
            "color_profile": parts[4] if len(parts) > 4 else None,
            "layers": parts[5].split(";") if len(parts) > 5 and parts[5] else [],
        }

    def close_active_document(self) -> dict[str, Any]:
        """Close the active document without saving (preserves original RAW untouched)."""
        jsx = r"""
(function() {
    if (app.documents.length === 0) return "EMPTY";
    var name = app.activeDocument.name;
    app.activeDocument.close(SaveOptions.DONOTSAVECHANGES);
    return "OK|" + name;
})();
"""
        raw = self.run_extendscript(jsx)
        return {"status": "ok", "closed": raw}
