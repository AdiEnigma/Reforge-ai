"""
pipeline.py — Orchestrates image_io → quality → segmentation → opencv → depth per image.
Uses asyncio concurrency limits and per-request timeouts.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import List, Optional

import numpy as np

import config
from schemas import (
    ImageInput,
    ImageResult,
    ProcessResponse,
    Quality,
    SegmentationResult,
    OpenCVResult,
    DepthResult,
    CalibrationResult,
    DeviceInfo,
    ContourFeature,
    CircleCandidate,
    EllipseCandidate,
    LineCandidate,
    BoundingBox,
    SymmetryHint,
    ToothCountResult,
    ToothMethod,
    ToothTip,
)
from vision.image_io import decode_and_validate_image
from vision.quality import compute_quality
from vision.opencv_features import extract_features
from vision.model_registry import registry

logger = logging.getLogger(__name__)

_semaphore: Optional[asyncio.Semaphore] = None


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore
    loop = asyncio.get_running_loop()
    if _semaphore is None or getattr(_semaphore, "_loop", None) is not loop:
        _semaphore = asyncio.Semaphore(config.VISION_MAX_CONCURRENCY)
    return _semaphore


def _build_segmentation_result(seg_dict: dict) -> SegmentationResult:
    return SegmentationResult(
        status=seg_dict.get("status", "unavailable"),
        bbox_xyxy_px=seg_dict.get("bbox_xyxy_px"),
        boundary_polygon_px=seg_dict.get("boundary_polygon_px"),
        mask_area_ratio=seg_dict.get("mask_area_ratio"),
        candidate_count=seg_dict.get("candidate_count", 0),
        score=seg_dict.get("score"),
        needs_user_selection=seg_dict.get("needs_user_selection", False),
        preview_ref=seg_dict.get("preview_ref"),
        warnings=seg_dict.get("warnings", []),
    )


def _build_opencv_result(cv_dict: dict) -> OpenCVResult:
    contours = [
        ContourFeature(
            type=c["type"],
            image_index=c["image_index"],
            points_px=c["points_px"],
            area_px2=c["area_px2"],
            perimeter_px=c["perimeter_px"],
            circularity=c["circularity"],
            solidity=c["solidity"],
            hierarchy_level=c["hierarchy_level"],
            confidence=c["confidence"],
            provenance=c.get("provenance", "opencv"),
            warnings=c.get("warnings", []),
        )
        for c in cv_dict.get("contours", [])
    ]
    circles = [
        CircleCandidate(
            type=c.get("type", "circle_candidate"),
            image_index=c["image_index"],
            cx_px=c["cx_px"],
            cy_px=c["cy_px"],
            radius_px=c["radius_px"],
            confidence=c["confidence"],
            provenance=c.get("provenance", "opencv"),
            warnings=c.get("warnings", []),
        )
        for c in cv_dict.get("circles", [])
    ]
    ellipses = [
        EllipseCandidate(
            type=c.get("type", "ellipse_candidate"),
            image_index=c["image_index"],
            cx_px=c["cx_px"],
            cy_px=c["cy_px"],
            axes_px=c["axes_px"],
            angle_deg=c["angle_deg"],
            confidence=c["confidence"],
            provenance=c.get("provenance", "opencv"),
            warnings=c.get("warnings", []),
        )
        for c in cv_dict.get("ellipses", [])
    ]
    lines = [
        LineCandidate(
            type=c.get("type", "line_candidate"),
            image_index=c["image_index"],
            x1_px=c["x1_px"],
            y1_px=c["y1_px"],
            x2_px=c["x2_px"],
            y2_px=c["y2_px"],
            length_px=c["length_px"],
            angle_deg=c["angle_deg"],
            confidence=c["confidence"],
            provenance=c.get("provenance", "opencv"),
            warnings=c.get("warnings", []),
        )
        for c in cv_dict.get("lines", [])
    ]
    bb_raw = cv_dict.get("bounding_box")
    bounding_box = None
    if bb_raw:
        bounding_box = BoundingBox(
            axis_aligned=bb_raw.get("axis_aligned"),
            rotated_center_px=bb_raw.get("rotated_center_px"),
            rotated_size_px=bb_raw.get("rotated_size_px"),
            rotated_angle_deg=bb_raw.get("rotated_angle_deg"),
        )
    sh_raw = cv_dict.get("symmetry_hints")
    symmetry_hints = None
    if sh_raw:
        symmetry_hints = SymmetryHint(
            bilateral=sh_raw.get("bilateral", False),
            rotational=sh_raw.get("rotational", False),
            rotational_order=sh_raw.get("rotational_order"),
            spectral_confidence=float(sh_raw.get("spectral_confidence", 0.0)),
            detected_frequencies=sh_raw.get("detected_frequencies", []),
        )
    tooth_raw = cv_dict.get("tooth_count")
    tooth_count = None
    if tooth_raw:
        tooth_count = ToothCountResult(
            image_index=int(tooth_raw.get("image_index", 0)),
            status=tooth_raw.get("status", "unavailable"),
            count=tooth_raw.get("count"),
            confidence=float(tooth_raw.get("confidence", 0.0)),
            center_px=tooth_raw.get("center_px"),
            outer_radius_px=tooth_raw.get("outer_radius_px"),
            methods=[
                ToothMethod(
                    method=m.get("method", "unknown"),
                    count=m.get("count"),
                    confidence=float(m.get("confidence", 0.0)),
                )
                for m in tooth_raw.get("methods", [])
            ],
            teeth=[
                ToothTip(
                    angle_deg=float(t["angle_deg"]),
                    x_px=float(t["x_px"]),
                    y_px=float(t["y_px"]),
                    radius_px=float(t["radius_px"]),
                    confidence=float(t.get("confidence", 0.0)),
                )
                for t in tooth_raw.get("teeth", [])
            ],
            warnings=tooth_raw.get("warnings", []),
        )
    return OpenCVResult(
        contours=contours,
        circles=circles,
        ellipses=ellipses,
        lines=lines,
        bounding_box=bounding_box,
        symmetry_hints=symmetry_hints,
        radial_profile=cv_dict.get("radial_profile"),
        tooth_count=tooth_count,
        warnings=cv_dict.get("warnings", []),
    )


def _build_depth_result(depth_dict: dict) -> DepthResult:
    warnings = depth_dict.get("warnings") or ["Relative depth only; not a measurement in millimetres."]
    return DepthResult(
        status=depth_dict.get("status", "unavailable"),
        depth_type=depth_dict.get("depth_type", "relative"),
        metric=False,  # strictly non-metric
        preview_ref=depth_dict.get("preview_ref"),
        depth_grid=depth_dict.get("depth_grid"),
        warnings=warnings,
    )


from vision.calibration import detect_a4_paper_corners


def _estimate_calibration(reference: Optional[dict], cv_dict: dict, rgb: Optional[np.ndarray] = None) -> CalibrationResult:
    """
    Attempt pixel-to-mm calibration:
    1. Automatic A4 Paper fiducial detection (210mm x 297mm planar homography).
    2. User provided known dimension reference (outerDiameter or known_diameter_mm).
    3. Explicit reference object (e.g. calibration target).
    If ambiguous or unsupported view, remains uncalibrated.
    """
    # 1. Automatic A4 Paper benchmark detection
    if rgb is not None:
        try:
            a4_info = detect_a4_paper_corners(rgb)
            if a4_info:
                logger.info(
                    "Calibrated from ISO 216 A4 Paper reference: %.4f mm/px, confidence=%.2f (%s)",
                    a4_info["mm_per_pixel"],
                    a4_info["confidence"],
                    a4_info["orientation"],
                )
                return CalibrationResult(
                    status="calibrated",
                    mm_per_pixel=round(a4_info["mm_per_pixel"], 4),
                    source="iso_216_a4_paper",
                    confidence=a4_info["confidence"],
                    corners_px=a4_info["corners_px"],
                    homography_matrix=a4_info["homography_matrix"],
                    reference_type="a4_paper",
                    warnings=[],
                )
        except Exception as exc:
            logger.warning("A4 paper calibration check error: %s", exc)

    # 2. User-provided dimension reference
    if reference and isinstance(reference, dict):
        known_diam = reference.get("outerDiameter") or reference.get("known_diameter_mm")
        circles = cv_dict.get("circles", [])

        if known_diam and circles:
            high_conf_circles = [c for c in circles if c.get("confidence", 0) > 0.8]
            if len(high_conf_circles) == 1:
                r_px = high_conf_circles[0]["radius_px"]
                diam_px = 2.0 * r_px
                if diam_px > 5:
                    mm_per_px = float(known_diam) / diam_px
                    return CalibrationResult(
                        status="calibrated",
                        mm_per_pixel=round(mm_per_px, 4),
                        source="outerDiameter_to_circle",
                        confidence=0.85,
                        reference_type="user_reference",
                        warnings=[],
                    )

    return CalibrationResult(
        status="uncalibrated",
        mm_per_pixel=None,
        source=None,
        confidence=0.0,
        warnings=["No reliable single-view reference calibration match found; uncalibrated."],
    )


def _process_single_image(image_input: ImageInput, reference: Optional[dict]) -> ImageResult:
    """Process a single image end-to-end synchronously."""
    warnings: List[str] = []

    # --- decode & validate ---
    io_result = decode_and_validate_image(image_input)

    rgb: np.ndarray = io_result["rgb"]
    working_rgb: np.ndarray = io_result["working_rgb"]
    orig_w: int = io_result["original_width"]
    orig_h: int = io_result["original_height"]
    scale_x: float = io_result.get("scale_x", 1.0)
    scale_y: float = io_result.get("scale_y", 1.0)

    # --- quality ---
    quality_dict = compute_quality(rgb)
    quality = Quality(**quality_dict)

    # --- segmentation (SAM2) ---
    seg_dict = {
        "status": "unavailable",
        "bbox_xyxy_px": None,
        "mask_area_ratio": None,
        "candidate_count": 0,
        "score": None,
        "needs_user_selection": False,
        "warnings": [],
    }
    if config.VISION_SAM2_ENABLED and registry.sam2_loaded:
        try:
            seg_dict = registry.sam2.segment(working_rgb)
            # Scale bbox back to original image coordinates if needed
            if seg_dict.get("bbox_xyxy_px") and (scale_x != 1.0 or scale_y != 1.0):
                x1, y1, x2, y2 = seg_dict["bbox_xyxy_px"]
                seg_dict["bbox_xyxy_px"] = [
                    round(x1 * scale_x, 1),
                    round(y1 * scale_y, 1),
                    round(x2 * scale_x, 1),
                    round(y2 * scale_y, 1),
                ]
        except Exception as exc:
            if config.VISION_FAIL_OPEN:
                warnings.append(f"SAM2 error (fail-open): {exc}")
            else:
                raise

    # --- opencv features ---
    raw_seg_mask = seg_dict.pop("_mask_uint8", None)
    mask: Optional[np.ndarray] = None
    h, w = rgb.shape[:2]
    if raw_seg_mask is not None and isinstance(raw_seg_mask, np.ndarray) and raw_seg_mask.size > 0:
        if raw_seg_mask.shape[:2] != (h, w):
            import cv2  # type: ignore
            mask = cv2.resize(raw_seg_mask, (w, h), interpolation=cv2.INTER_NEAREST)
        else:
            mask = raw_seg_mask
    elif seg_dict.get("boundary_polygon_px") and len(seg_dict["boundary_polygon_px"]) >= 3:
        import cv2  # type: ignore
        poly = np.array(seg_dict["boundary_polygon_px"], dtype=np.int32).reshape((-1, 1, 2))
        mask = np.zeros((h, w), dtype=np.uint8)
        cv2.fillPoly(mask, [poly], 255)

    cv_dict = {"contours": [], "circles": [], "ellipses": [], "lines": [], "bounding_boxes": [], "symmetry_hints": [], "tooth_count": None, "warnings": []}
    try:
        cv_dict = extract_features(rgb, mask=mask, image_index=image_input.image_index)
    except Exception as exc:
        if config.VISION_FAIL_OPEN:
            warnings.append(f"OpenCV features extraction warning: {exc}")
        else:
            raise

    # --- depth ---
    depth_dict = {
        "status": "unavailable",
        "depth_type": "relative",
        "metric": False,
        "preview_ref": None,
        "warnings": ["Relative depth only; not a measurement in millimetres."],
    }
    if config.VISION_DEPTH_ENABLED and registry.depth_loaded:
        try:
            depth_dict = registry.depth.estimate(working_rgb, mask=mask)
        except Exception as exc:
            if config.VISION_FAIL_OPEN:
                warnings.append(f"Depth error (fail-open): {exc}")
            else:
                raise

    # --- calibration ---
    cal_result = _estimate_calibration(reference, cv_dict, rgb=rgb)

    return ImageResult(
        image_index=image_input.image_index,
        width=orig_w,
        height=orig_h,
        orientation_applied=io_result["orientation_applied"],
        quality=quality,
        segmentation=_build_segmentation_result(seg_dict),
        opencv=_build_opencv_result(cv_dict),
        depth=_build_depth_result(depth_dict),
        calibration=cal_result,
        warnings=warnings,
    )


def _make_error_result(image_index: int, error_msg: str) -> ImageResult:
    """Create a minimal ImageResult for a failed image."""
    return ImageResult(
        image_index=image_index,
        width=0,
        height=0,
        orientation_applied=False,
        quality=Quality(blur_score=0.0, contrast_score=0.0, clipped_fraction=0.0, foreground_occupancy=0.0),
        segmentation=SegmentationResult(status="unavailable", warnings=[error_msg]),
        opencv=OpenCVResult(warnings=[error_msg]),
        depth=DepthResult(
            status="unavailable",
            depth_type="relative",
            metric=False,
            warnings=["Relative depth only; not a measurement in millimetres.", error_msg],
        ),
        calibration=CalibrationResult(status="uncalibrated"),
        warnings=[error_msg],
    )


async def process_images(
    images: List[ImageInput],
    reference: Optional[dict] = None,
) -> ProcessResponse:
    """
    Orchestrate processing for all images in the request.
    Preserves original image_index order in output.
    """
    registry.initialize()

    warnings: List[str] = []
    image_results: List[ImageResult] = []

    for img in images:
        try:
            start_t = time.perf_counter()
            result = _process_single_image(img, reference)
            elapsed = time.perf_counter() - start_t
            if elapsed > config.VISION_REQUEST_TIMEOUT_SECONDS:
                timeout_msg = f"Image {img.image_index} timed out after {config.VISION_REQUEST_TIMEOUT_SECONDS}s"
                if config.VISION_FAIL_OPEN:
                    logger.warning(timeout_msg)
                    warnings.append(timeout_msg)
                    image_results.append(_make_error_result(img.image_index, timeout_msg))
                    continue
                else:
                    raise TimeoutError(timeout_msg)
            image_results.append(result)
        except ValueError as val_err:
            raise val_err
        except TimeoutError as to_err:
            if config.VISION_FAIL_OPEN:
                timeout_msg = str(to_err)
                warnings.append(timeout_msg)
                image_results.append(_make_error_result(img.image_index, timeout_msg))
            else:
                raise
        except Exception as exc:
            if config.VISION_FAIL_OPEN:
                logger.warning("Image %d failed (fail-open): %s", img.image_index, exc)
                warnings.append(f"Image {img.image_index} failed: {exc}")
                image_results.append(_make_error_result(img.image_index, str(exc)))
            else:
                raise exc

    image_results.sort(key=lambda r: r.image_index)

    overall_status = "ok"
    if any(img.segmentation.status in ("ambiguous", "needs_user_selection") or img.segmentation.needs_user_selection for img in image_results):
        overall_status = "needs_review"
    elif any(img.segmentation.status == "low_confidence" for img in image_results):
        overall_status = "needs_review"
    elif warnings:
        overall_status = "partial"

    return ProcessResponse(
        schema_version="1.0",
        status=overall_status,
        device=DeviceInfo(
            requested=config.VISION_DEVICE,
            actual=registry.device,
            sam2_loaded=registry.sam2_loaded,
            depth_loaded=registry.depth_loaded,
        ),
        images=image_results,
        warnings=warnings,
    )
