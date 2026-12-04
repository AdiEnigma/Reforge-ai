/**
 * generation-report.js
 * Formats and prints the mandatory backend terminal report for every
 * Generate and Regenerate operation (including failed or partial runs).
 */

const NA_TEXT = "N/A — Insufficient validation data";

function fmtPct(val, basis = null) {
  if (typeof val !== "number" || !Number.isFinite(val)) return NA_TEXT;
  if (basis === "ESTIMATED") return `${val.toFixed(2)}% (Estimated)`;
  if (basis === "MEASURED") return `${val.toFixed(2)}% (Measured)`;
  return `${val.toFixed(2)}%`;
}

function fmtNum(val, unit = "") {
  if (typeof val !== "number" || !Number.isFinite(val)) return NA_TEXT;
  return unit ? `${val} ${unit}` : String(val);
}

export function formatGenerationReport(entry) {
  const {
    generationId,
    timestamp,
    inputImages = [],
    generationType = "generate",
    reconstructionStatus = "FAILED",
    metrics = {},
    validation = {},
    dataReliability = {},
    detectedIssues = [],
    refinement = {},
    reconstructedDimensions = {},
  } = entry || {};

  const imageListStr = inputImages.length > 0 ? inputImages.join(", ") : "inline-upload";
  const feat = metrics.featureDetails || {};
  const dim = metrics.dimensionalDetails || {};

  const lines = [
    "",
    "============================================================",
    "                 REFORGE AI — GENERATION REPORT",
    "============================================================",
    "",
    `Generation ID: ${generationId || "unknown"} (${String(generationType).toUpperCase()})`,
    `Timestamp: ${timestamp || new Date().toISOString()}`,
    `Input Image: ${imageListStr}`,
    `Reconstruction Status: ${reconstructionStatus}`,
    "",
    "-------------------- ACCURACY METRICS ----------------------",
    "",
    `Dimensional Accuracy:              ${fmtPct(metrics.dimensionalAccuracyPct, metrics.metricBasis?.dimensional)}`,
    `Geometric Reconstruction Accuracy: ${fmtPct(metrics.geometricReconstructionAccuracyPct, metrics.metricBasis?.geometric)}`,
    `Feature Accuracy:                  ${fmtPct(metrics.featureAccuracyPct, metrics.metricBasis?.feature)}`,
    `Surface Reconstruction Accuracy:   ${fmtPct(metrics.surfaceReconstructionAccuracyPct, metrics.metricBasis?.surface)}`,
    `Structural Completeness:           ${fmtPct(metrics.structuralCompletenessPct, metrics.metricBasis?.structural)}`,
    `Overall Reconstruction Score:      ${fmtPct(metrics.overallReconstructionScorePct, metrics.metricBasis?.overall)}`,
  ];

  if (Array.isArray(metrics.overallContributingMetrics) && metrics.overallContributingMetrics.length > 0) {
    const wStr = metrics.overallContributingMetrics
      .map((c) => `${c.metric}=${c.valuePct}% (w=${c.normalizedWeight})`)
      .join(", ");
    lines.push(`  Contributing Weights: ${wStr}`);
  }

  lines.push(
    "",
    "-------------------- FEATURE VALIDATION --------------------",
    "",
    `Features Detected: ${feat.detectedCount ?? 0}`,
    `Features Reconstructed: ${feat.reconstructedCount ?? 0}`,
    `Features Missing: ${feat.missingCount ?? 0}`,
    `Features Uncertain: ${feat.uncertainCount ?? 0}`,
  );

  if (feat.available) {
    lines.push(
      `Precision: ${fmtPct(feat.precisionPct)} | Recall: ${fmtPct(feat.recallPct)} | F1: ${fmtPct(feat.f1Pct)}`,
    );
  }
  if (Array.isArray(feat.items) && feat.items.length > 0) {
    for (const item of feat.items) {
      if (item.reference !== undefined) {
        lines.push(`  - ${item.name}: ref=${item.reference}, pred=${item.reconstructed ?? "null"} [${item.status}]`);
      } else {
        lines.push(`  - ${item.name}: count=${item.count ?? 1} [${item.status}]`);
      }
    }
  } else {
    lines.push("  - No discrete features extracted.");
  }

  lines.push(
    "",
    "-------------------- DIMENSION VALIDATION ------------------",
    "",
    `Validation Status: ${dim.status || NA_TEXT}`,
  );

  if (Array.isArray(dim.comparisons) && dim.comparisons.length > 0) {
    for (const c of dim.comparisons) {
      lines.push(
        `  - ${c.dimension}: ref=${fmtNum(c.referenceMm, "mm")} | pred=${fmtNum(c.reconstructedMm, "mm")} | abs_err=${fmtNum(c.absoluteErrorMm, "mm")} (${fmtPct(c.percentageErrorPct)}) [${c.status}]`
      );
    }
    lines.push(`  Aggregates: MAE=${fmtNum(dim.maeMm, "mm")} | RMSE=${fmtNum(dim.rmseMm, "mm")} | MAPE=${fmtPct(dim.mapePct)}`);
  } else {
    const dimsPreview = Object.entries(reconstructedDimensions || {})
      .filter(([, v]) => v !== null && v !== undefined)
      .map(([k, v]) => `${k}=${v}mm`)
      .join(", ");
    lines.push(`  Reconstructed Dimensions (unvalidated): ${dimsPreview || "None"}`);
  }

  lines.push(
    "",
    "-------------------- GEOMETRY VALIDATION -------------------",
    "",
    `B-Rep Validation (OpenCASCADE): ${validation?.brep_valid ? "VALID" : "INVALID / NOT GENERATED"}`,
    `Mesh Watertightness (STL): ${validation?.watertight ? "WATERTIGHT" : "NON-WATERTIGHT / NOT GENERATED"} (boundary_edges=${validation?.boundary_edges ?? "N/A"}, non_manifold=${validation?.non_manifold_edges ?? "N/A"})`,
    `Volume: ${fmtNum(validation?.volume_mm3, "mm^3")} | BBox (mm): ${validation?.bbox_mm ? `${validation.bbox_mm.dx} x ${validation.bbox_mm.dy} x ${validation.bbox_mm.dz}` : "N/A"}`,
    `Point-Cloud Chamfer (mean/median/std): ${fmtNum(validation?.chamfer_mean_mm, "mm")} / ${fmtNum(validation?.chamfer_median_mm, "mm")} / ${fmtNum(validation?.chamfer_std_mm, "mm")}`,
    `Hausdorff Max: ${fmtNum(validation?.hausdorff_max_mm, "mm")} | B-Rep Volumetric IoU: ${fmtPct(validation?.volumetric_iou_pct)}`,
    `Surface Deviation (mean/rms): ${fmtNum(validation?.surface_deviation_mean_mm, "mm")} / ${fmtNum(validation?.surface_deviation_rms_mm, "mm")} | Coverage: ${fmtPct(validation?.surface_coverage_pct)} | Normal Consistency: ${fmtPct(validation?.normal_consistency_pct)}`,
    "",
    "-------------------- DATA RELIABILITY ----------------------",
    "",
    `Reference Geometry: ${dataReliability.referenceGeometry || "Unavailable"}`,
    `Reference Dimensions: ${dataReliability.referenceDimensions || "Unavailable"}`,
    `Image Scale: ${dataReliability.imageScale || "Unknown"}`,
    `Depth Information: ${dataReliability.depthInformation || "Unavailable"}`,
    "",
    "-------------------- DETECTED ISSUES -----------------------",
    "",
  );

  if (Array.isArray(detectedIssues) && detectedIssues.length > 0) {
    for (const issue of detectedIssues) {
      lines.push(`  - ${issue}`);
    }
  } else {
    lines.push("  - None detected.");
  }

  lines.push(
    "",
    "-------------------- REFINEMENT -----------------------------",
    "",
    `Refinement Performed: ${refinement.performed ? "Yes" : "No"}`,
    `Iterations: ${refinement.iterations ?? 0}`,
    `Final Validation Status: ${refinement.finalValidationStatus || "VALIDATION_FAILED"}`,
  );

  if (Array.isArray(refinement.changes) && refinement.changes.length > 0) {
    for (const ch of refinement.changes) {
      lines.push(`  - ${ch}`);
    }
  }

  if (entry?.drawingMetrics) {
    const dm = entry.drawingMetrics;
    const tol = dm.toleranceCompliance || {};
    const mv = dm.multiViewValidation || {};
    lines.push(
      "",
      "-------------- ENGINEERING DRAWING VALIDATION --------------",
      "",
      `Drawing Detection Confidence:      ${fmtPct(dm.drawingDetectionConfidencePct)}`,
      `Drawing Interpretation Confidence: ${fmtPct(dm.drawingInterpretationConfidencePct)}`,
      `OCR / Dimension Extraction Conf.:  ${fmtPct(dm.ocrExtractionConfidencePct)}`,
      `Explicit Dimension Coverage:       ${fmtPct(dm.explicitDimensionCoveragePct)}`,
      `Derived Dimension Coverage:        ${fmtPct(dm.derivedDimensionCoveragePct)}`,
      `Tolerance Compliance:              ${tol.available ? `${fmtPct(tol.toleranceCompliancePct)} (${tol.passedCount}/${tol.checkedCount} passed)` : (tol.status || NA_TEXT)}`,
      `Multi-View Consistency:            ${mv.available ? fmtPct(mv.multiViewConsistencyPct) : (mv.status || NA_TEXT)}`,
      `Views Identified:                  ${(dm.viewsDetected || []).join(", ") || "None"}`,
      `Specification Conflicts:           ${dm.conflictsDetected ?? 0} | Unresolved Specs: ${dm.unresolvedCount ?? 0}`,
    );
  }

  lines.push(
    "",
    "============================================================",
    "",
  );

  return lines.join("\n");
}

export function printGenerationReport(entry) {
  const reportText = formatGenerationReport(entry);
  console.log(reportText);
  return reportText;
}
