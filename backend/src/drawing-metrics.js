/**
 * drawing-metrics.js
 * Drawing-specific validation & metrics wrapper around generation-metrics.js:
 *  - Uses the drawing's EXPLICIT and DERIVED specifications as reference
 *    dimensions & features for real dimensional/feature deviation measurement.
 *  - Evaluates tolerance compliance against annotated ± tolerances.
 *  - Runs multi-view orthographic CAD projection validation.
 *  - Never fabricates ground-truth metrics when validation data is missing.
 */

import { evaluateAndRefineGeneration, extractReconstructedDimensions } from "./generation-metrics.js";
import { validateDrawingMultiview } from "./drawing-adapter.js";

function round(v, d = 2) {
  if (!Number.isFinite(v)) return null;
  const f = 10 ** d;
  return Math.round(v * f) / f;
}

export function evaluateToleranceCompliance(spec, reconstructedDims) {
  const specs = Array.isArray(spec?.specifications) ? spec.specifications : [];
  const toleranced = specs.filter(
    (s) => s.valueMm !== null && (s.tolerance?.plusMm !== null || s.tolerance?.minusMm !== null)
  );
  if (toleranced.length === 0) {
    return {
      available: false,
      toleranceCompliancePct: null,
      checkedCount: 0,
      passedCount: 0,
      items: [],
      status: "N/A — No dimensional tolerances annotated in drawing",
    };
  }

  const items = [];
  let passed = 0;
  for (const s of toleranced) {
    const pred = reconstructedDims?.[s.canonicalKey];
    const plus = s.tolerance?.plusMm ?? s.tolerance?.minusMm ?? 0;
    const minus = s.tolerance?.minusMm ?? s.tolerance?.plusMm ?? 0;
    if (typeof pred !== "number" || !Number.isFinite(pred)) {
      items.push({
        name: s.name,
        nominalMm: s.valueMm,
        plusMm: plus,
        minusMm: minus,
        reconstructedMm: null,
        pass: false,
        status: "UNMEASURED",
      });
      continue;
    }
    const minOk = s.valueMm - Math.abs(minus) - 1e-4;
    const maxOk = s.valueMm + Math.abs(plus) + 1e-4;
    const ok = pred >= minOk && pred <= maxOk;
    if (ok) passed += 1;
    items.push({
      name: s.name,
      nominalMm: s.valueMm,
      plusMm: plus,
      minusMm: minus,
      reconstructedMm: pred,
      deviationMm: round(pred - s.valueMm, 3),
      pass: ok,
      status: ok ? "PASS" : "OUT_OF_TOLERANCE",
    });
  }

  return {
    available: true,
    toleranceCompliancePct: round((passed / toleranced.length) * 100, 2),
    checkedCount: toleranced.length,
    passedCount: passed,
    items,
    status: "MEASURED",
  };
}

export async function evaluateDrawingGeneration({
  analysis,
  spec,
  classification = null,
  reference = {},
  referenceGeometryPath = null,
}) {
  // Build referenceDimensions strictly from EXPLICIT and DERIVED drawing specs
  const referenceDimensions = {};
  for (const s of spec?.specifications || []) {
    if ((s.evidenceStatus === "EXPLICIT" || s.evidenceStatus === "DERIVED") && typeof s.valueMm === "number") {
      if (referenceDimensions[s.canonicalKey] === undefined) {
        referenceDimensions[s.canonicalKey] = s.valueMm;
      }
    }
  }

  // Build referenceFeatures from drawing feature list
  const feats = Array.isArray(spec?.features) ? spec.features : [];
  const totalHoles = feats
    .filter((f) => f.type.includes("hole") || f.type.includes("bore") || f.type.includes("bolt"))
    .reduce((sum, f) => sum + (f.count || 1), 0);
  const referenceFeatures = {};
  if (spec?.gearParams?.teeth || spec?.resolvedValuesMm?.teeth) {
    referenceFeatures.tooth_count = spec?.gearParams?.teeth || spec?.resolvedValuesMm?.teeth;
  }
  if (totalHoles > 0) {
    referenceFeatures.holes = totalHoles;
  }

  const baseEval = await evaluateAndRefineGeneration({
    analysis,
    reference: { ...reference, ...referenceDimensions },
    referenceGeometryPath,
    referenceDimensions: Object.keys(referenceDimensions).length > 0 ? referenceDimensions : null,
    referenceFeatures: Object.keys(referenceFeatures).length > 0 ? referenceFeatures : null,
  });

  const reconstructedDims = extractReconstructedDimensions(baseEval.analysis, baseEval.validation);
  const tolEval = evaluateToleranceCompliance(spec, reconstructedDims);

  let mvEval = { available: false, multiViewConsistencyPct: null, status: "N/A — Insufficient view regions" };
  try {
    mvEval = await validateDrawingMultiview(baseEval.analysis, spec?.preprocessedViews || []);
  } catch (err) {
    mvEval = { available: false, multiViewConsistencyPct: null, status: `N/A — ${err.message}` };
  }

  const detConf = classification?.confidence != null ? round(classification.confidence * 100, 2) : null;
  const ocrConf = spec?.coverage?.ocrExtractionConfidence != null
    ? round(spec.coverage.ocrExtractionConfidence * 100, 2)
    : null;
  const interpConf = ocrConf !== null
    ? round(0.6 * ocrConf + 0.4 * (spec?.coverage?.explicitCoveragePct ?? 0), 2)
    : null;

  const drawingMetrics = {
    inputType: "ENGINEERING_DRAWING",
    drawingDetectionConfidencePct: detConf,
    drawingInterpretationConfidencePct: interpConf,
    ocrExtractionConfidencePct: ocrConf,
    explicitDimensionCoveragePct: spec?.coverage?.explicitCoveragePct ?? 0,
    derivedDimensionCoveragePct: spec?.coverage?.derivedCoveragePct ?? 0,
    toleranceCompliance: tolEval,
    multiViewValidation: mvEval,
    conflictsDetected: (spec?.conflicts || []).length,
    unresolvedCount: (spec?.unresolvedSpecifications || []).length,
    viewsDetected: (spec?.views || []).map((v) => v.viewType),
  };

  return {
    ...baseEval,
    drawingMetrics,
  };
}
