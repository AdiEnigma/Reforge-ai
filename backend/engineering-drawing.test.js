import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

import { classifyInputImages, preprocessDrawingImages, validateDrawingMultiview } from "./src/drawing-adapter.js";
import { buildEngineeringSpecification, buildCadAnalysisFromSpec, toMillimeters } from "./src/drawing-spec-builder.js";
import { evaluateDrawingGeneration, evaluateToleranceCompliance } from "./src/drawing-metrics.js";
import { formatGenerationReport } from "./src/generation-report.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT_DIR = path.resolve(__dirname, "..");

function resolveVenvPython() {
  const winVenv = path.join(ROOT_DIR, ".venv", "Scripts", "python.exe");
  if (fs.existsSync(winVenv)) return winVenv;
  return "python";
}

function makeTestDrawingPng({ skewDeg = 0, width = 1000, height = 750, noisy = false } = {}) {
  const py = resolveVenvPython();
  const script = `
import base64, cv2, numpy as np
w, h = ${width}, ${height}
img = np.full((h, w, 3), 255, np.uint8)
cv2.rectangle(img, (20, 20), (w - 20, h - 20), (0, 0, 0), 2)
cv2.rectangle(img, (int(w * 0.6), int(h * 0.74)), (w - 20, h - 20), (0, 0, 0), 2)
cv2.line(img, (int(w * 0.6), int(h * 0.84)), (w - 20, int(h * 0.84)), (0, 0, 0), 1)
cv2.line(img, (int(w * 0.78), int(h * 0.74)), (int(w * 0.78), h - 20), (0, 0, 0), 1)
cv2.rectangle(img, (int(w * 0.1), int(h * 0.15)), (int(w * 0.42), int(h * 0.42)), (0, 0, 0), 2)
cv2.circle(img, (int(w * 0.26), int(h * 0.285)), max(12, int(w * 0.04)), (0, 0, 0), 2)
cv2.rectangle(img, (int(w * 0.1), int(h * 0.52)), (int(w * 0.42), int(h * 0.68)), (0, 0, 0), 2)
for i in range(15):
    x = int(w * 0.11) + i * max(6, int(w * 0.02))
    cv2.line(img, (x, int(h * 0.52)), (x + 18, int(h * 0.68)), (0, 0, 0), 1)
cv2.putText(img, "120.0 +/- 0.2", (int(w * 0.18), int(h * 0.11)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)
if ${skewDeg} != 0:
    M = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), ${skewDeg}, 1.0)
    img = cv2.warpAffine(img, M, (w, h), borderValue=(255, 255, 255))
if ${noisy ? "True" : "False"}:
    rng = np.random.default_rng(7)
    noise = rng.integers(-18, 19, size=img.shape, dtype=np.int16)
    img = np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)
ok, buf = cv2.imencode(".png", img)
print(base64.b64encode(buf.tobytes()).decode("ascii"))
`;
  const out = spawnSync(py, ["-c", script], { encoding: "utf8" });
  if (out.status !== 0) throw new Error(out.stderr || "Failed to generate test drawing PNG");
  return out.stdout.trim();
}

test("16 & 17. Classification distinguishes ENGINEERING_DRAWING, OBJECT_IMAGE, and UNSUPPORTED", async () => {
  const drawingB64 = makeTestDrawingPng();
  const gearPhotoB64 = fs.readFileSync(path.join(ROOT_DIR, "benchmarks", "rendered_images", "spur_gear_01", "top.png")).toString("base64");
  const tinyB64 = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAoAAAAKCAYAAACNMs+9AAAAFUlEQVR42mNk+M9Qz0AEYBxVSF+FAP5FDvcfRYWgAAAAAElFTkSuQmCC", "base64").toString("base64");

  const clsDrawing = await classifyInputImages([{ data: drawingB64, mimeType: "image/png" }]);
  assert.equal(clsDrawing.classification, "ENGINEERING_DRAWING");
  assert.ok(clsDrawing.confidence >= 0.75);

  const clsObject = await classifyInputImages([{ data: gearPhotoB64, mimeType: "image/png" }]);
  assert.equal(clsObject.classification, "OBJECT_IMAGE");

  const clsTiny = await classifyInputImages([{ data: tinyB64, mimeType: "image/png" }]);
  assert.equal(clsTiny.classification, "UNSUPPORTED");
});

test("10 & 11. Preprocessing upscales low-res noisy drawings and corrects skew", async () => {
  const skewedLowResB64 = makeTestDrawingPng({ skewDeg: 4.5, width: 520, height: 390, noisy: true });
  const pre = await preprocessDrawingImages([{ data: skewedLowResB64, mimeType: "image/png" }]);
  assert.equal(pre.length, 1);
  assert.equal(pre[0].ok, true);
  assert.equal(pre[0].upscaled, true);
  assert.ok(pre[0].processedResolution[0] > 520);
  assert.equal(pre[0].orientationCorrected, true);
  assert.ok(Math.abs(pre[0].skewAngleDeg) > 1.0);
  assert.ok(pre[0].enhancedImageBase64.length > 100);
});

test("12, 13 & 14. Unit normalization, conflict precedence, incomplete specs, and user overrides", () => {
  assert.equal(toMillimeters(2.0, "in"), 50.8);
  assert.equal(toMillimeters(12.5, "cm"), 125);

  const spec = buildEngineeringSpecification({
    componentType: "stepped bracket",
    units: "in",
    views: [
      { id: "v1", viewType: "section", confidence: 0.94, hasHatching: true },
      { id: "v2", viewType: "isometric", confidence: 0.80 },
    ],
    extractedDimensions: [
      { name: "length", rawText: "4.00 in", value: 4.0, unit: "in", sourceView: "section", evidenceStatus: "EXPLICIT", confidence: 0.96 },
      { name: "length", rawText: "3.80 in", value: 3.8, unit: "in", sourceView: "isometric", evidenceStatus: "INFERRED", confidence: 0.70 },
      { name: "width", rawText: "2.00 in", value: 2.0, unit: "in", sourceView: "top", evidenceStatus: "EXPLICIT", confidence: 0.92 },
      { name: "thickness", rawText: "?", value: null, unit: "in", sourceView: "front", evidenceStatus: "EXPLICIT", confidence: 0.2 },
    ],
    unresolvedSpecifications: ["Plate thickness not dimensioned"],
  });

  // Explicit + Section wins over Inferred + Isometric conflict
  assert.equal(spec.resolvedValuesMm.length, 101.6);
  assert.equal(spec.conflicts.length, 1);
  assert.equal(spec.conflicts[0].chosenSource, "section");
  // Missing value is downgraded to UNKNOWN, never kept as EXPLICIT
  const thkSpec = spec.specifications.find((s) => s.name === "thickness");
  assert.equal(thkSpec.evidenceStatus, "UNKNOWN");

  // User override preserves original extracted value
  const edited = buildEngineeringSpecification(
    {
      componentType: "plate",
      units: "mm",
      extractedDimensions: [{ name: "length", rawText: "100 mm", value: 100, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" }],
    },
    [],
    { length: 105 }
  );
  assert.equal(edited.resolvedValuesMm.length, 105);
  assert.equal(edited.specifications[0].originalValue, 100);
  assert.equal(edited.specifications[0].userCorrectedValueMm, 105);
  assert.equal(edited.specifications[0].isUserCorrected, true);
});

test("1 & 4 & 15. Rectangular plate with holes builds valid B-Rep solid and checks tolerances", async () => {
  const spec = buildEngineeringSpecification({
    componentType: "mounting plate",
    drawingType: "orthographic_multi_view",
    units: "mm",
    views: [
      { id: "v_front", viewType: "front", confidence: 0.95 },
      { id: "v_top", viewType: "top", confidence: 0.95 },
    ],
    extractedDimensions: [
      { name: "length", rawText: "120 +/- 0.5", value: 120, unit: "mm", tolerance: { plus: 0.5, minus: 0.5, text: "±0.5" }, sourceView: "front", evidenceStatus: "EXPLICIT", confidence: 0.96 },
      { name: "width", rawText: "80 +/- 0.5", value: 80, unit: "mm", tolerance: { plus: 0.5, minus: 0.5, text: "±0.5" }, sourceView: "top", evidenceStatus: "EXPLICIT", confidence: 0.95 },
      { name: "thickness", rawText: "15 +/- 0.2", value: 15, unit: "mm", tolerance: { plus: 0.2, minus: 0.2, text: "±0.2" }, sourceView: "front", evidenceStatus: "EXPLICIT", confidence: 0.94 },
    ],
    features: [
      { type: "mounting_hole", count: 4, diameter: 10, unit: "mm", sourceView: "top", evidenceStatus: "EXPLICIT", confidence: 0.92 },
    ],
    gdAndT: [{ symbol: "flatness", value: "0.05", datum: "A", featureRef: "top_face" }],
  });

  const analysis = buildCadAnalysisFromSpec(spec);
  assert.equal(analysis.geometryRecipe.style, "extruded");
  assert.equal(analysis.geometryRecipe.holes.length, 4);

  const evalRes = await evaluateDrawingGeneration({
    analysis,
    spec,
    classification: { classification: "ENGINEERING_DRAWING", confidence: 0.96 },
  });

  assert.equal(evalRes.reconstructionStatus, "SUCCESS");
  assert.equal(evalRes.validation.brep_valid, true);
  assert.equal(evalRes.validation.watertight, true);
  assert.ok(evalRes.metrics.dimensionalAccuracyPct >= 99);
  assert.equal(evalRes.drawingMetrics.toleranceCompliance.available, true);
  assert.equal(evalRes.drawingMetrics.toleranceCompliance.toleranceCompliancePct, 100);

  const report = formatGenerationReport({
    generationId: "gen_drawing_plate",
    timestamp: "2026-12-05T02:50:00.000Z",
    inputImages: ["mounting_plate_dwg.png"],
    generationType: "generate",
    ...evalRes,
  });
  assert.match(report, /ENGINEERING DRAWING VALIDATION/);
  assert.match(report, /Tolerance Compliance:\s+100\.00%/);
});

test("2, 3, 5, 6, 7 & 8. Stepped shaft, flange, bearing, and gear drawings build valid B-Rep CAD + multi-view check", async () => {
  // 2. Stepped shaft
  const shaftSpec = buildEngineeringSpecification({
    componentType: "stepped shaft",
    units: "mm",
    views: [{ id: "v1", viewType: "section", confidence: 0.95, hasHatching: true }],
    extractedDimensions: [
      { name: "innerDiameter", rawText: "Ø10", value: 10, unit: "mm", sourceView: "section", evidenceStatus: "EXPLICIT" },
    ],
    axialSteps: [
      { diameter: 25, length: 30, unit: "mm", hasKeyway: true },
      { diameter: 40, length: 45, unit: "mm", hasGroove: true },
      { diameter: 20, length: 25, unit: "mm" },
    ],
  });
  const shaftAnalysis = buildCadAnalysisFromSpec(shaftSpec);
  assert.equal(shaftAnalysis.geometryRecipe.style, "axial_segments");
  assert.equal(shaftSpec.resolvedValuesMm.length, 100);
  const mvShaft = await validateDrawingMultiview(shaftAnalysis, [
    { id: "view_1", aspectRatio: 2.5, isTitleBlockCandidate: false },
  ]);
  assert.equal(mvShaft.available, true);
  assert.ok(mvShaft.multiViewConsistencyPct >= 95);

  // 3. Flange with bolt pattern
  const flangeSpec = buildEngineeringSpecification({
    componentType: "flange",
    units: "mm",
    extractedDimensions: [
      { name: "outerDiameter", rawText: "Ø110", value: 110, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
      { name: "innerDiameter", rawText: "Ø40", value: 40, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
      { name: "thickness", rawText: "16", value: 16, unit: "mm", sourceView: "side", evidenceStatus: "EXPLICIT" },
      { name: "boltCircleDiameter", rawText: "PCD 80", value: 80, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
    ],
    features: [{ type: "bolt_holes", count: 6, diameter: 10, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" }],
  });
  const flangeEval = await evaluateDrawingGeneration({ analysis: buildCadAnalysisFromSpec(flangeSpec), spec: flangeSpec });
  assert.equal(flangeEval.validation.brep_valid, true);
  assert.ok(flangeEval.metrics.dimensionalAccuracyPct >= 99);

  // 5. Bearing
  const bearingSpec = buildEngineeringSpecification({
    componentType: "ball bearing",
    units: "mm",
    extractedDimensions: [
      { name: "outerDiameter", rawText: "Ø62", value: 62, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
      { name: "innerDiameter", rawText: "Ø30", value: 30, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
      { name: "thickness", rawText: "16", value: 16, unit: "mm", sourceView: "section", evidenceStatus: "EXPLICIT" },
    ],
    features: [{ type: "rolling_balls", count: 8, sourceView: "front", evidenceStatus: "EXPLICIT" }],
  });
  const bearingEval = await evaluateDrawingGeneration({ analysis: buildCadAnalysisFromSpec(bearingSpec), spec: bearingSpec });
  assert.equal(bearingEval.validation.brep_valid, true);

  // 6. Gear with derived pitchDiameter & outerDiameter from module + teeth
  const gearSpec = buildEngineeringSpecification({
    componentType: "spur gear",
    units: "mm",
    extractedDimensions: [
      { name: "teeth", rawText: "16T", value: 16, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
      { name: "module", rawText: "m=2.0", value: 2.0, unit: "mm", sourceView: "title_block", evidenceStatus: "EXPLICIT" },
      { name: "innerDiameter", rawText: "Ø10 H7", value: 10, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
      { name: "thickness", rawText: "12", value: 12, unit: "mm", sourceView: "section", evidenceStatus: "EXPLICIT" },
    ],
    gearParams: { teeth: 16, module: 2.0, pressureAngle: 20 },
  });
  assert.equal(gearSpec.resolvedValuesMm.pitchDiameter, 32);
  assert.equal(gearSpec.resolvedValuesMm.outerDiameter, 36);
  const gearEval = await evaluateDrawingGeneration({
    analysis: buildCadAnalysisFromSpec(gearSpec),
    spec: gearSpec,
    referenceGeometryPath: path.join(ROOT_DIR, "benchmarks", "ground_truth", "spur_gear_01", "spur_gear_01.step"),
  });
  assert.equal(gearEval.validation.brep_valid, true);
  assert.equal(gearEval.validation.watertight, true);
  assert.ok(gearEval.metrics.dimensionalAccuracyPct >= 95);
  assert.ok(gearEval.metrics.geometricReconstructionAccuracyPct > 50);

  // 7. Multi-stepped helical driving gear shaft (like Gear 3): must preserve ALL stepped levels + toothed center stage
  const drivingGearSpec = buildEngineeringSpecification({
    componentType: "helical driving gear shaft",
    units: "mm",
    extractedDimensions: [
      { name: "innerDiameter", rawText: "Ø22", value: 22, unit: "mm", sourceView: "section", evidenceStatus: "EXPLICIT" },
      { name: "teeth", rawText: "24T", value: 24, unit: "mm", sourceView: "front", evidenceStatus: "EXPLICIT" },
      { name: "module", rawText: "m=2.0", value: 2.0, unit: "mm", sourceView: "title_block", evidenceStatus: "EXPLICIT" },
    ],
    gearParams: { teeth: 24, module: 2.0, helixAngle: 15, pressureAngle: 20 },
    axialSteps: [
      { diameter: 32, length: 12, unit: "mm" },
      { diameter: 42, length: 10, unit: "mm" },
      { diameter: 52, length: 40, unit: "mm", hasGearTeeth: true, teeth: 24, module: 2.0, helixAngle: 15 },
      { diameter: 42, length: 10, unit: "mm" },
      { diameter: 32, length: 14, unit: "mm" },
    ],
  });
  const drivingAnalysis = buildCadAnalysisFromSpec(drivingGearSpec);
  assert.equal(drivingAnalysis.geometryRecipe.style, "axial_segments");
  assert.equal(drivingAnalysis.geometryRecipe.axialSegments.length, 5);
  assert.equal(drivingAnalysis.geometryRecipe.axialSegments[0].radius, 16);
  assert.equal(drivingAnalysis.geometryRecipe.axialSegments[2].radius, 26);
  assert.equal(drivingAnalysis.geometryRecipe.axialSegments[2].teeth, 24);
  assert.equal(drivingAnalysis.geometryRecipe.axialSegments[2].featureType, "helical_gear_teeth");
  assert.equal(drivingAnalysis.geometryRecipe.axialSegments[4].radius, 16);
  assert.equal(drivingAnalysis.geometryRecipe.axialSegments[2].innerRadius, 11);
  const drivingEval = await evaluateDrawingGeneration({ analysis: drivingAnalysis, spec: drivingGearSpec });
  assert.equal(drivingEval.validation.brep_valid, true);
  assert.equal(drivingEval.validation.watertight, true);
});
