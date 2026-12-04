"""
validate_generation.py — Real B-Rep, Mesh & Reference Geometry Validator.

Builds the reconstructed solid using ``reconstruction_export.py``, checks
OpenCASCADE B-Rep topological validity and STL watertightness, and—when a
ground-truth reference STEP/STL path is supplied—computes real bidirectional
Chamfer Distance, Hausdorff Distance, Surface Deviation/Coverage, Normal
Consistency, and True OpenCASCADE B-Rep Boolean IoU.

Never fabricates metrics: any metric requiring unavailable reference data is
returned as ``null`` (None).
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from typing import Any, Dict, Optional, Tuple

import numpy as np

# Ensure python-engine/exports is importable
EXPORTS_DIR = os.path.dirname(os.path.abspath(__file__))
if EXPORTS_DIR not in sys.path:
    sys.path.insert(0, EXPORTS_DIR)

import cadquery as cq
import vtk
from scipy.spatial import cKDTree
from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.gp import gp_Trsf, gp_Vec
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader

from reconstruction_export import ExportError, export_model


def _load_step_shape(step_path: str):
    reader = STEPControl_Reader()
    status = reader.ReadFile(step_path)
    if status != IFSelect_RetDone:
        return None
    reader.TransferRoots()
    shape = reader.OneShape()
    if shape.IsNull():
        return None
    return shape


def _shape_metrics(shape) -> Dict[str, Any]:
    analyzer = BRepCheck_Analyzer(shape)
    is_valid = bool(analyzer.IsValid())

    v_props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, v_props)
    volume_mm3 = float(v_props.Mass())

    s_props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, s_props)
    surface_area_mm2 = float(s_props.Mass())

    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box)
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    dx = max(0.0, float(xmax - xmin))
    dy = max(0.0, float(ymax - ymin))
    dz = max(0.0, float(zmax - zmin))
    diag = math.sqrt(dx * dx + dy * dy + dz * dz)

    return {
        "brep_valid": is_valid,
        "volume_mm3": round(volume_mm3, 4),
        "surface_area_mm2": round(surface_area_mm2, 4),
        "bbox_mm": {
            "dx": round(dx, 3),
            "dy": round(dy, 3),
            "dz": round(dz, 3),
            "diagonal": round(diag, 3),
        },
    }


def _mesh_quality(stl_path: str) -> Dict[str, Any]:
    reader = vtk.vtkSTLReader()
    reader.SetFileName(stl_path)
    reader.Update()
    poly = reader.GetOutput()
    n_cells = int(poly.GetNumberOfCells())
    n_pts = int(poly.GetNumberOfPoints())

    fe = vtk.vtkFeatureEdges()
    fe.SetInputData(poly)
    fe.BoundaryEdgesOn()
    fe.NonManifoldEdgesOff()
    fe.FeatureEdgesOff()
    fe.ManifoldEdgesOff()
    fe.Update()
    boundary_edges = int(fe.GetOutput().GetNumberOfCells())

    fe_nm = vtk.vtkFeatureEdges()
    fe_nm.SetInputData(poly)
    fe_nm.BoundaryEdgesOff()
    fe_nm.NonManifoldEdgesOn()
    fe_nm.FeatureEdgesOff()
    fe_nm.ManifoldEdgesOff()
    fe_nm.Update()
    non_manifold_edges = int(fe_nm.GetOutput().GetNumberOfCells())

    return {
        "triangle_count": n_cells,
        "vertex_count": n_pts,
        "boundary_edges": boundary_edges,
        "non_manifold_edges": non_manifold_edges,
        "watertight": (n_cells > 0 and boundary_edges == 0 and non_manifold_edges == 0),
    }


def _sample_stl_points_and_normals(
    stl_path: str, num_samples: int = 5000, seed: int = 42
) -> Tuple[Optional[np.ndarray], Optional[np.ndarray]]:
    reader = vtk.vtkSTLReader()
    reader.SetFileName(stl_path)
    reader.Update()
    poly = reader.GetOutput()
    n_cells = poly.GetNumberOfCells()
    if n_cells == 0:
        return None, None

    pts = poly.GetPoints()
    triangles = []
    normals = []
    areas = []
    for i in range(n_cells):
        cell = poly.GetCell(i)
        if cell.GetNumberOfPoints() < 3:
            continue
        p0 = np.array(pts.GetPoint(cell.GetPointId(0)), dtype=float)
        p1 = np.array(pts.GetPoint(cell.GetPointId(1)), dtype=float)
        p2 = np.array(pts.GetPoint(cell.GetPointId(2)), dtype=float)
        cross = np.cross(p1 - p0, p2 - p0)
        norm_len = float(np.linalg.norm(cross))
        area = 0.5 * norm_len
        if area > 1e-9:
            triangles.append((p0, p1, p2))
            normals.append(cross / norm_len)
            areas.append(area)

    if not triangles:
        return None, None

    areas_arr = np.asarray(areas, dtype=float)
    probs = areas_arr / areas_arr.sum()
    rng = np.random.default_rng(seed)
    chosen = rng.choice(len(triangles), size=num_samples, p=probs)

    u = rng.uniform(0.0, 1.0, size=num_samples)
    v = rng.uniform(0.0, 1.0, size=num_samples)
    flip = (u + v) > 1.0
    u[flip] = 1.0 - u[flip]
    v[flip] = 1.0 - v[flip]
    w = 1.0 - u - v

    tri_arr = np.asarray(triangles, dtype=float)
    norm_arr = np.asarray(normals, dtype=float)
    sampled_pts = (
        u[:, None] * tri_arr[chosen, 0]
        + v[:, None] * tri_arr[chosen, 1]
        + w[:, None] * tri_arr[chosen, 2]
    )
    sampled_norms = norm_arr[chosen]
    return sampled_pts, sampled_norms


def _align_shape_centroid(shape_gt, shape_pred):
    """Rigid translation (no scaling) aligning pred bbox center to gt bbox center."""
    try:
        bg, bp = Bnd_Box(), Bnd_Box()
        BRepBndLib.Add_s(shape_gt, bg)
        BRepBndLib.Add_s(shape_pred, bp)
        gx0, gy0, gz0, gx1, gy1, gz1 = bg.Get()
        px0, py0, pz0, px1, py1, pz1 = bp.Get()
        dx = 0.5 * (gx0 + gx1) - 0.5 * (px0 + px1)
        dy = 0.5 * (gy0 + gy1) - 0.5 * (py0 + py1)
        dz = 0.5 * (gz0 + gz1) - 0.5 * (pz0 + pz1)
        trsf = gp_Trsf()
        trsf.SetTranslation(gp_Vec(dx, dy, dz))
        return BRepBuilderAPI_Transform(shape_pred, trsf, True).Shape()
    except Exception:
        return shape_pred


def _compute_brep_boolean_iou(shape_gt, shape_pred) -> Optional[float]:
    try:
        aligned_pred = _align_shape_centroid(shape_gt, shape_pred)
        common = BRepAlgoAPI_Common(shape_gt, aligned_pred)
        fuse = BRepAlgoAPI_Fuse(shape_gt, aligned_pred)
        pc, pf = GProp_GProps(), GProp_GProps()
        BRepGProp.VolumeProperties_s(common.Shape(), pc)
        BRepGProp.VolumeProperties_s(fuse.Shape(), pf)
        inter_v = max(0.0, float(pc.Mass()))
        union_v = max(0.0, float(pf.Mass()))
        if union_v <= 1e-9:
            return 0.0
        return round(min(100.0, (inter_v / union_v) * 100.0), 3)
    except Exception:
        return None


def _compare_with_reference(
    pred_step: str,
    pred_stl: str,
    pred_shape,
    pred_vol: float,
    pred_diag: float,
    ref_path: str,
    tmp_dir: str,
    tolerance_mm: Optional[float] = None,
) -> Dict[str, Any]:
    if not ref_path or not os.path.exists(ref_path):
        return {"reference_available": False}

    ext = os.path.splitext(ref_path)[1].lower()
    ref_step = ref_path if ext in (".step", ".stp") else None
    ref_stl = ref_path if ext == ".stl" else None

    ref_shape = None
    if ref_step:
        ref_shape = _load_step_shape(ref_step)
        if ref_shape is not None and not ref_stl:
            ref_stl = os.path.join(tmp_dir, "ref_converted.stl")
            cq.exporters.export(cq.Shape.cast(ref_shape), ref_stl)

    if not ref_stl or not os.path.exists(ref_stl):
        return {"reference_available": False, "reference_error": "Could not load reference STL/STEP."}

    pts_gt, norms_gt = _sample_stl_points_and_normals(ref_stl, num_samples=5000, seed=42)
    pts_pr, norms_pr = _sample_stl_points_and_normals(pred_stl, num_samples=5000, seed=42)
    if pts_gt is None or pts_pr is None:
        return {"reference_available": False, "reference_error": "Empty STL surface during sampling."}

    # Rigid centroid translation (no scale fitting) so centered CAD solids match Z=[0, h] references
    centroid_shift = np.mean(pts_gt, axis=0) - np.mean(pts_pr, axis=0)
    pts_pr = pts_pr + centroid_shift

    tree_gt = cKDTree(pts_gt)
    tree_pred = cKDTree(pts_pr)

    d_p2g, idx_p2g = tree_gt.query(pts_pr, k=1)
    d_g2p, idx_g2p = tree_pred.query(pts_gt, k=1)
    all_d = np.concatenate([d_p2g, d_g2p])

    chamfer_mean = float(0.5 * (np.mean(d_p2g) + np.mean(d_g2p)))
    chamfer_median = float(np.median(all_d))
    chamfer_std = float(np.std(all_d))
    hausdorff_max = float(max(np.max(d_p2g), np.max(d_g2p)))
    hausdorff_mean = chamfer_mean

    surf_dev_mean = float(np.mean(d_g2p))
    surf_dev_rms = float(np.sqrt(np.mean(d_g2p ** 2)))

    gt_span = np.ptp(pts_gt, axis=0)
    gt_diag = float(np.linalg.norm(gt_span))
    tol = float(tolerance_mm) if tolerance_mm and tolerance_mm > 0 else max(1.0, 0.02 * max(gt_diag, pred_diag, 1.0))
    coverage_pct = float(np.mean(d_g2p <= tol) * 100.0)

    dot_p2g = np.abs(np.sum(norms_pr * norms_gt[idx_p2g], axis=1))
    dot_g2p = np.abs(np.sum(norms_gt * norms_pr[idx_g2p], axis=1))
    normal_consistency_pct = float(0.5 * (np.mean(dot_p2g) + np.mean(dot_g2p)) * 100.0)

    brep_iou = _compute_brep_boolean_iou(ref_shape, pred_shape) if (ref_shape is not None and pred_shape is not None) else None

    vol_err_pct = None
    if ref_shape is not None:
        p_ref = GProp_GProps()
        BRepGProp.VolumeProperties_s(ref_shape, p_ref)
        ref_vol = float(p_ref.Mass())
        if ref_vol > 1e-6:
            vol_err_pct = round(abs(pred_vol - ref_vol) / ref_vol * 100.0, 3)

    return {
        "reference_available": True,
        "reference_diagonal_mm": round(gt_diag, 3),
        "tolerance_mm": round(tol, 3),
        "chamfer_mean_mm": round(chamfer_mean, 4),
        "chamfer_median_mm": round(chamfer_median, 4),
        "chamfer_std_mm": round(chamfer_std, 4),
        "hausdorff_max_mm": round(hausdorff_max, 4),
        "hausdorff_mean_mm": round(hausdorff_mean, 4),
        "surface_deviation_mean_mm": round(surf_dev_mean, 4),
        "surface_deviation_rms_mm": round(surf_dev_rms, 4),
        "surface_coverage_pct": round(coverage_pct, 2),
        "normal_consistency_pct": round(normal_consistency_pct, 2),
        "volumetric_iou_pct": brep_iou,
        "volume_error_pct": vol_err_pct,
    }


def validate_generation(payload: Dict[str, Any]) -> Dict[str, Any]:
    analysis = payload.get("analysis")
    ref_path = payload.get("referenceGeometryPath")
    tolerance_mm = payload.get("toleranceMm")

    with tempfile.TemporaryDirectory(prefix="reforge_val_") as tmp_dir:
        try:
            step_manifest = export_model({
                "analysis": analysis,
                "format": "step",
                "outDir": tmp_dir,
                "baseName": "validated_part",
            })
            stl_manifest = export_model({
                "analysis": analysis,
                "format": "stl",
                "outDir": tmp_dir,
                "baseName": "validated_part",
            })
        except ExportError as exc:
            return {
                "ok": False,
                "stage": exc.stage,
                "error": exc.message,
                "brep_valid": False,
                "watertight": False,
                "reference_available": bool(ref_path and os.path.exists(ref_path)),
            }
        except Exception as exc:
            return {
                "ok": False,
                "stage": "validation",
                "error": str(exc),
                "brep_valid": False,
                "watertight": False,
                "reference_available": bool(ref_path and os.path.exists(ref_path)),
            }

        step_path = step_manifest["path"]
        stl_path = stl_manifest["path"]
        pred_shape = _load_step_shape(step_path)
        if pred_shape is None:
            return {
                "ok": False,
                "stage": "brep_load",
                "error": "Exported STEP file produced a null OpenCASCADE shape.",
                "brep_valid": False,
                "watertight": False,
            }

        shape_info = _shape_metrics(pred_shape)
        mesh_info = _mesh_quality(stl_path)
        ref_info = _compare_with_reference(
            step_path,
            stl_path,
            pred_shape,
            shape_info["volume_mm3"],
            shape_info["bbox_mm"]["diagonal"],
            ref_path,
            tmp_dir,
            tolerance_mm,
        )

        return {
            "ok": True,
            "solids": step_manifest.get("solids", 1),
            "step_bytes": step_manifest.get("bytes", 0),
            "stl_bytes": stl_manifest.get("bytes", 0),
            "warnings": step_manifest.get("warnings", []),
            **shape_info,
            **mesh_info,
            **ref_info,
        }


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception as exc:
        print(json.dumps({"ok": False, "stage": "input", "error": f"Invalid JSON input: {exc}"}))
        return 1

    result = validate_generation(payload)
    print(json.dumps(result))
    return 0 if result.get("ok") else 0


if __name__ == "__main__":
    raise SystemExit(main())
