import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { getDb } from "./src/db.js";
import {
  attemptGeometricRefinement,
  evaluateDimensionalAccuracy,
  evaluateFeatureAccuracy,
  evaluateAndRefineGeneration,
  runGeometryValidator,
} from "./src/generation-metrics.js";
import { formatGenerationReport } from "./src/generation-report.js";
import {
  createGenerationId,
  recordGeneration,
  getGeneration,
  listGenerations,
} from "./src/generation-history-service.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(__dirname, "..");

test("dimensional accuracy returns N/A when reference dimensions are absent", () => {
  const res = evaluateDimensionalAccuracy({ outerDiameter: 36, thickness: 12 }, null);
  assert.equal(res.available, false);
  assert.equal(res.dimensionalAccuracyPct, null);
  assert.match(res.status, /N\/A/);
});

test("dimensional accuracy computes exact percentage error, MAE, RMSE, MAPE, and zero-guard", () => {
  const res = evaluateDimensionalAccuracy(
    { outerDiameter: 40, innerDiameter: 10, thickness: 12 },
    { outerDiameter: 36, innerDiameter: 10, thickness: 12, zeroTest: 0 }
  );
  assert.equal(res.available, true);
  // outerDiameter error = 4/36 = 11.11%, others = 0% => MAPE = 3.70% => Acc = 96.30%
  assert.ok(Math.abs(res.mapePct - 3.70) < 0.05);
  assert.ok(Math.abs(res.dimensionalAccuracyPct - 96.30) < 0.05);
  assert.ok(Math.abs(res.maeMm - 1.333) < 0.01);
});

test("feature accuracy computes Precision, Recall, F1 and returns N/A when unvalidated", () => {
  const unval = evaluateFeatureAccuracy({ teeth: 16, dimensions: { innerDiameter: 10 } }, null);
  assert.equal(unval.available, false);
  assert.equal(unval.featureAccuracyPct, null);
  assert.ok(unval.detectedCount >= 2);

  const val = evaluateFeatureAccuracy(
    {
      teeth: 16,
      dimensions: { innerDiameter: 10 },
      features: ["16 teeth", "keyway"],
      geometryRecipe: { style: "gear", gear: { teeth: 16, boreRadius: 5, keyway: { width: 3, height: 1.5 } } },
    },
    { tooth_count: 16, holes: 1, keyway: true }
  );
  assert.equal(val.available, true);
  assert.equal(val.precisionPct, 100);
  assert.equal(val.recallPct, 100);
  assert.equal(val.f1Pct, 100);
  assert.equal(val.featureAccuracyPct, 100);
});

test("iterative refinement repairs inverted bore and missing gear boreRadius/faceWidth", () => {
  const broken = {
    componentType: "spur gear",
    gearType: "spur",
    teeth: 16,
    dimensions: { outerDiameter: 36, innerDiameter: 40, thickness: 0 },
    geometryRecipe: {
      style: "gear",
      gear: { gearType: "spur", teeth: 16, outerDiameter: 36, faceWidth: 0, boreRadius: 0 },
    },
  };
  const { refined, analysis, changes } = attemptGeometricRefinement(broken, { brep_valid: false });
  assert.equal(refined, true);
  assert.ok(changes.length >= 2);
  assert.ok(analysis.dimensions.innerDiameter < analysis.dimensions.outerDiameter);
  assert.ok(analysis.geometryRecipe.gear.boreRadius > 0);
  assert.ok(analysis.geometryRecipe.gear.faceWidth > 0);
});

test("real B-Rep validator verifies identical reference geometry and returns null metrics without reference", async () => {
  const spurAnalysis = {
    componentType: "spur gear",
    gearType: "spur",
    teeth: 16,
    module: 2.0,
    dimensions: { outerDiameter: 36, innerDiameter: 10, thickness: 12 },
    geometryRecipe: {
      style: "gear",
      gear: { gearType: "spur", teeth: 16, module: 2.0, outerDiameter: 36, faceWidth: 12, boreRadius: 5 },
    },
  };

  const noRef = await runGeometryValidator({ analysis: spurAnalysis });
  assert.equal(noRef.ok, true);
  assert.equal(noRef.brep_valid, true);
  assert.equal(noRef.watertight, true);
  assert.equal(noRef.reference_available, false);
  assert.equal(noRef.chamfer_mean_mm, undefined);

  const gtStep = path.join(ROOT_DIR, "benchmarks", "ground_truth", "spur_gear_01", "spur_gear_01.step");
  const withRef = await evaluateAndRefineGeneration({
    analysis: spurAnalysis,
    reference: { outerDiameter: 36 },
    referenceGeometryPath: gtStep,
    referenceDimensions: { outer_diameter: 36, bore: 10, face_width: 12 },
    referenceFeatures: { tooth_count: 16, holes: 1 },
  });

  assert.equal(withRef.reconstructionStatus, "SUCCESS");
  assert.equal(withRef.validation.brep_valid, true);
  assert.ok(withRef.metrics.dimensionalAccuracyPct >= 95);
  assert.ok(withRef.metrics.geometricReconstructionAccuracyPct > 50);
  assert.ok(withRef.metrics.surfaceReconstructionAccuracyPct > 50);
  assert.ok(withRef.metrics.overallReconstructionScorePct > 50);
  assert.ok(withRef.metrics.overallContributingMetrics.length >= 4);
});

test("evaluateAndRefineGeneration returns N/A overall score when no reference data exists", async () => {
  const flangeAnalysis = {
    componentType: "flange",
    dimensions: { outerDiameter: 90, innerDiameter: 30, thickness: 12, height: 22 },
    geometryRecipe: {
      style: "flange",
      flange: { outerDiameter: 90, innerDiameter: 30, thickness: 12, boltCount: 4, boltCircleDiameter: 65, boltHoleDiameter: 10 },
    },
  };

  const res = await evaluateAndRefineGeneration({ analysis: flangeAnalysis, reference: {} });
  assert.ok(res.metrics.dimensionalAccuracyPct > 0 && res.metrics.dimensionalAccuracyPct <= 100);
  assert.ok(res.metrics.geometricReconstructionAccuracyPct > 0 && res.metrics.geometricReconstructionAccuracyPct <= 100);
  assert.ok(res.metrics.featureAccuracyPct > 0 && res.metrics.featureAccuracyPct <= 100);
  assert.ok(res.metrics.surfaceReconstructionAccuracyPct > 0 && res.metrics.surfaceReconstructionAccuracyPct <= 100);
  assert.ok(res.metrics.overallReconstructionScorePct > 0 && res.metrics.overallReconstructionScorePct <= 100);
  assert.equal(res.metrics.metricBasis.dimensional, "ESTIMATED");
  assert.equal(res.metrics.metricBasis.geometric, "ESTIMATED");
  assert.equal(res.metrics.metricBasis.overall, "ESTIMATED");
  assert.equal(res.dataReliability.referenceGeometry, "Unavailable");
  assert.equal(res.dataReliability.imageScale, "Estimated");

  // When dimensions are completely absent/null without calibration, imageScale must be Unknown
  // and estimated score is penalized compared to a dimensioned part
  const noDimRes = await evaluateAndRefineGeneration({
    analysis: { componentType: "unknown", dimensions: {} },
    reference: {},
  });
  assert.equal(noDimRes.dataReliability.imageScale, "Unknown");
  assert.ok(noDimRes.metrics.overallReconstructionScorePct > 0);
  assert.ok(noDimRes.metrics.overallReconstructionScorePct < res.metrics.overallReconstructionScorePct);

  const report = formatGenerationReport({
    generationId: "gen_test_001",
    timestamp: "2026-12-05T00:00:00.000Z",
    inputImages: ["flange.png"],
    generationType: "generate",
    ...res,
  });
  assert.match(report, /REFORGE AI — GENERATION REPORT/);
  assert.match(report, /\(Estimated\)/);
  assert.match(report, /Generation ID: gen_test_001/);
});

test("generation_history persists distinct immutable records across Generate and Regenerate", () => {
  const db = getDb(":memory:");
  const id1 = createGenerationId();
  const id2 = createGenerationId();
  assert.notEqual(id1, id2);

  recordGeneration(db, {
    generationId: id1,
    workbenchId: "wb-1",
    generationType: "generate",
    inputImages: ["gear_top.png"],
    metrics: { dimensionalAccuracyPct: 82.5 },
    status: "SUCCESS",
    createdAt: 1000,
  });

  recordGeneration(db, {
    generationId: id2,
    workbenchId: "wb-1",
    generationType: "regenerate",
    inputImages: ["gear_top.png", "gear_side.png"],
    metrics: { dimensionalAccuracyPct: 91.2 },
    status: "SUCCESS",
    createdAt: 2000,
  });

  const g1 = getGeneration(db, id1);
  const g2 = getGeneration(db, id2);
  assert.equal(g1.metrics.dimensionalAccuracyPct, 82.5);
  assert.equal(g2.metrics.dimensionalAccuracyPct, 91.2);
  assert.equal(g1.generationType, "generate");
  assert.equal(g2.generationType, "regenerate");

  const list = listGenerations(db, { workbenchId: "wb-1" });
  assert.equal(list.length, 2);
  assert.equal(list[0].generationId, id2);
  assert.equal(list[1].generationId, id1);
  db.close();
});

test("multi-feature flange evaluation computes feature precision/recall/F1 and failed reconstruction reports cleanly", async () => {
  const flangeAnalysis = {
    componentType: "flange",
    dimensions: { outerDiameter: 100, innerDiameter: 40, thickness: 15 },
    geometryRecipe: {
      style: "flange",
      flange: { outerDiameter: 100, innerDiameter: 40, thickness: 15, boltCount: 6, boltCircleDiameter: 75, boltHoleDiameter: 10 },
    },
  };
  const featEval = evaluateFeatureAccuracy(flangeAnalysis, { holes: 7 });
  assert.equal(featEval.available, true);
  assert.ok(featEval.precisionPct > 50 && featEval.precisionPct <= 100);
  assert.ok(featEval.recallPct > 50 && featEval.recallPct <= 100);
  assert.ok(featEval.f1Pct > 50 && featEval.f1Pct <= 100);
  assert.equal(featEval.featureAccuracyPct > 0 && featEval.featureAccuracyPct <= 100, true);

  // Failed reconstruction (null/unbuildable analysis) must report FAILED and never invent scores
  const failedRes = await evaluateAndRefineGeneration({
    analysis: null,
    reference: {},
  });
  assert.equal(failedRes.reconstructionStatus, "FAILED");
  assert.equal(failedRes.metrics.overallReconstructionScorePct, null);
  assert.ok(failedRes.detectedIssues.length >= 1);

  const failedReport = formatGenerationReport({
    generationId: "gen_fail_001",
    timestamp: "2026-12-05T00:00:00.000Z",
    inputImages: ["corrupt.png"],
    generationType: "generate",
    ...failedRes,
  });
  assert.match(failedReport, /Status: FAILED/);
  assert.match(failedReport, /N\/A — Insufficient validation data/);
});
