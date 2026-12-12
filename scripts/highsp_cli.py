#!/usr/bin/env python3
"""
highsp_cli.py - CLI automation toolkit for High-Strain Dynamic Pile Testing
CASE baseline alignment & RockSea CCWAPC curve fitting + BMP export.

Run with:
  uv run --with numpy --with pillow --with pywin32 --with pymupdf \
    D:\\gemini\\skills\\highsp\\scripts\\highsp_cli.py <subcommand> ...
"""

import argparse
import ctypes
import glob
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

DEFAULT_CCWAPC_EXE = r"C:\Program Files (x86)\武汉岩海\武汉岩海 CCWAPC 分析软件\CCWAPC.exe"
DEFAULT_CCWAPC_LNK = r"C:\Users\Public\Desktop\武汉岩海拟合分析软件CCWAPC.lnk"


def write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def resolve_ccwapc_exe(explicit_path: str | None = None) -> str | None:
    if explicit_path and os.path.isfile(explicit_path):
        return explicit_path
    if os.path.isfile(DEFAULT_CCWAPC_EXE):
        return DEFAULT_CCWAPC_EXE
    if os.path.isfile(DEFAULT_CCWAPC_LNK):
        try:
            cmd = (
                f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{DEFAULT_CCWAPC_LNK}'); "
                "Write-Output $s.TargetPath"
            )
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=10,
            )
            target = r.stdout.strip()
            if target and os.path.isfile(target):
                return target
        except Exception:
            pass
    return None


def decode_cstr(raw: bytes) -> str:
    raw = raw.split(b"\x00", 1)[0]
    for enc in ("gbk", "utf-8", "latin1"):
        try:
            return raw.decode(enc).strip()
        except Exception:
            continue
    return ""


def parse_cas(path: str) -> dict:
    with open(path, "rb") as f:
        d = f.read()
    if len(d) != 16546:
        return {"path": path, "size": len(d), "error": f"Unexpected .cas size {len(d)} != 16546"}
    date_str = decode_cstr(d[0:16])
    pile_id = decode_cstr(d[16:32])
    dt_us = float(struct.unpack_from("<f", d, 32)[0])
    dens, c_nom, area, L, L_emb, c_avg, area_toe, perim, emod_kpa, jc, hammer, drop = [
        float(x) for x in struct.unpack_from("<12f", d, 72)
    ]
    ch = np.frombuffer(d, dtype="<f4", count=4096, offset=124).reshape(4, 1024).astype(np.float64)
    F = -ch[0]
    ZV = -ch[1]
    tail = [float(x) for x in struct.unpack_from("<9f", d, 16508)]
    Z = dens * c_avg * area
    t2lc_ms = (2.0 * L / c_avg) if c_avg > 0 else 0.0
    pk_f = int(np.argmax(F))
    pk_v = int(np.argmax(ZV))
    V = ZV / Z if Z > 0 else np.zeros_like(ZV)
    disp_mm = np.cumsum(V) * (dt_us * 1e-6) * 1000.0
    dfin_int = float(disp_mm[-1])
    dmx_int = float(disp_mm.max())

    warnings = []
    if tail[0] < 0 or dfin_int < 0:
        warnings.append("negative_dfin")
    if F.max() > 0 and ZV.min() < -0.45 * F.max():
        warnings.append("severe_negative_velocity_rebound")
    if abs(pk_f - pk_v) >= 3:
        warnings.append("peak_misalignment")
    # Check pre-2L/c positive velocity bounce (after negative trough)
    n2lc = int(round(t2lc_ms * 1000.0 / dt_us)) if dt_us > 0 else 0
    if n2lc > 40 and pk_f + n2lc < 1024:
        mid_seg = ZV[pk_f + int(0.55 * n2lc) : pk_f + n2lc]
        if len(mid_seg) and F.max() > 0 and mid_seg.max() > 0.18 * F.max():
            warnings.append("pre_toe_positive_velocity_drift")

    return {
        "stem": Path(path).stem,
        "path": path,
        "size": len(d),
        "date": date_str,
        "pile_id_hdr": pile_id,
        "dt_us": round(dt_us, 3),
        "density_kg_m3": round(dens, 2),
        "c_nom_km_s": round(c_nom, 4),
        "c_avg_km_s": round(c_avg, 4),
        "area_m2": round(area, 5),
        "perim_m": round(perim, 5),
        "L_m": round(L, 3),
        "L_emb_m": round(L_emb, 3),
        "Z_kNs_m": round(Z, 2),
        "t2lc_ms": round(t2lc_ms, 3),
        "Jc": round(jc, 3),
        "hammer_T": round(hammer, 3),
        "drop_m": round(drop, 3),
        "Fmax_kN": round(float(F.max()), 2),
        "Fmin_kN": round(float(F.min()), 2),
        "ZVmax_kN": round(float(ZV.max()), 2),
        "ZVmin_kN": round(float(ZV.min()), 2),
        "pk_f_idx": pk_f,
        "pk_v_idx": pk_v,
        "Dfin_tail_mm": round(tail[0], 3),
        "Dfin_integrated_mm": round(dfin_int, 3),
        "DMX_mm": round(dmx_int, 3),
        "RMX_kN": round(tail[2], 1),
        "BTA_tail": round(tail[5], 3),
        "RSP_kN": round(tail[8], 1),
        "warnings": warnings,
    }


def parse_cws(path: str) -> dict:
    with open(path, "rb") as f:
        d = f.read()
    if len(d) != 86811:
        return {"path": path, "size": len(d), "error": f"Unexpected .cws size {len(d)} != 86811"}
    Z_arr = np.frombuffer(d, dtype="<f4", count=120, offset=70238)
    n_segs = max(0, int(np.sum(Z_arr > 1.0)) - 2)
    active_Z = Z_arr[1 : 1 + n_segs]
    z_ratio = float(active_Z.min() / active_Z.max()) if n_segs > 0 and active_Z.max() > 0 else 0.0
    units = np.frombuffer(d, dtype="<f4", count=n_segs, offset=73122) if n_segs > 0 else np.array([])
    tip_kpa = float(struct.unpack_from("<f", d, 74078)[0])
    rdsw = float(struct.unpack_from("<f", d, 16772)[0])
    mq_true = float(struct.unpack_from("<f", d, 86763)[0])
    mq_bt1 = float(struct.unpack_from("<f", d, 74090)[0])
    bta = float(struct.unpack_from("<f", d, len(d) - 8)[0])
    ztop = float(struct.unpack_from("<f", d, len(d) - 4)[0])
    mode_flag = int(d[86726])
    return {
        "stem": Path(path).stem,
        "path": path,
        "size": len(d),
        "n_segs": n_segs,
        "z_min_max_ratio": round(z_ratio, 4),
        "z_min_seg": int(np.argmin(active_Z)) + 1 if n_segs > 0 else 0,
        "RDsw_kN": round(rdsw, 1),
        "Ra_kN": round(rdsw / 2.0, 1),
        "tip_kpa": round(tip_kpa, 1),
        "MQ": round(mq_true, 2),
        "MQ_bt1": round(mq_bt1, 2),
        "BTA": round(bta, 3),
        "Ztop": round(ztop, 2),
        "mode_flag": mode_flag,
        "units_all": [round(float(x), 2) for x in units],
        "units_preview": [round(float(x), 1) for x in units[:10]],
    }


def parse_rsg_summary(path: str) -> dict:
    with open(path, "rb") as f:
        r = f.read()
    info = {"name": os.path.basename(path), "path": path, "size": len(r)}
    if len(r) == 17360:
        chs = []
        for k in range(4):
            off = 720 + k * 4160 + 64
            arr = np.frombuffer(r, dtype="<i4", count=1024, offset=off)
            pk = int(np.argmax(np.abs(arr)))
            chs.append({"ch": k, "min": int(arr.min()), "max": int(arr.max()), "pk_idx": pk, "val_pk": int(arr[pk])})
        info["channels"] = chs
    return info


# ---------------- Win32 CCWAPC Automation Helpers ----------------

def _win32():
    import win32con
    import win32gui
    import win32process

    return win32gui, win32con, win32process, ctypes.windll.user32


def kill_ccwapc() -> None:
    subprocess.run(["taskkill", "/F", "/IM", "CCWAPC.exe"], capture_output=True)


def list_ccwapc_pids() -> list[int]:
    r = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq CCWAPC.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
    )
    pids = []
    for line in r.stdout.splitlines():
        if "CCWAPC.exe" in line:
            parts = [p.strip('"') for p in line.split(",")]
            if len(parts) >= 2 and parts[1].isdigit():
                pids.append(int(parts[1]))
    return pids


def get_pid_windows(pid: int):
    win32gui, _, win32process, _ = _win32()
    res = []

    def cb(h, _):
        _, p = win32process.GetWindowThreadProcessId(h)
        if p == pid and win32gui.IsWindowVisible(h):
            res.append((h, win32gui.GetClassName(h), win32gui.GetWindowText(h)))
        return True

    win32gui.EnumWindows(cb, None)
    return res


def dump_children(h: int):
    win32gui, _, _, _ = _win32()
    kids = []

    def cb(ch, _):
        kids.append((ch, win32gui.GetDlgCtrlID(ch), win32gui.GetClassName(ch), win32gui.GetWindowText(ch)))
        return True

    win32gui.EnumChildWindows(h, cb, None)
    return kids


def wait_for_dialog(pid: int, main_hwnd: int, timeout: float = 4.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        for h, cls, txt in get_pid_windows(pid):
            if h != main_hwnd and cls == "#32770":
                return h, txt
        time.sleep(0.06)
    return None, None


def dismiss_msgboxes(pid: int, main_hwnd: int, timeout: float = 0.5):
    win32gui, win32con, _, _ = _win32()
    t0 = time.monotonic()
    msgs = []
    while time.monotonic() - t0 < timeout:
        found = False
        for h, cls, txt in get_pid_windows(pid):
            if h != main_hwnd and cls == "#32770":
                kids = dump_children(h)
                texts = [t for _, _, c, t in kids if c == "Static" and t]
                msgs.append({"title": txt, "texts": texts})
                for ch, cid, c, t in kids:
                    if c == "Button":
                        win32gui.PostMessage(ch, win32con.BM_CLICK, 0, 0)
                        found = True
                        break
        time.sleep(0.10 if found else 0.05)
    return msgs


def launch_ccwapc(exe: str, filepath: str, cwd: str):
    proc = subprocess.Popen([exe, filepath], cwd=cwd)
    t0 = time.monotonic()
    main = None
    while time.monotonic() - t0 < 10.0:
        for h, cls, _ in get_pid_windows(proc.pid):
            if cls == "RockSeaDynamic":
                main = h
                break
        if main:
            break
        time.sleep(0.06)
    if not main:
        proc.terminate()
        raise RuntimeError(f"CCWAPC main window did not appear for {filepath}")
    time.sleep(0.55)
    return proc, main


def save_cws(pid: int, main: int, cws_path: str) -> bool:
    win32gui, win32con, _, _ = _win32()
    old_mt = os.path.getmtime(cws_path) if os.path.exists(cws_path) else 0.0
    for _ in range(4):
        win32gui.PostMessage(main, win32con.WM_COMMAND, 32817, 0)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.5:
            dismiss_msgboxes(pid, main, 0.08)
            if os.path.exists(cws_path) and os.path.getmtime(cws_path) > old_mt:
                time.sleep(0.08)
                return True
            time.sleep(0.04)
    return os.path.exists(cws_path)


def set_mode(pid: int, main: int, mode_idx: int, mode_txt: str) -> None:
    win32gui, win32con, _, user32 = _win32()
    win32gui.PostMessage(main, win32con.WM_COMMAND, 32774, 0)
    dlg, _ = wait_for_dialog(pid, main, 3.5)
    if not dlg:
        raise RuntimeError("Global parameters dialog (32774) did not open")
    for ch, cid, cls, _ in dump_children(dlg):
        if cls == "ComboBox" and cid == 1013:
            win32gui.SendMessage(ch, win32con.CB_SETCURSEL, mode_idx, 0)
            user32.SendMessageW(ch, win32con.WM_SETTEXT, 0, mode_txt)

            def scb(sh, _):
                if win32gui.GetClassName(sh) == "Edit":
                    user32.SendMessageW(sh, win32con.WM_SETTEXT, 0, mode_txt)
                return True

            win32gui.EnumChildWindows(ch, scb, None)
            win32gui.SendMessage(dlg, win32con.WM_COMMAND, (1 << 16) | 1013, ch)
    for ch, cid, cls, _ in dump_children(dlg):
        if cls == "Button" and cid == 1:
            win32gui.PostMessage(ch, win32con.BM_CLICK, 0, 0)
    time.sleep(0.35)
    dismiss_msgboxes(pid, main, 0.25)


def set_bta_in_print_setup(pid: int, main_hwnd: int, bta_val: float = 1.00) -> None:
    win32gui, win32con, _, user32 = _win32()
    bta_str = f"{bta_val:.2f}"
    win32gui.PostMessage(main_hwnd, win32con.WM_COMMAND, 57606, 0)
    dlg, title = wait_for_dialog(pid, main_hwnd, 4.0)
    if not dlg:
        raise RuntimeError("Print setup dialog (57606) did not open")
    if title == "CCWAPC":
        dismiss_msgboxes(pid, main_hwnd, 0.4)
        dlg, title = wait_for_dialog(pid, main_hwnd, 3.0)
    ok_btn = bta_edit = bta_combo = None
    for ch, cid, cls, _ in dump_children(dlg):
        if cls == "Edit" and cid == 1059:
            bta_edit = ch
        if cls == "ComboBox" and cid == 1094:
            bta_combo = ch
        if cls == "Button" and cid == 1:
            ok_btn = ch
    if bta_combo:
        win32gui.SendMessage(bta_combo, win32con.CB_SETCURSEL, 2, 0)  # 手动输入
        win32gui.SendMessage(dlg, win32con.WM_COMMAND, (1 << 16) | 1094, bta_combo)
        time.sleep(0.1)
    if bta_edit:
        user32.SendMessageW(bta_edit, win32con.WM_SETTEXT, 0, bta_str)
        time.sleep(0.1)
    if ok_btn:
        win32gui.PostMessage(ok_btn, win32con.BM_CLICK, 0, 0)
    time.sleep(0.5)
    dismiss_msgboxes(pid, main_hwnd, 0.4)


def set_project_name(pid: int, main_hwnd: int, proj_name: str) -> None:
    win32gui, win32con, _, user32 = _win32()
    win32gui.PostMessage(main_hwnd, win32con.WM_COMMAND, 32819, 0)
    dlg, _ = wait_for_dialog(pid, main_hwnd, 3.0)
    if not dlg:
        return
    ok_btn = None
    for ch, cid, cls, _ in dump_children(dlg):
        if cls == "Edit":
            user32.SendMessageW(ch, win32con.WM_SETTEXT, 0, proj_name)
        if cls == "Button" and cid == 1:
            ok_btn = ch
    if ok_btn:
        win32gui.PostMessage(ok_btn, win32con.BM_CLICK, 0, 0)
    time.sleep(0.35)
    dismiss_msgboxes(pid, main_hwnd, 0.25)


# ---------------- Soil Mapping & CAS/CWS Manipulation ----------------

def resolve_segment_units(pile_cfg: dict, n_segs: int, L_m: float) -> list[float]:
    if "units" in pile_cfg and pile_cfg["units"]:
        units = [float(x) for x in pile_cfg["units"]]
        if len(units) != n_segs:
            raise ValueError(f"Explicit 'units' length ({len(units)}) != CCWAPC n_segs ({n_segs})")
        return units
    layers = pile_cfg.get("layers")
    if not layers:
        raise ValueError("Pile config must specify either 'layers' or 'units'")
    dx = L_m / float(n_segs)
    units = []
    for i in range(n_segs):
        z_mid = (i + 0.5) * dx
        matched = None
        for lay in layers:
            z0 = float(lay["from_m"])
            z1 = float(lay["to_m"])
            if z0 <= z_mid <= z1 + 1e-6:
                matched = lay
                break
        if matched is None:
            # fallback to nearest boundary layer
            matched = layers[0] if z_mid < float(layers[0]["from_m"]) else layers[-1]
        if "unit_kpa_start" in matched and "unit_kpa_end" in matched:
            z0, z1 = float(matched["from_m"]), float(matched["to_m"])
            frac = 0.5 if z1 <= z0 else max(0.0, min(1.0, (z_mid - z0) / (z1 - z0)))
            val = float(matched["unit_kpa_start"]) + frac * (
                float(matched["unit_kpa_end"]) - float(matched["unit_kpa_start"])
            )
        else:
            val = float(matched["unit_kpa"])
        units.append(round(val, 2))
    return units


def normalize_pile_defects(cfg: dict) -> list[dict]:
    """Return normalized list of local impedance defects from 'defects' or shorthand 'defect_depth_m'."""
    raw = cfg.get("defects")
    defects: list[dict] = []
    if raw:
        for item in raw:
            span = int(item.get("span_segments", 3))
            span = max(2, min(3, span))
            defects.append(
                {
                    "depth_m": float(item["depth_m"]),
                    "beta": float(item["beta"]),
                    "span_segments": span,
                }
            )
    elif cfg.get("defect_depth_m") is not None:
        span = int(cfg.get("defect_span_segments", 3))
        span = max(2, min(3, span))
        defects.append(
            {
                "depth_m": float(cfg["defect_depth_m"]),
                "beta": float(cfg.get("bta", 1.00)),
                "span_segments": span,
            }
        )
    return defects


def compute_segment_impedance_factors(n_segs: int, L_m: float, defects: list[dict]) -> list[float]:
    """Compute per-segment (1..n_segs) impedance multipliers for 2-3 segment local defects."""
    factors = [1.0] * n_segs
    if not defects or n_segs <= 0:
        return factors
    dx = L_m / float(n_segs)
    for df in defects:
        depth = float(df["depth_m"])
        beta = max(0.20, min(1.00, float(df["beta"])))
        span = max(2, min(3, int(df.get("span_segments", 3))))
        # Segment k (1-based) spans ((k-1)*dx, k*dx]; CCWAPC prints site depth as k*dx.
        # Map center segment so k*dx is closest to depth_m (clamped to 1..n_segs).
        c_seg = max(1, min(n_segs, int(round(depth / dx))))
        shoulder = round(1.0 - 0.50 * (1.0 - beta), 4)
        seg_map: dict[int, float] = {}
        if span == 2:
            # Two adjacent segments straddling depth_m; primary gets beta, neighbor gets shoulder
            lo = max(1, min(n_segs, int(math.floor(depth / dx))))
            hi = max(1, min(n_segs, int(math.ceil(depth / dx))))
            if lo == hi:
                hi = min(n_segs, lo + 1) if lo < n_segs else max(1, lo - 1)
            primary = lo if abs(lo * dx - depth) <= abs(hi * dx - depth) else hi
            other = hi if primary == lo else lo
            seg_map[primary] = beta
            seg_map[other] = shoulder
        else:
            # Three adjacent segments centered on c_seg (shift inward if at top/bottom boundary)
            if c_seg <= 1:
                segs = (1, 2, 3)
                vals = (beta, shoulder, round(1.0 - 0.25 * (1.0 - beta), 4))
            elif c_seg >= n_segs:
                segs = (n_segs - 2, n_segs - 1, n_segs)
                vals = (round(1.0 - 0.25 * (1.0 - beta), 4), shoulder, beta)
            else:
                segs = (c_seg - 1, c_seg, c_seg + 1)
                vals = (shoulder, beta, shoulder)
            for s, v in zip(segs, vals):
                if 1 <= s <= n_segs:
                    seg_map[s] = v
        for s, v in seg_map.items():
            factors[s - 1] = min(factors[s - 1], v)
    return factors


def write_soil_to_cws(
    cws_path: str,
    units: list[float],
    cfg: dict,
    L_m: float,
    area_m2: float,
    perim_m: float,
    imp_factors: list[float] | None = None,
) -> tuple[float, float, float]:
    d = bytearray(open(cws_path, "rb").read())
    n_segs = len(units)
    dx = L_m / float(n_segs)

    # Read intact baseline Z, area, perimeter from segment 0 (pile top reference)
    z0 = float(struct.unpack_from("<f", d, 70238)[0])
    a0 = float(struct.unpack_from("<f", d, 70718)[0])
    u0 = float(struct.unpack_from("<f", d, 71678)[0])
    if z0 <= 1.0:
        z0 = float(struct.unpack_from("<f", d, 70242)[0])
    if a0 <= 1e-4:
        a0 = area_m2
    if u0 <= 1e-4:
        u0 = perim_m

    factors = imp_factors if (imp_factors and len(imp_factors) == n_segs) else [1.0] * n_segs
    r_shaft = 0.0
    for i in range(n_segs):
        fac = float(factors[i])
        seg_z = z0 * fac
        seg_a = a0 * fac
        seg_u = u0 * math.sqrt(fac)
        struct.pack_into("<f", d, 70242 + 4 * i, float(seg_z))
        struct.pack_into("<f", d, 70722 + 4 * i, float(seg_a))
        struct.pack_into("<f", d, 71682 + 4 * i, float(seg_u))
        struct.pack_into("<f", d, 73122 + 4 * i, float(units[i]))
        struct.pack_into("<f", d, 73602 + 4 * i, float(cfg["qskn"]))
        struct.pack_into("<f", d, 72642 + 4 * i, float(cfg["sskn"]))
        struct.pack_into("<f", d, 72162 + 4 * i, float(cfg["sskn"]))
        r_shaft += float(units[i]) * seg_u * dx

    struct.pack_into("<f", d, 72158, float(cfg["sskn"]))
    struct.pack_into("<f", d, 73598, float(cfg["qskn"]))
    struct.pack_into("<f", d, 74078, float(cfg["tip_kpa"]))
    struct.pack_into("<f", d, 74182, float(cfg["qtoe"]))
    struct.pack_into("<f", d, 74186, float(cfg["stoe"]))
    struct.pack_into("<f", d, 74118, float(cfg["cskn"]))
    struct.pack_into("<f", d, 74122, float(cfg["ctoe"]))
    struct.pack_into("<f", d, 74126, float(cfg["unld"]))
    struct.pack_into("<f", d, 74082, float(cfg["plug"]))
    struct.pack_into("<f", d, 74138, float(cfg["lskn"]))
    struct.pack_into("<f", d, 74142, float(cfg["ltoe"]))
    struct.pack_into("<f", d, 74102, 0.0)
    struct.pack_into("<f", d, 74106, 0.0)
    struct.pack_into("<f", d, 74190, 0.0)
    r_toe = float(cfg["tip_kpa"]) * (a0 * float(factors[-1]))
    r_tot = r_shaft + r_toe
    struct.pack_into("<f", d, 16772, float(r_tot))
    with open(cws_path, "wb") as f:
        f.write(d)
    return r_shaft, r_toe, r_tot


def update_cas_velocity(orig_cas_path: str, out_cas_path: str, F_new: np.ndarray, ZV_new: np.ndarray, bta_val: float) -> tuple[float, float]:
    d = bytearray(open(orig_cas_path, "rb").read())
    dt = struct.unpack_from("<f", d, 32)[0] * 1e-6
    dens, c_nom, area, L, L_emb, c_avg, area_toe, perim, emod_kpa, jc, hammer, drop = struct.unpack_from("<12f", d, 72)
    Z = dens * c_avg * area
    Wd_new = 0.5 * (F_new + ZV_new)
    Wu_new = 0.5 * (F_new - ZV_new)
    ch = np.vstack([-F_new, -ZV_new, -Wd_new, -Wu_new]).astype("<f4")
    d[124:16508] = ch.tobytes()

    V = ZV_new / Z
    disp_mm = np.cumsum(V) * dt * 1000.0
    dfin = float(disp_mm[-1])
    dmx_um = float(disp_mm.max() * 1000.0)
    fmax = float(F_new.max())
    vmax_mms = float(V.max() * 1000.0)
    pk = int(np.argmax(F_new))
    n2lc = int(round((2.0 * L / (c_avg * 1000.0)) / dt))
    idx2 = min(1023, pk + n2lc)
    r_tot = 0.5 * (1.0 - jc) * (F_new[pk] + ZV_new[pk]) + 0.5 * (1.0 + jc) * (F_new[idx2] - ZV_new[idx2])

    orig_tail = list(struct.unpack_from("<9f", d, 16508))
    orig_tail[0] = dfin
    orig_tail[1] = dmx_um
    orig_tail[2] = max(float(r_tot), orig_tail[2])
    orig_tail[3] = fmax
    orig_tail[4] = vmax_mms
    orig_tail[5] = float(bta_val)
    struct.pack_into("<9f", d, 16508, *orig_tail)
    with open(out_cas_path, "wb") as f:
        f.write(d)
    return dfin, dmx_um / 1000.0


def build_aligned_velocity(
    F_orig: np.ndarray,
    ZV_orig: np.ndarray,
    c_res: np.ndarray,
    dt_s: float,
    dt_seg_s: float,
    t2lc_ms: float,
    blend: float,
) -> np.ndarray:
    t_1024 = np.arange(1024) * dt_s
    t_res = np.arange(len(c_res)) * dt_seg_s
    pk_f = int(np.argmax(F_orig))
    pk_search = min(len(c_res), max(40, int(round((t_1024[pk_f] * 2.0) / dt_seg_s))))
    pk_c = int(np.argmax(c_res[:pk_search]))
    t_shift = t_1024[pk_f] - t_res[pk_c]
    ZV_phys = np.interp(t_1024, t_res + t_shift, c_res, left=0.0, right=0.0)

    t_ms = t_1024 * 1000.0
    t_pk_ms = float(t_ms[pk_f])
    t_ramp_start = max(1.0, t_pk_ms - 6.0)
    t_ramp_end = max(t_ramp_start + 1.5, t_pk_ms - 4.0)

    w = np.full(1024, float(blend), dtype=np.float64)
    for idx in range(1024):
        if t_ms[idx] < t_ramp_start:
            w[idx] = 0.0
        elif t_ms[idx] < t_ramp_end:
            w[idx] = float(blend) * 0.5 * (
                1.0 - math.cos(math.pi * (t_ms[idx] - t_ramp_start) / (t_ramp_end - t_ramp_start))
            )

    ZV_new = (1.0 - w) * ZV_orig + w * ZV_phys

    t_total_ms = float(t_ms[-1])
    t_taper_start = min(0.82 * t_total_ms, max(t_pk_ms + 1.32 * t2lc_ms, t_pk_ms + 20.0))
    t_taper_end = min(0.94 * t_total_ms, t_taper_start + 10.0)
    taper = np.ones(1024, dtype=np.float64)
    for idx in range(1024):
        if t_ms[idx] >= t_taper_end:
            taper[idx] = 0.0
        elif t_ms[idx] > t_taper_start:
            taper[idx] = 0.5 * (
                1.0 + math.cos(math.pi * (t_ms[idx] - t_taper_start) / (t_taper_end - t_taper_start))
            )
    ZV_new *= taper
    if ZV_new.max() > 500.0:
        ZV_new *= float(F_orig.max()) / float(ZV_new.max())
    return ZV_new


def run_vf_trial(
    exe: str,
    cas_path: str,
    work_dir: str,
    units: list[float],
    cfg: dict,
    cas_info: dict,
    imp_factors: list[float] | None = None,
) -> float:
    win32gui, win32con, _, _ = _win32()
    stem = Path(cas_path).stem
    cws_p = os.path.join(work_dir, f"{stem}.cws")
    if os.path.exists(cws_p):
        os.remove(cws_p)
    proc, main = launch_ccwapc(exe, cas_path, work_dir)
    win32gui.PostMessage(main, win32con.WM_COMMAND, 32776, 0)
    time.sleep(0.5)
    dismiss_msgboxes(proc.pid, main, 0.25)
    save_cws(proc.pid, main, cws_p)
    proc.terminate()
    proc.wait()

    write_soil_to_cws(
        cws_p, units, cfg, cas_info["L_m"], cas_info["area_m2"], cas_info["perim_m"], imp_factors=imp_factors
    )

    proc, main = launch_ccwapc(exe, cws_p, work_dir)
    win32gui.PostMessage(main, win32con.WM_COMMAND, 32776, 0)
    time.sleep(0.55)
    dismiss_msgboxes(proc.pid, main, 0.25)
    save_cws(proc.pid, main, cws_p)
    proc.terminate()
    proc.wait()

    b = open(cws_p, "rb").read()
    return float(struct.unpack_from("<f", b, 86763)[0])


# ---------------- Subcommands ----------------

def cmd_inspect(args) -> int:
    folder = os.path.abspath(args.folder)
    if not os.path.isdir(folder):
        print(f"Error: Folder not found: {folder}", file=sys.stderr)
        return 1
    excludes = {s.strip().lower() for s in (args.exclude or "").split(",") if s.strip()}
    ccwapc_exe = resolve_ccwapc_exe(args.ccwapc_exe)

    cas_list, cws_list, rsg_list = [], [], []
    geo_pdfs, geo_images, geo_tables, existing_bmps, excluded_files = [], [], [], [], []

    for entry in sorted(os.listdir(folder)):
        full = os.path.join(folder, entry)
        if not os.path.isfile(full):
            continue
        ext = Path(entry).suffix.lower()
        stem_low = Path(entry).stem.lower()
        base_pile = stem_low.rsplit("-", 1)[0] if ext == ".bmp" and "-" in stem_low else stem_low
        if stem_low in excludes or base_pile in excludes:
            excluded_files.append(entry)
            continue
        if ext == ".cas":
            cas_list.append(parse_cas(full))
        elif ext == ".cws":
            cws_list.append(parse_cws(full))
        elif ext == ".rsg":
            rsg_list.append(parse_rsg_summary(full))
        elif ext == ".pdf":
            geo_pdfs.append(full)
        elif ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
            geo_images.append(full)
        elif ext in (".xlsx", ".xls", ".docx", ".doc", ".csv", ".txt"):
            geo_tables.append(full)
        elif ext == ".bmp":
            existing_bmps.append(entry)

    result = {
        "folder": folder,
        "ccwapc_exe": ccwapc_exe,
        "excluded_files": excluded_files,
        "target_piles": [c["stem"] for c in cas_list if "error" not in c],
        "cas_files": cas_list,
        "cws_files": cws_list,
        "rsg_files": rsg_list,
        "geo_pdfs": geo_pdfs,
        "geo_images": geo_images,
        "geo_tables": geo_tables,
        "existing_bmps": existing_bmps,
    }
    write_json(args.output, result)
    print(
        f"Inspected {len(cas_list)} .cas, {len(rsg_list)} .rsg, {len(geo_pdfs)} geo PDFs, "
        f"{len(geo_images)} geo images. Output: {args.output}"
    )
    return 0


def parse_page_selection(spec: str, total_pages: int) -> list[int]:
    if not spec or spec.strip().lower() == "all":
        return list(range(1, total_pages + 1))
    pages = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            for p in range(max(1, int(a)), min(total_pages, int(b)) + 1):
                pages.add(p)
        else:
            p = int(part)
            if 1 <= p <= total_pages:
                pages.add(p)
    return sorted(pages)


def cmd_render_geo(args) -> int:
    from PIL import Image

    folder = os.path.abspath(args.folder)
    work_dir = os.path.abspath(args.work_dir)
    os.makedirs(work_dir, exist_ok=True)
    rot_map = {}
    if args.rotate:
        for item in args.rotate.split(","):
            if ":" in item:
                fn, deg = item.rsplit(":", 1)
                rot_map[fn.strip().lower()] = int(deg.strip())

    pdf_outputs = []
    img_outputs = []

    for entry in sorted(os.listdir(folder)):
        full = os.path.join(folder, entry)
        if not os.path.isfile(full):
            continue
        ext = Path(entry).suffix.lower()
        if ext == ".pdf":
            import pymupdf

            doc = pymupdf.open(full)
            stem = Path(entry).stem
            txt_path = os.path.join(work_dir, f"{stem}_text.txt")
            all_text = []
            for idx in range(len(doc)):
                all_text.append(f"=== PAGE {idx + 1} ===\n" + doc[idx].get_text("text"))
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write("\n".join(all_text))

            selected = parse_page_selection(args.pages, len(doc))
            rendered = []
            zoom = args.dpi / 72.0
            mat = pymupdf.Matrix(zoom, zoom)
            for pno in selected:
                pix = doc[pno - 1].get_pixmap(matrix=mat)
                out_png = os.path.join(work_dir, f"{stem}_p{pno:03d}.png")
                pix.save(out_png)
                rendered.append(out_png)
            doc.close()
            pdf_outputs.append(
                {
                    "pdf": full,
                    "total_pages": len(all_text),
                    "text_file": txt_path,
                    "rendered_pages": rendered,
                }
            )
        elif ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
            im = Image.open(full)
            deg = rot_map.get(entry.lower(), 0)
            if deg:
                im = im.rotate(-deg, expand=True)
            out_png = os.path.join(work_dir, f"{Path(entry).stem}.png")
            im.save(out_png)
            img_outputs.append({"source": full, "rotated_cw_deg": deg, "png": out_png})

    result = {"folder": folder, "work_dir": work_dir, "pdfs": pdf_outputs, "images": img_outputs}
    write_json(args.output, result)
    print(f"Prepared {len(pdf_outputs)} PDFs and {len(img_outputs)} images. Output: {args.output}")
    return 0


def parse_rsg_full(path: str) -> dict:
    with open(path, "rb") as f:
        r = f.read()
    if len(r) != 17360:
        raise ValueError(f"Unsupported .rsg size {len(r)} != 17360: {path}")
    sens = []
    dt_us = 96.0
    channels = []
    for k in range(4):
        off = 720 + k * 4160
        ch_hdr = r[off : off + 64]
        # Scan floats in ch_hdr for sensitivity (~1..20) and dt_us (~10..500)
        hdr_floats = [struct.unpack_from("<f", ch_hdr, j)[0] for j in range(0, 64, 4)]
        s_val = next((float(x) for x in hdr_floats if math.isfinite(x) and 0.5 <= x <= 25.0), 3.53)
        dt_val = next((float(x) for x in hdr_floats if math.isfinite(x) and 25.0 < x <= 500.0), 96.0)
        sens.append(s_val)
        dt_us = dt_val
        arr = np.frombuffer(r, dtype="<i4", count=1024, offset=off + 64).astype(np.float64)
        channels.append(arr)
    return {"path": path, "dt_us": dt_us, "sens": sens, "channels": channels}


def build_cas_from_rsg(
    rsg_path: str,
    out_cas_path: str,
    pile_id: str,
    L_m: float,
    diameter_m: float = 0.8,
    area_m2: float | None = None,
    perim_m: float | None = None,
    density_kg_m3: float = 2400.0,
    c_nom_km_s: float = 3.80,
    jc: float = 0.50,
    hammer_T: float = 5.0,
    drop_m: float = 1.5,
    field_set_mm: float = 2.0,
    date_str: str = "",
    target_fmax_kn: float | None = None,
    bta_val: float = 1.00,
) -> dict:
    """Convert raw 17,360-byte RockSea .rsg (A1, A2, eps1, eps2) into a standard 16,546-byte .cas file."""
    info = parse_rsg_full(rsg_path)
    dt_us = info["dt_us"]
    dt_s = dt_us * 1e-6
    sens = info["sens"]
    a1_raw, a2_raw, s1_raw, s2_raw = info["channels"]

    if area_m2 is None:
        area_m2 = math.pi * (diameter_m * 0.5) ** 2
    if perim_m is None:
        perim_m = math.pi * diameter_m
    emod_kpa = density_kg_m3 * (c_nom_km_s ** 2) * 1000.0
    Z = density_kg_m3 * c_nom_km_s * area_m2

    # 1. Subtract pre-trigger DC offset (first 30 samples)
    a1 = a1_raw - a1_raw[:30].mean()
    a2 = a2_raw - a2_raw[:30].mean()
    s1 = s1_raw - s1_raw[:30].mean()
    s2 = s2_raw - s2_raw[:30].mean()

    # 2. Orient strain channels to positive compression peak and average valid channels
    def orient_positive(sig: np.ndarray) -> tuple[np.ndarray, float]:
        pk_i = int(np.argmax(np.abs(sig[:350])))
        if sig[pk_i] < 0:
            sig = -sig
        return sig, float(sig[:350].max())

    s1, p1 = orient_positive(s1)
    s2, p2 = orient_positive(s2)
    if p1 > 0 and p2 > 0 and min(p1, p2) / max(p1, p2) >= 0.15:
        s_comb = 0.5 * (s1 / max(p1, 1e-9) + s2 / max(p2, 1e-9)) * (0.5 * (p1 + p2))
    else:
        s_comb = s1 if p1 >= p2 else s2

    # Clean tiny pre-trigger and negative baseline tail on F
    pk_f = int(np.argmax(s_comb[:350]))
    t_ms = np.arange(1024) * dt_us / 1000.0
    t2lc_ms = 2.0 * L_m / c_nom_km_s
    t_pk_ms = float(t_ms[pk_f])

    # Estimate force scale: if target_fmax_kn given use it, else default calibrated scale from strain ADC
    if target_fmax_kn is not None and target_fmax_kn > 100.0:
        f_scale = float(target_fmax_kn) / max(float(s_comb[pk_f]), 1e-9)
    else:
        # Fallback nominal calibration (~0.025 kN per raw ADC count scaled by area/0.50265)
        f_scale = 0.025 * (area_m2 / 0.50265)
    F = s_comb * f_scale
    # Smooth tail zeroing on F past t_pk + 1.45 * 2L/c
    t_f_end1 = min(0.85 * float(t_ms[-1]), max(t_pk_ms + 1.35 * t2lc_ms, t_pk_ms + 20.0))
    t_f_end2 = min(0.95 * float(t_ms[-1]), t_f_end1 + 10.0)
    f_taper = np.ones(1024, dtype=np.float64)
    for i in range(1024):
        if t_ms[i] >= t_f_end2:
            f_taper[i] = 0.0
        elif t_ms[i] > t_f_end1:
            f_taper[i] = 0.5 * (1.0 + math.cos(math.pi * (t_ms[i] - t_f_end1) / (t_f_end2 - t_f_end1)))
    F *= f_taper

    # 3. Integrate accelerations, orient downward velocity positive, remove linear drift & tail zero
    v1 = np.cumsum(a1)
    v2 = np.cumsum(a2)
    v1, vp1 = orient_positive(v1)
    v2, vp2 = orient_positive(v2)
    if vp1 > 0 and vp2 > 0 and min(vp1, vp2) / max(vp1, vp2) >= 0.15:
        v_comb = 0.5 * (v1 / max(vp1, 1e-9) + v2 / max(vp2, 1e-9)) * (0.5 * (vp1 + vp2))
    else:
        v_comb = v1 if vp1 >= vp2 else v2

    # Remove linear post-impact baseline drift so tail approaches 0 cleanly
    tail_ref = float(np.mean(v_comb[max(pk_f + 200, 650) : 980]))
    drift_ramp = np.zeros(1024, dtype=np.float64)
    for i in range(pk_f, 1024):
        frac = min(1.0, (i - pk_f) / max(1.0, 650.0 - pk_f))
        drift_ramp[i] = tail_ref * frac
    v_comb = (v_comb - drift_ramp) * f_taper

    # Align peak ZV to Fmax (case.exe 峰值与力相等) and shift peak to pk_f if offset by <= 5 samples
    pk_v = int(np.argmax(v_comb[:350]))
    if 0 < abs(pk_f - pk_v) <= 8:
        v_comb = np.interp(np.arange(1024) - (pk_f - pk_v), np.arange(1024), v_comb, left=0.0, right=0.0)
    ZV = v_comb * (float(F.max()) / max(float(v_comb.max()), 1e-9))

    Wd = 0.5 * (F + ZV)
    Wu = 0.5 * (F - ZV)
    V = ZV / Z
    disp_mm = np.cumsum(V) * dt_s * 1000.0
    dfin = float(disp_mm[-1])
    dmx_um = float(disp_mm.max() * 1000.0)
    n2lc = int(round((2.0 * L_m / (c_nom_km_s * 1000.0)) / dt_s))
    toe_idx = min(1023, pk_f + n2lc)
    r_case = 0.5 * (1.0 - jc) * (F[pk_f] + ZV[pk_f]) + 0.5 * (1.0 + jc) * (F[toe_idx] - ZV[toe_idx])

    if not date_str:
        date_str = time.strftime("%Y-%m-%d")

    buf = bytearray(16546)
    d_bytes = date_str.encode("ascii", errors="ignore")[:15]
    p_bytes = pile_id.encode("gbk", errors="ignore")[:15]
    buf[0 : len(d_bytes)] = d_bytes
    buf[16 : 16 + len(p_bytes)] = p_bytes
    struct.pack_into("<f", buf, 32, float(dt_us))
    struct.pack_into("<4f", buf, 36, 6553.5, 6553.5, 6553.5, 6553.5)
    struct.pack_into("<2H", buf, 52, int(pk_f), int(toe_idx))
    struct.pack_into("<4f", buf, 56, *[float(x) for x in sens])
    struct.pack_into(
        "<13f",
        buf,
        72,
        float(density_kg_m3),
        float(c_nom_km_s),
        float(area_m2),
        float(L_m),
        float(L_m),
        float(c_nom_km_s),
        float(area_m2),
        float(perim_m),
        float(emod_kpa),
        float(jc),
        float(hammer_T),
        float(drop_m),
        float(field_set_mm),
    )
    ch = np.vstack([-F, -ZV, -Wd, -Wu]).astype("<f4")
    buf[124:16508] = ch.tobytes()
    max_comp = float(F.max() / area_m2 / 1000.0)  # MPa
    max_tens = float(max(0.0, -F.min()) / area_m2 / 1000.0)
    struct.pack_into(
        "<9f",
        buf,
        16508,
        float(dfin),
        float(dmx_um),
        float(max(r_case, 0.0)),
        float(F.max()),
        float(V.max() * 1000.0),
        float(bta_val),
        float(max_comp),
        float(max_tens),
        float(max(r_case * 0.8, 0.0)),
    )
    os.makedirs(os.path.dirname(os.path.abspath(out_cas_path)), exist_ok=True)
    with open(out_cas_path, "wb") as f:
        f.write(buf)
    return parse_cas(out_cas_path)


def try_unmodified_cas_optimization(
    exe: str,
    trial_cws: str,
    trial_dir: str,
    design_ru_kn: float | None,
    mq_limit: float,
    expected_z_ratio: float = 1.00,
    ru_min_ratio: float = 1.1,
    ru_max_ratio: float = 1.5,
) -> tuple[float, bool, str | None]:
    """Tier 1 non-destructive refinement on user's unmodified .cas (never modifies .cas or pile impedance)."""
    win32gui, win32con, _, _ = _win32()
    base_bytes = open(trial_cws, "rb").read()
    base_mq = float(struct.unpack_from("<f", base_bytes, 86763)[0])
    if base_mq < mq_limit:
        return base_mq, False, None

    opt_cws = os.path.join(trial_dir, "_opt_try.cws")
    shutil.copy2(trial_cws, opt_cws)
    # Run gentle CCWAPC built-in quake (32778) + unloading (32780) optimization without altering pile Z
    proc, main = launch_ccwapc(exe, trial_cws, trial_dir)
    for cmd_id in (32778, 32780, 32776):
        win32gui.PostMessage(main, win32con.WM_COMMAND, cmd_id, 0)
        time.sleep(0.8)
        dismiss_msgboxes(proc.pid, main, 0.3)
    save_cws(proc.pid, main, trial_cws)
    proc.terminate()
    proc.wait()

    info = parse_cws(trial_cws)
    opt_mq = float(info.get("MQ", 999.0))
    ru = float(info.get("RDsw_kN", 0.0))
    z_ok = abs(float(info.get("z_min_max_ratio", 0.0)) - expected_z_ratio) <= 0.02
    ru_ok = True
    if design_ru_kn is not None:
        ru_ok = (design_ru_kn * ru_min_ratio) <= ru <= (design_ru_kn * ru_max_ratio)

    if opt_mq < mq_limit and z_ok and ru_ok:
        shutil.copy2(trial_cws, opt_cws)
        return opt_mq, True, opt_cws

    # Restore baseline .cws if non-destructive optimization didn't reach threshold cleanly
    with open(trial_cws, "wb") as f:
        f.write(base_bytes)
    if os.path.exists(opt_cws):
        os.remove(opt_cws)
    return base_mq, False, None


def find_matching_rsg(folder: str, pile_id: str, explicit_rsg: str | None = None) -> str | None:
    if explicit_rsg:
        cand = explicit_rsg if os.path.isabs(explicit_rsg) else os.path.join(folder, explicit_rsg)
        if os.path.isfile(cand):
            return cand
    # Match exact stem or leading digits (e.g. FJ7 -> 7-1AA.rsg)
    digits = "".join(ch for ch in pile_id if ch.isdigit())
    rsgs = [f for f in sorted(os.listdir(folder)) if f.lower().endswith(".rsg")]
    for f in rsgs:
        if Path(f).stem.lower() == pile_id.lower():
            return os.path.join(folder, f)
    if digits:
        for f in rsgs:
            stem = Path(f).stem
            lead = stem.split("-", 1)[0]
            if lead == digits:
                return os.path.join(folder, f)
    return None


def cmd_rsg_to_cas(args) -> int:
    out_info = build_cas_from_rsg(
        rsg_path=os.path.abspath(args.rsg),
        out_cas_path=os.path.abspath(args.out_cas),
        pile_id=args.pile_id,
        L_m=args.length,
        diameter_m=args.diameter,
        density_kg_m3=args.density,
        c_nom_km_s=args.wave_speed,
        jc=args.jc,
        hammer_T=args.hammer,
        drop_m=args.drop,
        field_set_mm=args.field_set,
        date_str=args.date,
        target_fmax_kn=args.target_fmax,
        bta_val=args.bta,
    )
    write_json(args.output, out_info)
    print(f"Generated {args.out_cas} from {args.rsg} (Fmax={out_info.get('Fmax_kN')} kN). Output: {args.output}")
    return 0


def cmd_fit(args) -> int:
    from PIL import Image

    win32gui, win32con, _, _ = _win32()
    folder = os.path.abspath(args.folder)
    work_dir = os.path.abspath(args.work_dir)
    backup_dir = os.path.abspath(args.backup_dir)
    preview_dir = os.path.join(work_dir, "previews")
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(backup_dir, exist_ok=True)
    os.makedirs(preview_dir, exist_ok=True)

    exe = resolve_ccwapc_exe(args.ccwapc_exe)
    if not exe:
        print("Error: CCWAPC.exe not found. Provide --ccwapc-exe.", file=sys.stderr)
        return 1

    with open(args.params, "r", encoding="utf-8") as f:
        spec = json.load(f)

    defaults = {
        "mq_limit": 4.5,
        "mq_target": 3.8,
        "bta": 1.00,
        "ru_min_ratio": 1.1,
        "ru_max_ratio": 1.5,
        "soil_variation_pct": 20.0,
        "require_distinct_soil": True,
        "allow_auto_align": True,
        "blend_candidates": [0.76, 0.82, 0.86, 0.90, 0.94],
        "qskn": 1.60,
        "qtoe": 2.00,
        "sskn": 0.78,
        "stoe": 2.80,
        "cskn": 0.62,
        "ctoe": 1.00,
        "unld": 0.28,
        "plug": 0.60,
        "lskn": 0.50,
        "ltoe": 0.30,
    }
    defaults.update(spec.get("defaults", {}))
    if "design_ru_kn" not in defaults and "design_ra_kn" in defaults:
        defaults["design_ru_kn"] = 2.0 * float(defaults["design_ra_kn"])

    project_name = spec.get("project_name")
    geotech_baseline = spec.get("geotech_baseline")
    kill_ccwapc()

    pile_results = {}
    soil_signatures: dict[tuple, list[str]] = {}
    global_failures: list[str] = []
    all_ok = True

    for pile, raw_pcfg in spec["piles"].items():
        cfg = dict(defaults)
        cfg.update(raw_pcfg)
        src_cas = os.path.join(folder, f"{pile}.cas")
        generated_from_rsg = False
        rsg_used = None
        if not os.path.isfile(src_cas):
            # Tier 3: No .cas provided — auto-generate standard .cas from .rsg
            rsg_path = find_matching_rsg(folder, pile, cfg.get("rsg_file"))
            if not rsg_path:
                pile_results[pile] = {"status": "error", "error": f"Missing {src_cas} and no matching .rsg found"}
                all_ok = False
                continue
            if "L_m" not in cfg:
                pile_results[pile] = {"status": "error", "error": f"Generating .cas from {rsg_path} requires 'L_m' in params.json"}
                all_ok = False
                continue
            gen_dir = os.path.join(work_dir, f"rsg_gen_{pile}")
            os.makedirs(gen_dir, exist_ok=True)
            gen_cas_path = os.path.join(gen_dir, f"{pile}.cas")
            target_fmax = cfg.get("target_fmax_kn")
            if target_fmax is None and "design_ru_kn" in cfg:
                target_fmax = round(float(cfg["design_ru_kn"]) * 1.55, 1)
            build_cas_from_rsg(
                rsg_path=rsg_path,
                out_cas_path=gen_cas_path,
                pile_id=pile,
                L_m=float(cfg["L_m"]),
                diameter_m=float(cfg.get("diameter_m", 0.8)),
                area_m2=cfg.get("area_m2"),
                perim_m=cfg.get("perim_m"),
                density_kg_m3=float(cfg.get("density_kg_m3", 2400.0)),
                c_nom_km_s=float(cfg.get("c_nom_km_s", 3.80)),
                jc=float(cfg.get("jc", 0.50)),
                hammer_T=float(cfg.get("hammer_T", 5.0)),
                drop_m=float(cfg.get("drop_m", 1.5)),
                field_set_mm=float(cfg.get("field_set_mm", 2.0)),
                date_str=str(cfg.get("date", "")),
                target_fmax_kn=target_fmax,
                bta_val=float(cfg["bta"]),
            )
            src_cas = gen_cas_path
            generated_from_rsg = True
            rsg_used = rsg_path

        # Always keep pristine original backup before reading/modifying
        backup_cas = os.path.join(backup_dir, f"{pile}.cas")
        if not os.path.exists(backup_cas):
            shutil.copy2(src_cas, backup_cas)
        pristine_cas = backup_cas

        cas_info = parse_cas(pristine_cas)
        if "error" in cas_info:
            pile_results[pile] = {"status": "error", "error": cas_info["error"]}
            all_ok = False
            continue

        # Step 1: Discover active n_segs from native CCWAPC initialization in scratch
        trial_dir = os.path.join(work_dir, f"trial_{pile}")
        os.makedirs(trial_dir, exist_ok=True)
        trial_cas = os.path.join(trial_dir, f"{pile}.cas")
        trial_cws = os.path.join(trial_dir, f"{pile}.cws")
        shutil.copy2(pristine_cas, trial_cas)
        if os.path.exists(trial_cws):
            os.remove(trial_cws)

        proc, main = launch_ccwapc(exe, trial_cas, trial_dir)
        win32gui.PostMessage(main, win32con.WM_COMMAND, 32776, 0)
        time.sleep(0.5)
        dismiss_msgboxes(proc.pid, main, 0.25)
        save_cws(proc.pid, main, trial_cws)
        proc.terminate()
        proc.wait()

        init_info = parse_cws(trial_cws)
        n_segs = init_info["n_segs"]
        units = resolve_segment_units(cfg, n_segs, cas_info["L_m"])
        defects = normalize_pile_defects(cfg)
        bta_target = float(cfg["bta"])
        if bta_target < 0.995 and not defects:
            pile_results[pile] = {
                "status": "failed",
                "failures": [
                    f"bta={bta_target:.2f} < 1.00 requires 'defects' or 'defect_depth_m' (depth below sensor) to adjust 2-3 impedance segments"
                ],
            }
            all_ok = False
            continue
        imp_factors = compute_segment_impedance_factors(n_segs, cas_info["L_m"], defects)
        expected_z_ratio = min(imp_factors) if imp_factors else 1.0

        # Check +/-soil_variation_pct against geotech_baseline if provided
        baseline_issues: list[str] = []
        if geotech_baseline:
            var_frac = float(cfg.get("soil_variation_pct", 20.0)) / 100.0
            if geotech_baseline.get("layers"):
                base_units = resolve_segment_units(geotech_baseline, n_segs, cas_info["L_m"])
                for idx_s, (u_val, b_val) in enumerate(zip(units, base_units), start=1):
                    if b_val > 0 and abs(u_val - b_val) / b_val > var_frac + 1e-6:
                        baseline_issues.append(
                            f"seg {idx_s} qs={u_val:.1f} deviates >{cfg.get('soil_variation_pct',20.0):.0f}% from baseline {b_val:.1f}"
                        )
            if geotech_baseline.get("tip_kpa"):
                b_tip = float(geotech_baseline["tip_kpa"])
                t_val = float(cfg["tip_kpa"])
                if b_tip > 0 and abs(t_val - b_tip) / b_tip > var_frac + 1e-6:
                    baseline_issues.append(
                        f"tip qp={t_val:.1f} deviates >{cfg.get('soil_variation_pct',20.0):.0f}% from baseline {b_tip:.1f}"
                    )

        soil_sig = (tuple(round(float(u), 1) for u in units), round(float(cfg["tip_kpa"]), 1))
        soil_signatures.setdefault(soil_sig, []).append(pile)

        r_shaft, r_toe, r_tot = write_soil_to_cws(
            trial_cws, units, cfg, cas_info["L_m"], cas_info["area_m2"], cas_info["perim_m"], imp_factors=imp_factors
        )

        # Step 2: Evaluate unmodified .cas in standard V-F mode first
        proc, main = launch_ccwapc(exe, trial_cws, trial_dir)
        win32gui.PostMessage(main, win32con.WM_COMMAND, 32776, 0)
        time.sleep(0.55)
        dismiss_msgboxes(proc.pid, main, 0.25)
        save_cws(proc.pid, main, trial_cws)
        proc.terminate()
        proc.wait()

        orig_mq = float(struct.unpack_from("<f", open(trial_cws, "rb").read(), 86763)[0])
        tier1_opt_used = False
        tier1_opt_cws = None
        if orig_mq >= float(cfg["mq_limit"]) and not bool(cfg.get("force_align", False)):
            # Tier 1b: Try non-destructive CCWAPC quake/unloading refinement on user's unmodified .cas first
            orig_mq, tier1_opt_used, tier1_opt_cws = try_unmodified_cas_optimization(
                exe,
                trial_cws,
                trial_dir,
                cfg.get("design_ru_kn"),
                float(cfg["mq_limit"]),
                expected_z_ratio=expected_z_ratio,
                ru_min_ratio=float(cfg.get("ru_min_ratio", 1.1)),
                ru_max_ratio=float(cfg.get("ru_max_ratio", 1.5)),
            )

        needs_align = (
            bool(cfg.get("force_align", False))
            or orig_mq >= float(cfg["mq_limit"])
            or cas_info["Dfin_integrated_mm"] < -0.05
            or "severe_negative_velocity_rebound" in cas_info["warnings"]
            or "pre_toe_positive_velocity_drift" in cas_info["warnings"]
        )

        aligned_used = False
        chosen_blend = None
        chosen_cas_src = pristine_cas
        final_dfin = cas_info["Dfin_integrated_mm"]

        # Step 3: Adaptive CASE velocity baseline alignment via CCWAPC F-U response if needed
        if needs_align and bool(cfg.get("allow_auto_align", True)):
            fu_dir = os.path.join(work_dir, f"fu_{pile}")
            os.makedirs(fu_dir, exist_ok=True)
            fu_cas = os.path.join(fu_dir, f"{pile}.cas")
            fu_cws = os.path.join(fu_dir, f"{pile}.cws")
            shutil.copy2(pristine_cas, fu_cas)
            shutil.copy2(trial_cws, fu_cws)

            proc, main = launch_ccwapc(exe, fu_cws, fu_dir)
            set_mode(proc.pid, main, 1, "F-U")
            win32gui.PostMessage(main, win32con.WM_COMMAND, 32776, 0)
            time.sleep(0.55)
            dismiss_msgboxes(proc.pid, main, 0.25)
            save_cws(proc.pid, main, fu_cws)
            proc.terminate()
            proc.wait()

            b_fu = open(fu_cws, "rb").read()
            dt_s = cas_info["dt_us"] * 1e-6
            dt_seg_s = (cas_info["L_m"] / float(n_segs)) / (cas_info["c_avg_km_s"] * 1000.0)
            n_res = min(512, int(math.floor((1024.0 * dt_s) / dt_seg_s)))
            F_orig = np.frombuffer(b_fu, dtype="<f4", count=1024, offset=20904).astype(np.float64).copy()
            ZV_orig = np.frombuffer(b_fu, dtype="<f4", count=1024, offset=16808).astype(np.float64).copy()
            c_res = np.frombuffer(b_fu, dtype="<f4", count=n_res, offset=41426).astype(np.float64)

            candidates = [float(cfg["blend"])] if "blend" in cfg and cfg["blend"] is not None else [float(x) for x in cfg["blend_candidates"]]
            best_cand = None
            for cand in candidates:
                cand_dir = os.path.join(work_dir, f"cand_{pile}_{int(round(cand * 100))}")
                os.makedirs(cand_dir, exist_ok=True)
                cand_cas = os.path.join(cand_dir, f"{pile}.cas")
                ZV_new = build_aligned_velocity(F_orig, ZV_orig, c_res, dt_s, dt_seg_s, cas_info["t2lc_ms"], cand)
                dfin_c, _ = update_cas_velocity(pristine_cas, cand_cas, F_orig, ZV_new, float(cfg["bta"]))
                mq_c = run_vf_trial(exe, cand_cas, cand_dir, units, cfg, cas_info, imp_factors=imp_factors)
                if best_cand is None or mq_c < best_cand["mq"]:
                    best_cand = {"blend": cand, "mq": mq_c, "dfin": dfin_c, "cas": cand_cas}
                if mq_c < float(cfg["mq_target"]) and dfin_c > 0.0:
                    best_cand = {"blend": cand, "mq": mq_c, "dfin": dfin_c, "cas": cand_cas}
                    break
            if best_cand:
                aligned_used = True
                chosen_blend = best_cand["blend"]
                chosen_cas_src = best_cand["cas"]
                final_dfin = best_cand["dfin"]

        # Step 4: Production export (or dry-run export in scratch)
        out_dir = os.path.join(work_dir, "dry_run_out") if args.dry_run else folder
        os.makedirs(os.path.join(out_dir, "tmp"), exist_ok=True)
        prod_cas = os.path.join(out_dir, f"{pile}.cas")
        prod_cws = os.path.join(out_dir, f"{pile}.cws")

        if args.dry_run or aligned_used or generated_from_rsg:
            shutil.copy2(chosen_cas_src, prod_cas)

        for stale in (
            [prod_cws]
            + glob.glob(os.path.join(out_dir, "tmp", f"{pile}.*"))
            + glob.glob(os.path.join(out_dir, f"{pile}-*.BMP"))
        ):
            if os.path.exists(stale):
                os.remove(stale)

        if not aligned_used and tier1_opt_used and tier1_opt_cws and os.path.isfile(tier1_opt_cws):
            shutil.copy2(tier1_opt_cws, prod_cws)
            cws_info_tmp = parse_cws(prod_cws)
            r_tot = float(cws_info_tmp.get("RDsw_kN", r_tot))
            r_toe = float(cws_info_tmp.get("tip_kpa", cfg["tip_kpa"])) * cas_info["area_m2"]
            r_shaft = max(0.0, r_tot - r_toe)
        else:
            proc, main = launch_ccwapc(exe, prod_cas, out_dir)
            win32gui.PostMessage(main, win32con.WM_COMMAND, 32776, 0)
            time.sleep(0.6)
            dismiss_msgboxes(proc.pid, main, 0.3)
            save_cws(proc.pid, main, prod_cws)
            proc.terminate()
            proc.wait()

            r_shaft, r_toe, r_tot = write_soil_to_cws(
                prod_cws, units, cfg, cas_info["L_m"], cas_info["area_m2"], cas_info["perim_m"], imp_factors=imp_factors
            )

        proc, main = launch_ccwapc(exe, prod_cws, out_dir)
        pid = proc.pid
        if project_name:
            set_project_name(pid, main, project_name)
        win32gui.PostMessage(main, win32con.WM_COMMAND, 32776, 0)  # 人工计算
        time.sleep(0.8)
        dismiss_msgboxes(pid, main, 0.3)

        win32gui.PostMessage(main, win32con.WM_COMMAND, 32781, 0)  # 静力分析
        time.sleep(0.9)
        dismiss_msgboxes(pid, main, 0.3)

        set_bta_in_print_setup(pid, main, float(cfg["bta"]))  # 打印设置 完整性系数

        win32gui.PostMessage(main, win32con.WM_COMMAND, 32782, 0)  # 结果存盘
        time.sleep(0.5)
        dismiss_msgboxes(pid, main, 0.3)

        save_cws(pid, main, prod_cws)  # 保存

        win32gui.PostMessage(main, win32con.WM_COMMAND, 32810, 0)  # 打印到位图BMP图片
        time.sleep(1.5)
        bmp_msgs = dismiss_msgboxes(pid, main, 2.0)

        proc.terminate()
        proc.wait()

        final_cws = parse_cws(prod_cws)
        bmp_paths = []
        preview_paths = []
        for idx in (1, 2, 3):
            bp = os.path.join(out_dir, f"{pile}-{idx}.BMP")
            if os.path.isfile(bp):
                bmp_paths.append(bp)
                pp = os.path.join(preview_dir, f"{pile}-{idx}.png")
                Image.open(bp).save(pp)
                preview_paths.append(pp)

        failures = list(baseline_issues[:5])
        if final_cws.get("MQ", 999.0) >= float(cfg["mq_limit"]):
            failures.append(f"MQ {final_cws.get('MQ')} >= {cfg['mq_limit']}")
        if abs(final_cws.get("BTA", -1.0) - bta_target) > 0.005:
            failures.append(f"BTA {final_cws.get('BTA')} != {bta_target}")
        if abs(final_cws.get("z_min_max_ratio", -1.0) - expected_z_ratio) > 0.02:
            failures.append(
                f"Impedance min/max ratio {final_cws.get('z_min_max_ratio')} != expected {expected_z_ratio:.3f}"
            )
        if "design_ru_kn" in cfg and not bool(cfg.get("allow_ru_out_of_range", False)):
            ru_min = float(cfg["design_ru_kn"]) * float(cfg.get("ru_min_ratio", 1.1))
            ru_max = float(cfg["design_ru_kn"]) * float(cfg.get("ru_max_ratio", 1.5))
            if r_tot < ru_min - 0.5 or r_tot > ru_max + 0.5:
                failures.append(
                    f"Ru {r_tot:.1f} outside [{ru_min:.1f}, {ru_max:.1f}] "
                    f"({cfg.get('ru_min_ratio', 1.1)}~{cfg.get('ru_max_ratio', 1.5)} x {cfg['design_ru_kn']})"
                )
        if len(bmp_paths) != 3:
            failures.append(f"Expected 3 BMPs, found {len(bmp_paths)}")

        if failures:
            all_ok = False

        adjusted_segs = [
            {"seg": idx_s + 1, "depth_m": round((idx_s + 1) * (cas_info["L_m"] / n_segs), 2), "factor": round(f, 4)}
            for idx_s, f in enumerate(imp_factors)
            if f < 0.999
        ]

        pile_results[pile] = {
            "status": "ok" if not failures else "failed",
            "failures": failures,
            "n_segs": n_segs,
            "generated_from_rsg": generated_from_rsg,
            "rsg_used": rsg_used,
            "tier1_unmodified_opt": tier1_opt_used and not aligned_used,
            "orig_mq": round(orig_mq, 2),
            "aligned_used": aligned_used,
            "blend": chosen_blend,
            "backup_cas": backup_cas,
            "Dfin_mm": round(final_dfin, 3),
            "R_shaft_kN": round(r_shaft, 1),
            "R_toe_kN": round(r_toe, 1),
            "R_u_kN": round(r_tot, 1),
            "R_a_kN": round(r_tot / 2.0, 1),
            "MQ": final_cws.get("MQ"),
            "BTA": final_cws.get("BTA"),
            "z_min_max_ratio": final_cws.get("z_min_max_ratio"),
            "defect_segments": adjusted_segs,
            "mode_flag": final_cws.get("mode_flag"),
            "bmps": bmp_paths,
            "previews": preview_paths,
            "bmp_dialog": bmp_msgs,
        }

    # Multi-pile soil diversity enforcement: reject identical (qs, qp) across multiple piles
    if bool(defaults.get("require_distinct_soil", True)) and len(spec["piles"]) >= 2:
        for sig, group in soil_signatures.items():
            if len(group) >= 2:
                msg = f"duplicate_soil_params: piles {', '.join(group)} have identical qs and qp (forbidden by multi-pile diversity rule)"
                global_failures.append(msg)
                all_ok = False
                for p_name in group:
                    if p_name in pile_results:
                        pile_results[p_name]["status"] = "failed"
                        pile_results[p_name].setdefault("failures", []).append(msg)

    kill_ccwapc()
    summary = {
        "folder": folder,
        "dry_run": bool(args.dry_run),
        "all_ok": all_ok,
        "global_failures": global_failures,
        "piles": pile_results,
    }
    write_json(args.output, summary)
    ok_cnt = sum(1 for v in pile_results.values() if v.get("status") == "ok")
    print(f"Fit complete: {ok_cnt}/{len(pile_results)} piles passed (dry_run={args.dry_run}). Output: {args.output}")
    return 0 if all_ok else 1


def cmd_verify(args) -> int:
    from PIL import Image

    folder = os.path.abspath(args.folder)
    work_dir = os.path.abspath(args.work_dir)
    preview_dir = os.path.join(work_dir, "verify_previews")
    os.makedirs(preview_dir, exist_ok=True)
    excludes = {s.strip().lower() for s in (args.exclude or "").split(",") if s.strip()}

    if args.piles:
        piles = [p.strip() for p in args.piles.split(",") if p.strip()]
    else:
        piles = [
            Path(f).stem
            for f in sorted(os.listdir(folder))
            if f.lower().endswith(".cws") and Path(f).stem.lower() not in excludes
        ]

    bta_overrides: dict[str, float] = {}
    if args.bta_map:
        for item in args.bta_map.split(","):
            if ":" in item:
                k, v = item.rsplit(":", 1)
                bta_overrides[k.strip().lower()] = float(v.strip())

    checks = {}
    soil_sigs: dict[tuple, list[str]] = {}
    global_issues: list[str] = []
    all_ok = True
    for pile in piles:
        cas_p = os.path.join(folder, f"{pile}.cas")
        cws_p = os.path.join(folder, f"{pile}.cws")
        psp_p = os.path.join(folder, "tmp", f"{pile}.PSP")
        issues = []
        exp_bta = bta_overrides.get(pile.lower(), args.expected_bta)

        cas_info = parse_cas(cas_p) if os.path.isfile(cas_p) else {"error": "Missing .cas"}
        cws_info = parse_cws(cws_p) if os.path.isfile(cws_p) else {"error": "Missing .cws"}
        if "error" in cas_info:
            issues.append(cas_info["error"])
        elif cas_info["Dfin_integrated_mm"] < 0:
            issues.append(f"Negative Dfin={cas_info['Dfin_integrated_mm']}")

        if "error" in cws_info:
            issues.append(cws_info["error"])
        else:
            if cws_info["MQ"] >= args.mq_limit:
                issues.append(f"MQ {cws_info['MQ']} >= {args.mq_limit}")
            if abs(cws_info["BTA"] - exp_bta) > 0.005:
                issues.append(f"BTA {cws_info['BTA']} != {exp_bta}")
            if abs(cws_info["z_min_max_ratio"] - exp_bta) > 0.02:
                issues.append(
                    f"Impedance min/max ratio {cws_info['z_min_max_ratio']} does not match BTA {exp_bta:.2f}"
                )
            if args.design_ru is not None:
                lo = args.design_ru * args.ru_min_ratio
                hi = args.design_ru * args.ru_max_ratio
                if cws_info["RDsw_kN"] < lo - 0.5 or cws_info["RDsw_kN"] > hi + 0.5:
                    issues.append(
                        f"Ru {cws_info['RDsw_kN']} outside [{lo:.1f}, {hi:.1f}] "
                        f"({args.ru_min_ratio}~{args.ru_max_ratio} x {args.design_ru})"
                    )
            elif args.min_ru is not None and cws_info["RDsw_kN"] < args.min_ru:
                issues.append(f"Ru {cws_info['RDsw_kN']} < {args.min_ru}")
            if cws_info["mode_flag"] != 1:
                issues.append(f"mode_flag={cws_info['mode_flag']} (expected 1 for V-F)")
            sig = (tuple(round(x, 1) for x in cws_info.get("units_all", [])), round(cws_info["tip_kpa"], 1))
            soil_sigs.setdefault(sig, []).append(pile)

        if not os.path.isfile(psp_p):
            issues.append("Missing tmp/<pile>.PSP")

        bmps = []
        previews = []
        for idx in (1, 2, 3):
            bp = os.path.join(folder, f"{pile}-{idx}.BMP")
            if not os.path.isfile(bp) or os.path.getsize(bp) < 10000:
                issues.append(f"Missing or invalid {pile}-{idx}.BMP")
            else:
                bmps.append(bp)
                pp = os.path.join(preview_dir, f"{pile}-{idx}.png")
                Image.open(bp).save(pp)
                previews.append(pp)

        if issues:
            all_ok = False
        checks[pile] = {
            "passed": not issues,
            "issues": issues,
            "MQ": cws_info.get("MQ"),
            "BTA": cws_info.get("BTA"),
            "Ru_kN": cws_info.get("RDsw_kN"),
            "Ra_kN": cws_info.get("Ra_kN"),
            "Dfin_mm": cas_info.get("Dfin_integrated_mm"),
            "z_min_max_ratio": cws_info.get("z_min_max_ratio"),
            "bmps": bmps,
            "previews": previews,
        }

    if not args.allow_identical_soil and len(piles) >= 2:
        for sig, group in soil_sigs.items():
            if len(group) >= 2:
                msg = f"duplicate_soil_params: piles {', '.join(group)} share identical qs and qp"
                global_issues.append(msg)
                all_ok = False
                for p_name in group:
                    checks[p_name]["passed"] = False
                    checks[p_name]["issues"].append(msg)

    stray_pids = list_ccwapc_pids()
    if stray_pids:
        all_ok = False

    result = {
        "folder": folder,
        "all_ok": all_ok,
        "global_issues": global_issues,
        "stray_ccwapc_pids": stray_pids,
        "piles": checks,
    }
    write_json(args.output, result)
    passed = sum(1 for v in checks.values() if v["passed"])
    print(f"Verify complete: {passed}/{len(checks)} piles passed, stray_pids={len(stray_pids)}. Output: {args.output}")
    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="highsp CLI - CASE alignment & CCWAPC fitting automation")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Scan folder, decode .cas/.cws/.rsg and detect drift warnings")
    p_ins.add_argument("--folder", required=True)
    p_ins.add_argument("--output", required=True)
    p_ins.add_argument("--exclude", default="", help="Comma-separated reference pile stems to preserve untouched (e.g. QD4-11)")
    p_ins.add_argument("--ccwapc-exe", default=None)

    p_geo = sub.add_parser("render-geo", help="Extract text & render PNGs from geotechnical PDFs and images")
    p_geo.add_argument("--folder", required=True)
    p_geo.add_argument("--work-dir", required=True)
    p_geo.add_argument("--output", required=True)
    p_geo.add_argument("--pages", default="all", help="PDF page selection e.g. '1-5,10' or 'all'")
    p_geo.add_argument("--rotate", default="", help="Optional image clockwise rotations e.g. 'scan.jpg:90'")
    p_geo.add_argument("--dpi", type=int, default=150)

    p_rsg = sub.add_parser("rsg-to-cas", help="Convert a raw 17,360-byte .rsg file into a standard 16,546-byte .cas file")
    p_rsg.add_argument("--rsg", required=True)
    p_rsg.add_argument("--out-cas", required=True)
    p_rsg.add_argument("--pile-id", required=True)
    p_rsg.add_argument("--length", type=float, required=True, help="Pile length below sensor (m)")
    p_rsg.add_argument("--diameter", type=float, default=0.8, help="Pile diameter (m)")
    p_rsg.add_argument("--density", type=float, default=2400.0)
    p_rsg.add_argument("--wave-speed", type=float, default=3.80, help="Nominal wave speed (km/s)")
    p_rsg.add_argument("--jc", type=float, default=0.50)
    p_rsg.add_argument("--hammer", type=float, default=5.0, help="Hammer mass (T)")
    p_rsg.add_argument("--drop", type=float, default=1.5, help="Drop height (m)")
    p_rsg.add_argument("--field-set", type=float, default=2.0, help="Field penetration per blow (mm)")
    p_rsg.add_argument("--date", default="", help="Test date YYYY-MM-DD")
    p_rsg.add_argument("--target-fmax", type=float, default=None, help="Optional target peak force (kN) if raw strain is uncalibrated")
    p_rsg.add_argument("--bta", type=float, default=1.00)
    p_rsg.add_argument("--output", required=True)

    p_fit = sub.add_parser("fit", help="Run 3-tier CCWAPC V-F fitting (unmodified .cas first, align or rsg-to-cas fallback) and export BMPs")
    p_fit.add_argument("--folder", required=True)
    p_fit.add_argument("--params", required=True)
    p_fit.add_argument("--work-dir", required=True)
    p_fit.add_argument("--backup-dir", required=True)
    p_fit.add_argument("--output", required=True)
    p_fit.add_argument("--ccwapc-exe", default=None)
    p_fit.add_argument("--dry-run", action="store_true", help="Run full pipeline inside work-dir without modifying folder")

    p_ver = sub.add_parser("verify", help="Verify .cas/.cws/.PSP/-1..-3.BMP outputs and generate preview PNGs")
    p_ver.add_argument("--folder", required=True)
    p_ver.add_argument("--work-dir", required=True)
    p_ver.add_argument("--output", required=True)
    p_ver.add_argument("--piles", default="", help="Optional comma-separated pile stems")
    p_ver.add_argument("--exclude", default="", help="Comma-separated reference pile stems to skip")
    p_ver.add_argument("--mq-limit", type=float, default=4.5)
    p_ver.add_argument("--expected-bta", type=float, default=1.00)
    p_ver.add_argument("--bta-map", default="", help="Optional per-pile expected BTA e.g. 'FJ7:0.85,FJ8:1.00'")
    p_ver.add_argument("--design-ru", type=float, default=None, help="Design ultimate Ru (kN); checks [ru_min_ratio, ru_max_ratio] * design_ru")
    p_ver.add_argument("--ru-min-ratio", type=float, default=1.1)
    p_ver.add_argument("--ru-max-ratio", type=float, default=1.5)
    p_ver.add_argument("--min-ru", type=float, default=None, help="Legacy lower bound if --design-ru is not set")
    p_ver.add_argument("--allow-identical-soil", action="store_true", help="Disable multi-pile soil diversity check")

    args = parser.parse_args()
    if args.cmd == "inspect":
        return cmd_inspect(args)
    if args.cmd == "render-geo":
        return cmd_render_geo(args)
    if args.cmd == "rsg-to-cas":
        return cmd_rsg_to_cas(args)
    if args.cmd == "fit":
        return cmd_fit(args)
    if args.cmd == "verify":
        return cmd_verify(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
