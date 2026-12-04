"""
drawing_analyzer.py — Engineering Drawing Detection, Preprocessing, View
Segmentation & Multi-View CAD Projection Validator.

Supports CLI stdin/stdout JSON contract (matching validate_generation.py):
  {"action": "classify" | "preprocess" | "validate_multiview", ...}
"""

from __future__ import annotations

import base64
import json
import math
import os
import sys
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

EXPORTS_DIR = os.path.dirname(os.path.abspath(__file__))
if EXPORTS_DIR not in sys.path:
    sys.path.insert(0, EXPORTS_DIR)


def _decode_image(image_b64: str) -> Optional[np.ndarray]:
    if not image_b64 or not isinstance(image_b64, str):
        return None
    clean = image_b64.split(",", 1)[-1].strip()
    try:
        raw = base64.b64decode(clean)
        arr = np.frombuffer(raw, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def _encode_png_b64(img: np.ndarray) -> str:
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        return ""
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _detect_skew_angle(gray: np.ndarray) -> float:
    edges = cv2.Canny(gray, 50, 150, apertureSize=3)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=80, minLineLength=max(40, min(gray.shape[:2]) // 10), maxLineGap=10)
    if lines is None or len(lines) == 0:
        return 0.0
    angles = []
    for ln in lines.reshape(-1, 4)[:300]:
        x1, y1, x2, y2 = int(ln[0]), int(ln[1]), int(ln[2]), int(ln[3])
        dx, dy = x2 - x1, y2 - y1
        if dx == 0 and dy == 0:
            continue
        ang = math.degrees(math.atan2(dy, dx))
        # Fold to nearest orthogonal axis [-45, 45]
        while ang > 45.0:
            ang -= 90.0
        while ang < -45.0:
            ang += 90.0
        if abs(ang) <= 15.0:
            angles.append(ang)
    if len(angles) < 4:
        return 0.0
    med = float(np.median(angles))
    return med if abs(med) > 0.35 else 0.0


def _rotate_image(img: np.ndarray, angle_deg: float) -> np.ndarray:
    if abs(angle_deg) <= 0.35:
        return img
    h, w = img.shape[:2]
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
    return cv2.warpAffine(img, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def classify_input_image(image_b64: str, mime_type: str = "image/png") -> Dict[str, Any]:
    img = _decode_image(image_b64)
    if img is None:
        return {
            "classification": "UNSUPPORTED",
            "confidence": 1.0,
            "needsUserConfirmation": False,
            "reason": "Image could not be decoded.",
            "evidence": {},
        }

    h, w = img.shape[:2]
    if h < 48 or w < 48:
        return {
            "classification": "UNSUPPORTED",
            "confidence": 0.95,
            "needsUserConfirmation": False,
            "reason": f"Image resolution too low ({w}x{h}).",
            "evidence": {"width": w, "height": h},
        }

    # Trim solid dark letterbox padding (e.g. black sidebars around portrait drawings)
    gray_full = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    row_means = np.mean(gray_full, axis=1)
    col_means = np.mean(gray_full, axis=0)
    active_rows = np.where(row_means > 22)[0]
    active_cols = np.where(col_means > 22)[0]
    if len(active_rows) >= 48 and len(active_cols) >= 48:
        img = img[active_rows[0]:active_rows[-1] + 1, active_cols[0]:active_cols[-1] + 1]
        h, w = img.shape[:2]

    # Resize working copy to max 1024px for consistent thresholds
    scale = min(1.0, 1024.0 / max(h, w))
    work = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA) if scale < 1.0 else img.copy()
    wh, ww = work.shape[:2]

    hsv = cv2.cvtColor(work, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)

    # 1. Technical canvas background check (white/light CAD sheet or blueprint)
    low_sat = hsv[:, :, 1] < 38
    bright_bg = hsv[:, :, 2] > 205
    white_canvas_ratio = float(np.mean(low_sat & bright_bg))
    monochrome_ratio = float(np.mean(low_sat))

    # Photo shading / color gradient counter-evidence
    # Photos have mid-tone continuous gradients (non-binary intensity distribution)
    hist = cv2.calcHist([gray], [0], None, [16], [0, 256]).flatten()
    hist_norm = hist / max(1.0, float(hist.sum()))
    midtone_ratio = float(np.sum(hist_norm[3:13]))
    # Bimodal CAD drawings concentrate in dark lines (bins 0-2) + white paper (bins 13-15)
    bimodal_ratio = float(np.sum(hist_norm[:3]) + np.sum(hist_norm[13:]))

    # 2. Orthogonal & diagonal line detection
    edges = cv2.Canny(gray, 60, 160)
    min_len = max(25, int(min(wh, ww) * 0.05))
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=50, minLineLength=min_len, maxLineGap=6)

    ortho_count = 0
    border_hits = 0
    title_block_lines = 0
    diag_45_count = 0

    if lines is not None:
        for ln in lines.reshape(-1, 4):
            x1, y1, x2, y2 = int(ln[0]), int(ln[1]), int(ln[2]), int(ln[3])
            dx, dy = abs(x2 - x1), abs(y2 - y1)
            length = math.hypot(dx, dy)
            ang = math.degrees(math.atan2(dy, dx))
            if ang < 2.5 or ang > 87.5:
                ortho_count += 1
                # Outer border near sheet margins
                if length > 0.35 * min(wh, ww):
                    if (x1 < 0.08 * ww and x2 < 0.08 * ww) or (x1 > 0.92 * ww and x2 > 0.92 * ww) or \
                       (y1 < 0.08 * wh and y2 < 0.08 * wh) or (y1 > 0.92 * wh and y2 > 0.92 * wh):
                        border_hits += 1
                # Title block grid in bottom-right quadrant
                if x1 > 0.55 * ww and x2 > 0.55 * ww and y1 > 0.68 * wh and y2 > 0.68 * wh:
                    title_block_lines += 1
            elif 38.0 <= ang <= 52.0 and 10 <= length <= 0.25 * min(wh, ww):
                diag_45_count += 1

    has_border = border_hits >= 2
    has_title_block = title_block_lines >= 4

    # 3. Compact text / dimension annotation components on light background
    _, bin_inv = cv2.threshold(gray, 185, 255, cv2.THRESH_BINARY_INV)
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(bin_inv, connectivity=8)
    text_like_blobs = 0
    for i in range(1, num_labels):
        bw = stats[i, cv2.CC_STAT_WIDTH]
        bh = stats[i, cv2.CC_STAT_HEIGHT]
        area = stats[i, cv2.CC_STAT_AREA]
        if 4 <= bh <= 36 and 2 <= bw <= 40 and 8 <= area <= 600:
            text_like_blobs += 1

    # 4. Dashed / centerline candidates (collinear short segments)
    short_lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=25, minLineLength=8, maxLineGap=3)
    short_ortho = 0
    if short_lines is not None:
        for ln in short_lines.reshape(-1, 4)[:600]:
            x1, y1, x2, y2 = int(ln[0]), int(ln[1]), int(ln[2]), int(ln[3])
            length = math.hypot(x2 - x1, y2 - y1)
            ang = math.degrees(math.atan2(abs(y2 - y1), abs(x2 - x1)))
            if 8 <= length <= 24 and (ang < 3.0 or ang > 87.0):
                short_ortho += 1

    # Evidence-weighted scoring (0..1)
    drawing_score = 0.0
    if white_canvas_ratio >= 0.55:
        drawing_score += 0.24 * min(1.0, white_canvas_ratio / 0.85)
    if bimodal_ratio >= 0.70 and monochrome_ratio >= 0.82:
        drawing_score += 0.18
    if ortho_count >= 12:
        drawing_score += 0.20 * min(1.0, ortho_count / 40.0)
    if has_border:
        drawing_score += 0.14
    if has_title_block:
        drawing_score += 0.12
    if diag_45_count >= 6:
        drawing_score += 0.07  # section hatching evidence
    if text_like_blobs >= 15:
        drawing_score += 0.08 * min(1.0, text_like_blobs / 60.0)
    if short_ortho >= 15:
        drawing_score += 0.05

    # Suppress false positives from photos with heavy midtone shading or rich color
    object_score = 0.0
    if monochrome_ratio < 0.70:
        object_score += 0.40 * min(1.0, (0.80 - monochrome_ratio) / 0.50)
    if midtone_ratio > 0.35:
        object_score += 0.35 * min(1.0, (midtone_ratio - 0.25) / 0.50)
    if not has_border and not has_title_block and ortho_count < 10:
        object_score += 0.25

    drawing_score = max(0.0, min(1.0, drawing_score - 0.35 * max(0.0, midtone_ratio - 0.45)))
    object_score = max(0.0, min(1.0, object_score))

    if drawing_score >= 0.55 and drawing_score > object_score + 0.12:
        classification = "ENGINEERING_DRAWING"
        confidence = round(min(0.99, 0.55 + 0.45 * drawing_score), 3)
        needs_confirm = False
    elif (object_score >= 0.48 and object_score > drawing_score + 0.10) or (
        drawing_score < 0.38 and not has_border and not has_title_block
    ):
        classification = "OBJECT_IMAGE"
        confidence = round(min(0.99, max(0.72, 0.55 + 0.45 * max(object_score, 1.0 - drawing_score))), 3)
        needs_confirm = False
    else:
        classification = "AMBIGUOUS"
        confidence = round(max(drawing_score, object_score), 3)
        needs_confirm = True

    return {
        "classification": classification,
        "confidence": confidence,
        "needsUserConfirmation": needs_confirm,
        "scores": {
            "drawingScore": round(drawing_score, 3),
            "objectScore": round(object_score, 3),
        },
        "evidence": {
            "width": w,
            "height": h,
            "whiteCanvasRatio": round(white_canvas_ratio, 3),
            "monochromeRatio": round(monochrome_ratio, 3),
            "bimodalRatio": round(bimodal_ratio, 3),
            "midtoneRatio": round(midtone_ratio, 3),
            "orthoLineCount": ortho_count,
            "hasDrawingBorder": has_border,
            "hasTitleBlockGrid": has_title_block,
            "hatchingLineCount": diag_45_count,
            "dashedLineCandidates": short_ortho,
            "textLikeComponents": text_like_blobs,
        },
    }


def preprocess_and_segment_drawing(image_b64: str, mime_type: str = "image/png") -> Dict[str, Any]:
    img = _decode_image(image_b64)
    if img is None:
        return {"ok": False, "error": "Could not decode drawing image."}

    orig_h, orig_w = img.shape[:2]
    gray0 = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    # 1. Upscale low-resolution drawings (< 900px) cleanly
    upscaled = False
    if max(orig_h, orig_w) < 900:
        scale_up = min(2.5, 1200.0 / max(orig_h, orig_w))
        img = cv2.resize(img, (int(orig_w * scale_up), int(orig_h * scale_up)), interpolation=cv2.INTER_CUBIC)
        gray0 = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        upscaled = True

    # 2. Deskew / orientation correction
    skew_deg = _detect_skew_angle(gray0)
    if abs(skew_deg) > 0.35:
        img = _rotate_image(img, skew_deg)
        gray0 = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    h, w = img.shape[:2]

    # 3. Noise removal & adaptive contrast enhancement
    denoised = cv2.bilateralFilter(gray0, 5, 45, 45)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(denoised)
    enhanced_bgr = cv2.cvtColor(enhanced, cv2.COLOR_GRAY2BGR)

    # 4. View-region segmentation via morphological dilation on interior ink
    _, ink = cv2.threshold(enhanced, 190, 255, cv2.THRESH_BINARY_INV)
    # Mask out outer 3% border margin and bottom-right title block candidate
    ink_interior = ink.copy()
    mh, mw = max(4, int(0.03 * h)), max(4, int(0.03 * w))
    ink_interior[:mh, :] = 0
    ink_interior[-mh:, :] = 0
    ink_interior[:, :mw] = 0
    ink_interior[:, -mw:] = 0

    k_size = max(15, int(min(h, w) * 0.035))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k_size, k_size))
    dilated = cv2.dilate(ink_interior, kernel, iterations=2)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    view_regions: List[Dict[str, Any]] = []
    min_view_area = h * w * 0.015
    for idx, cnt in enumerate(contours):
        x, y, cw, ch = cv2.boundingRect(cnt)
        area = cw * ch
        if area < min_view_area:
            continue
        # Exclude full-sheet border box if it still spans > 85% of sheet
        if cw > 0.88 * w and ch > 0.88 * h:
            continue
        # Heuristic: bottom-right dense box is likely title block
        is_title_block = (x > 0.55 * w and y > 0.72 * h and cw < 0.45 * w and ch < 0.28 * h)
        roi = enhanced[y:y + ch, x:x + cw]
        roi_edges = cv2.Canny(roi, 60, 160)
        # Check for 45-degree hatching lines inside view
        roi_lines = cv2.HoughLinesP(roi_edges, 1, np.pi / 180.0, threshold=25, minLineLength=10, maxLineGap=4)
        hatch_cnt = 0
        if roi_lines is not None:
            for ln in roi_lines.reshape(-1, 4)[:200]:
                lx1, ly1, lx2, ly2 = int(ln[0]), int(ln[1]), int(ln[2]), int(ln[3])
                ang = math.degrees(math.atan2(abs(ly2 - ly1), abs(lx2 - lx1)))
                if 38.0 <= ang <= 52.0:
                    hatch_cnt += 1

        view_regions.append({
            "id": f"view_{len(view_regions) + 1}",
            "bboxPx": [int(x), int(y), int(x + cw), int(y + ch)],
            "bboxNorm": [round(x / w, 4), round(y / h, 4), round((x + cw) / w, 4), round((y + ch) / h, 4)],
            "aspectRatio": round(cw / max(1, ch), 3),
            "areaRatio": round(area / max(1, h * w), 4),
            "isTitleBlockCandidate": is_title_block,
            "hatchingDetected": hatch_cnt >= 6,
        })

    # 5. Circle detection for holes/bores/gears
    circles_detected = 0
    circles = cv2.HoughCircles(
        enhanced,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=max(16, min(h, w) // 25),
        param1=120,
        param2=38,
        minRadius=max(6, min(h, w) // 80),
        maxRadius=max(20, min(h, w) // 2),
    )
    if circles is not None:
        circles_detected = int(circles.shape[1])

    return {
        "ok": True,
        "originalResolution": [orig_w, orig_h],
        "processedResolution": [w, h],
        "upscaled": upscaled,
        "skewAngleDeg": round(skew_deg, 3),
        "orientationCorrected": abs(skew_deg) > 0.35,
        "enhancedImageBase64": _encode_png_b64(enhanced_bgr),
        "enhancedMimeType": "image/png",
        "viewRegions": view_regions,
        "circlesDetected": circles_detected,
    }


def validate_multiview_projection(analysis: Dict[str, Any], view_regions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Projects the reconstructed OpenCASCADE B-Rep solid into Front (XZ), Top (XY),
    and Side (YZ) orthographic silhouettes and compares aspect ratios / proportions
    against the segmented drawing views.
    """
    try:
        from reconstruction_export import export_model
        from validate_generation import _load_step_shape
        import vtk
    except Exception as exc:
        return {"available": False, "reason": f"CAD projection dependencies unavailable: {exc}"}

    if not analysis or not isinstance(analysis, dict):
        return {"available": False, "reason": "No analysis provided for multi-view projection."}

    with tempfile.TemporaryDirectory(prefix="reforge_mv_") as tmp_dir:
        try:
            stl_manifest = export_model({
                "analysis": analysis,
                "format": "stl",
                "outDir": tmp_dir,
                "baseName": "mv_part",
            })
        except Exception as exc:
            return {"available": False, "reason": f"Could not generate CAD STL for projection: {exc}"}

        stl_path = stl_manifest.get("path")
        if not stl_path or not os.path.exists(stl_path):
            return {"available": False, "reason": "STL missing after export."}

        reader = vtk.vtkSTLReader()
        reader.SetFileName(stl_path)
        reader.Update()
        poly = reader.GetOutput()
        pts_vtk = poly.GetPoints()
        if pts_vtk is None or pts_vtk.GetNumberOfPoints() == 0:
            return {"available": False, "reason": "Empty STL mesh."}

        pts = np.array([pts_vtk.GetPoint(i) for i in range(pts_vtk.GetNumberOfPoints())], dtype=float)
        mins = pts.min(axis=0)
        maxs = pts.max(axis=0)
        spans = np.maximum(1e-6, maxs - mins)  # [dx, dy, dz]

        # Orthographic view aspect ratios: Top (X/Y), Front (X/Z), Side (Y/Z)
        cad_views = {
            "top": round(float(spans[0] / spans[1]), 3),
            "front": round(float(spans[0] / spans[2]), 3),
            "side": round(float(spans[1] / spans[2]), 3),
        }

        non_title_views = [v for v in (view_regions or []) if not v.get("isTitleBlockCandidate")]
        if not non_title_views:
            return {
                "available": True,
                "multiViewConsistencyPct": None,
                "cadViewAspectRatios": cad_views,
                "matchedViews": [],
                "status": "N/A — No segmented drawing view regions to compare",
            }

        # Match each segmented drawing view to its closest orthographic projection aspect ratio
        matched = []
        scores = []
        for vr in non_title_views:
            ar = float(vr.get("aspectRatio") or 1.0)
            best_name = None
            best_err = 999.0
            for vname, cad_ar in cad_views.items():
                # Allow 90-deg view rotation symmetry in 2D sheet layout
                err = min(
                    abs(ar - cad_ar) / max(cad_ar, 1e-6),
                    abs(ar - (1.0 / max(cad_ar, 1e-6))) / max(1.0 / max(cad_ar, 1e-6), 1e-6),
                )
                if err < best_err:
                    best_err = err
                    best_name = vname
            view_score = max(0.0, 100.0 * (1.0 - min(1.0, best_err)))
            scores.append(view_score)
            matched.append({
                "viewId": vr.get("id"),
                "drawingAspectRatio": round(ar, 3),
                "matchedCadView": best_name,
                "cadAspectRatio": cad_views.get(best_name),
                "consistencyPct": round(view_score, 2),
            })

        overall_mv = round(float(sum(scores) / len(scores)), 2) if scores else None
        return {
            "available": overall_mv is not None,
            "multiViewConsistencyPct": overall_mv,
            "cadViewAspectRatios": cad_views,
            "matchedViews": matched,
            "status": "MEASURED_PROJECTION",
        }


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"Invalid JSON stdin: {exc}"}))
        return 1

    action = payload.get("action")
    if action == "classify":
        res = classify_input_image(payload.get("imageBase64", ""), payload.get("mimeType", "image/png"))
        print(json.dumps({"ok": True, **res}))
        return 0
    if action == "preprocess":
        res = preprocess_and_segment_drawing(payload.get("imageBase64", ""), payload.get("mimeType", "image/png"))
        print(json.dumps(res))
        return 0 if res.get("ok") else 1
    if action == "validate_multiview":
        res = validate_multiview_projection(payload.get("analysis") or {}, payload.get("viewRegions") or [])
        print(json.dumps({"ok": True, **res}))
        return 0

    print(json.dumps({"ok": False, "error": f"Unknown action: {action}"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
