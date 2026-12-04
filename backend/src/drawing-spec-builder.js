/**
 * drawing-spec-builder.js
 * Builds a structured, machine-readable Engineering Specification from
 * extracted drawing annotations + OpenCV preprocessing evidence, resolves
 * unit conversions and conflicts, maintains EXPLICIT/DERIVED/INFERRED/UNKNOWN
 * provenance, and compiles the specification into an editable parametric CAD
 * analysis + geometryRecipe.
 */

const UNIT_TO_MM = {
  mm: 1.0,
  millimeter: 1.0,
  millimeters: 1.0,
  cm: 10.0,
  centimeter: 10.0,
  centimeters: 10.0,
  m: 1000.0,
  meter: 1000.0,
  meters: 1000.0,
  in: 25.4,
  inch: 25.4,
  inches: 25.4,
  '"': 25.4,
};

const VIEW_PRECEDENCE = {
  section: 5,
  front: 4,
  top: 4,
  side: 4,
  right: 4,
  left: 4,
  orthographic: 4,
  detail: 3,
  auxiliary: 2,
  isometric: 1,
  unknown: 0,
};

const VALID_EVIDENCE_STATUS = new Set(["EXPLICIT", "DERIVED", "INFERRED", "UNKNOWN"]);

function num(v) {
  if (v === null || v === undefined || v === "" || typeof v === "boolean") return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

function pos(v) {
  const n = num(v);
  return n !== null && n > 0 ? n : null;
}

function round(v, d = 3) {
  if (!Number.isFinite(v)) return null;
  const f = 10 ** d;
  return Math.round(v * f) / f;
}

export function normalizeUnit(rawUnit, defaultUnit = "mm") {
  const u = String(rawUnit || defaultUnit || "mm").trim().toLowerCase();
  if (u === "deg" || u === "degree" || u === "degrees" || u === "°") return "deg";
  if (UNIT_TO_MM[u]) return u;
  return "mm";
}

export function toMillimeters(value, unit = "mm", defaultUnit = "mm") {
  const n = num(value);
  if (n === null) return null;
  const u = normalizeUnit(unit, defaultUnit);
  if (u === "deg") return n;
  return round(n * (UNIT_TO_MM[u] || 1.0), 4);
}

function viewRank(viewName) {
  const v = String(viewName || "unknown").toLowerCase();
  for (const [k, rank] of Object.entries(VIEW_PRECEDENCE)) {
    if (v.includes(k)) return rank;
  }
  return 0;
}

function canonicalDimKey(rawName) {
  const k = String(rawName || "").toLowerCase().replace(/[^a-z0-9]/g, "");
  if (["outerdiameter", "od", "majordiameter", "diameter"].includes(k)) return "outerDiameter";
  if (["innerdiameter", "id", "bore", "borediameter", "centralbore", "mindiameter"].includes(k)) return "innerDiameter";
  if (["length", "totallength", "overalllength", "l"].includes(k)) return "length";
  if (["width", "overallwidth", "w"].includes(k)) return "width";
  if (["height", "overallheight", "h"].includes(k)) return "height";
  if (["thickness", "t", "facewidth", "platethickness", "flangethickness"].includes(k)) return "thickness";
  if (["pitchdiameter", "pcd", "pitchcirclediameter", "boltcirclediameter", "bcd"].includes(k)) return "pitchOrBoltCircleDiameter";
  if (["holediameter", "boltholediameter"].includes(k)) return "holeDiameter";
  if (["teeth", "toothcount", "z"].includes(k)) return "teeth";
  if (["module", "m"].includes(k)) return "module";
  if (["pressureangle"].includes(k)) return "pressureAngle";
  if (["chamfer"].includes(k)) return "chamfer";
  if (["fillet", "radius", "cornerradius"].includes(k)) return "fillet";
  return rawName || "dimension";
}

/**
 * Normalizes raw Gemini drawing extraction + OpenCV preprocessing into a
 * structured Engineering Specification with explicit/derived/inferred provenance,
 * conflict resolution, and constraint graph.
 */
export function buildEngineeringSpecification(rawExtraction, preprocessedList = [], userOverrides = null) {
  const raw = rawExtraction && typeof rawExtraction === "object" ? rawExtraction : {};
  const defaultUnit = normalizeUnit(raw.units || "mm", "mm");

  const views = Array.isArray(raw.views)
    ? raw.views.map((v, idx) => ({
        id: v.id || `view_${idx + 1}`,
        viewType: String(v.viewType || "orthographic").toLowerCase(),
        confidence: num(v.confidence) ?? 0.75,
        bboxNorm: Array.isArray(v.bboxNorm) ? v.bboxNorm : null,
        hasHatching: Boolean(v.hasHatching),
        hasHiddenLines: Boolean(v.hasHiddenLines),
        hasCenterlines: Boolean(v.hasCenterlines),
      }))
    : [];

  // Normalize extracted dimensions and detect conflicts across views
  const rawSpecs = Array.isArray(raw.extractedDimensions) ? raw.extractedDimensions : [];
  const specifications = [];
  const byCanonical = new Map();
  const conflicts = [];

  for (let i = 0; i < rawSpecs.length; i += 1) {
    const item = rawSpecs[i];
    if (!item || typeof item !== "object") continue;
    const key = canonicalDimKey(item.name);
    const origUnit = normalizeUnit(item.unit || defaultUnit, defaultUnit);
    const origVal = num(item.value);
    const valueMm = key === "teeth" ? origVal : toMillimeters(origVal, origUnit, defaultUnit);

    let evidenceStatus = String(item.evidenceStatus || "INFERRED").toUpperCase();
    if (!VALID_EVIDENCE_STATUS.has(evidenceStatus)) evidenceStatus = "INFERRED";
    // Never allow missing value to stay EXPLICIT
    if (valueMm === null) evidenceStatus = "UNKNOWN";

    const tolPlus = item.tolerance?.plus != null ? toMillimeters(item.tolerance.plus, origUnit, defaultUnit) : null;
    const tolMinus = item.tolerance?.minus != null ? toMillimeters(item.tolerance.minus, origUnit, defaultUnit) : null;

    const specEntry = {
      id: item.id || `spec_${i + 1}`,
      name: item.name || key,
      canonicalKey: key,
      rawText: item.rawText ? String(item.rawText) : (origVal !== null ? `${origVal} ${origUnit}` : ""),
      originalValue: origVal,
      originalUnit: origUnit,
      valueMm,
      tolerance: {
        plusMm: tolPlus,
        minusMm: tolMinus,
        text: item.tolerance?.text ? String(item.tolerance.text) : null,
      },
      sourceView: String(item.sourceView || "orthographic").toLowerCase(),
      bboxNorm: Array.isArray(item.bboxNorm) ? item.bboxNorm : null,
      confidence: Math.max(0, Math.min(1, num(item.confidence) ?? (evidenceStatus === "EXPLICIT" ? 0.9 : 0.65))),
      evidenceStatus,
      isUserCorrected: false,
      userCorrectedValueMm: null,
    };

    specifications.push(specEntry);

    if (valueMm !== null) {
      const existing = byCanonical.get(key);
      if (!existing) {
        byCanonical.set(key, specEntry);
      } else {
        const diff = Math.abs(existing.valueMm - valueMm);
        const tol = Math.max(0.05, 0.01 * Math.max(Math.abs(existing.valueMm), Math.abs(valueMm)));
        if (diff > tol) {
          // Apply documented precedence: EXPLICIT > DERIVED > INFERRED, then view precedence, then confidence
          const scoreEntry = (e) =>
            (e.evidenceStatus === "EXPLICIT" ? 100 : e.evidenceStatus === "DERIVED" ? 50 : 10) +
            viewRank(e.sourceView) * 5 +
            e.confidence;
          const winner = scoreEntry(specEntry) > scoreEntry(existing) ? specEntry : existing;
          const loser = winner === specEntry ? existing : specEntry;
          conflicts.push({
            canonicalKey: key,
            valuesMm: [existing.valueMm, valueMm],
            sources: [existing.sourceView, specEntry.sourceView],
            chosenValueMm: winner.valueMm,
            chosenSource: winner.sourceView,
            resolutionRule: "Precedence: EXPLICIT > DERIVED > INFERRED; Section/Orthographic > Detail > Isometric",
            rejectedValueMm: loser.valueMm,
          });
          byCanonical.set(key, winner);
        }
      }
    }
  }

  // Apply user overrides cleanly while keeping original extracted value intact
  if (userOverrides && typeof userOverrides === "object") {
    for (const [k, v] of Object.entries(userOverrides)) {
      const overrideVal = num(v);
      if (overrideVal === null) continue;
      const cKey = canonicalDimKey(k);
      const existing = byCanonical.get(cKey);
      if (existing) {
        existing.userCorrectedValueMm = overrideVal;
        existing.valueMm = overrideVal;
        existing.isUserCorrected = true;
        existing.evidenceStatus = "EXPLICIT";
        existing.confidence = 1.0;
      } else {
        const added = {
          id: `user_${cKey}`,
          name: k,
          canonicalKey: cKey,
          rawText: `${overrideVal} mm (user corrected)`,
          originalValue: null,
          originalUnit: "mm",
          valueMm: overrideVal,
          tolerance: { plusMm: null, minusMm: null, text: null },
          sourceView: "user_override",
          bboxNorm: null,
          confidence: 1.0,
          evidenceStatus: "EXPLICIT",
          isUserCorrected: true,
          userCorrectedValueMm: overrideVal,
        };
        specifications.push(added);
        byCanonical.set(cKey, added);
      }
    }
  }

  const getVal = (cKey) => byCanonical.get(cKey)?.valueMm ?? null;
  const setDerived = (cKey, name, valMm, deps) => {
    if (valMm === null || byCanonical.has(cKey)) return;
    const entry = {
      id: `derived_${cKey}`,
      name,
      canonicalKey: cKey,
      rawText: `${round(valMm, 3)} mm (derived from ${deps.join(" + ")})`,
      originalValue: round(valMm, 3),
      originalUnit: "mm",
      valueMm: round(valMm, 3),
      tolerance: { plusMm: null, minusMm: null, text: null },
      sourceView: "constraint_graph",
      bboxNorm: null,
      confidence: 0.92,
      evidenceStatus: "DERIVED",
      derivedFrom: deps,
      isUserCorrected: false,
      userCorrectedValueMm: null,
    };
    specifications.push(entry);
    byCanonical.set(cKey, entry);
  };

  // Derive consistent gear dimensions when explicit module + teeth are present
  const teeth = pos(getVal("teeth")) ?? pos(raw.gearParams?.teeth);
  const mod = pos(getVal("module")) ?? pos(raw.gearParams?.module);
  if (teeth && mod) {
    setDerived("pitchDiameter", "pitchDiameter", mod * teeth, ["module", "teeth"]);
    setDerived("outerDiameter", "outerDiameter", mod * (teeth + 2), ["module", "teeth"]);
  } else if (pos(getVal("outerDiameter")) && teeth && !mod) {
    setDerived("module", "module", getVal("outerDiameter") / (teeth + 2), ["outerDiameter", "teeth"]);
  }

  // Normalize extracted features
  const features = Array.isArray(raw.features)
    ? raw.features.map((f, idx) => ({
        id: f.id || `feat_${idx + 1}`,
        type: String(f.type || "feature").toLowerCase(),
        count: pos(f.count) ? Math.round(f.count) : 1,
        diameterMm: toMillimeters(f.diameter, f.unit || defaultUnit, defaultUnit),
        widthMm: toMillimeters(f.width, f.unit || defaultUnit, defaultUnit),
        lengthMm: toMillimeters(f.length, f.unit || defaultUnit, defaultUnit),
        depthMm: toMillimeters(f.depth, f.unit || defaultUnit, defaultUnit),
        patternRadiusMm: toMillimeters(f.patternRadius, f.unit || defaultUnit, defaultUnit),
        positionMm: Array.isArray(f.position)
          ? f.position.map((p) => toMillimeters(p, f.unit || defaultUnit, defaultUnit) ?? 0)
          : null,
        sourceView: String(f.sourceView || "orthographic").toLowerCase(),
        evidenceStatus: VALID_EVIDENCE_STATUS.has(String(f.evidenceStatus || "").toUpperCase())
          ? String(f.evidenceStatus).toUpperCase()
          : "INFERRED",
        confidence: Math.max(0, Math.min(1, num(f.confidence) ?? 0.75)),
      }))
    : [];

  // Normalize axial steps (if stepped shaft / stepped gear shaft / revolved component)
  const axialSteps = Array.isArray(raw.axialSteps)
    ? raw.axialSteps
        .map((s) => ({
          diameterMm: pos(toMillimeters(s.diameter, s.unit || defaultUnit, defaultUnit)),
          lengthMm: pos(toMillimeters(s.length, s.unit || defaultUnit, defaultUnit)),
          taperEndDiameterMm: pos(toMillimeters(s.taperEndDiameter, s.unit || defaultUnit, defaultUnit)),
          hasGearTeeth: Boolean(s.hasGearTeeth || (pos(s.teeth) && pos(s.teeth) >= 3)),
          teeth: pos(s.teeth) ? Math.round(pos(s.teeth)) : null,
          module: pos(s.module),
          helixAngle: num(s.helixAngle),
          hasThread: Boolean(s.hasThread),
          hasGroove: Boolean(s.hasGroove),
          hasKeyway: Boolean(s.hasKeyway),
        }))
        .filter((s) => s.diameterMm && s.lengthMm)
    : [];

  if (axialSteps.length > 0) {
    const totalStepLen = axialSteps.reduce((s, st) => s + st.lengthMm, 0);
    const maxStepDia = Math.max(...axialSteps.map((st) => st.diameterMm));
    setDerived("length", "length", totalStepLen, ["axialSteps.length"]);
    setDerived("outerDiameter", "outerDiameter", maxStepDia, ["axialSteps.diameter"]);
  }

  // Build geometric constraint graph
  const constraints = [];
  if (getVal("outerDiameter") && getVal("innerDiameter")) {
    constraints.push({
      type: "CONCENTRIC",
      entities: ["outerDiameter", "innerDiameter"],
      consistent: getVal("innerDiameter") < getVal("outerDiameter"),
    });
  }
  const boltFeat = features.find((f) => f.type.includes("bolt") || f.type.includes("pattern"));
  if (boltFeat && (getVal("pitchOrBoltCircleDiameter") || boltFeat.patternRadiusMm)) {
    constraints.push({
      type: "CIRCULAR_PATTERN",
      count: boltFeat.count,
      bcdMm: getVal("pitchOrBoltCircleDiameter") || boltFeat.patternRadiusMm * 2,
      consistent: true,
    });
  }
  if (teeth && mod) {
    constraints.push({
      type: "GEAR_KINEMATICS",
      teeth,
      moduleMm: mod,
      pitchDiameterMm: round(mod * teeth, 3),
      consistent: true,
    });
  }
  if (axialSteps.length > 1) {
    constraints.push({
      type: "AXIAL_STACK",
      stepCount: axialSteps.length,
      totalLengthMm: round(axialSteps.reduce((s, st) => s + st.lengthMm, 0), 3),
      consistent: true,
    });
  }

  const explicitCount = specifications.filter((s) => s.evidenceStatus === "EXPLICIT").length;
  const derivedCount = specifications.filter((s) => s.evidenceStatus === "DERIVED").length;
  const inferredCount = specifications.filter((s) => s.evidenceStatus === "INFERRED").length;
  const unknownCount = specifications.filter((s) => s.evidenceStatus === "UNKNOWN").length;

  const avgOcrConf = specifications.length > 0
    ? round(specifications.reduce((s, sp) => s + sp.confidence, 0) / specifications.length, 3)
    : 0;

  return {
    componentType: String(raw.componentType || "mechanical component"),
    drawingType: String(raw.drawingType || "orthographic_multi_view"),
    projectionConvention: String(raw.projectionConvention || "third_angle"),
    units: defaultUnit,
    normalizedUnit: "mm",
    scale: raw.scale ? String(raw.scale) : "1:1 (unspecified)",
    material: raw.material ? String(raw.material) : null,
    surfaceFinish: raw.surfaceFinish ? String(raw.surfaceFinish) : null,
    notes: Array.isArray(raw.notes) ? raw.notes.map(String) : [],
    gdAndT: Array.isArray(raw.gdAndT) ? raw.gdAndT : [],
    views,
    preprocessedViews: preprocessedList.flatMap((p) => p.viewRegions || []),
    specifications,
    resolvedValuesMm: Object.fromEntries(Array.from(byCanonical.entries()).map(([k, v]) => [k, v.valueMm])),
    features,
    axialSteps,
    gearParams: raw.gearParams || null,
    constraints,
    conflicts,
    unresolvedSpecifications: Array.isArray(raw.unresolvedSpecifications) ? raw.unresolvedSpecifications.map(String) : [],
    coverage: {
      totalSpecifications: specifications.length,
      explicitCount,
      derivedCount,
      inferredCount,
      unknownCount,
      explicitCoveragePct: specifications.length > 0 ? round((explicitCount / specifications.length) * 100, 2) : 0,
      derivedCoveragePct: specifications.length > 0 ? round((derivedCount / specifications.length) * 100, 2) : 0,
      ocrExtractionConfidence: avgOcrConf,
    },
  };
}

/**
 * Compiles a structured engineeringSpec into an editable parametric CAD
 * `analysis` + `geometryRecipe` compatible with reconstruction_export.py and
 * Three.js reconstruct.js.
 */
export function buildCadAnalysisFromSpec(spec) {
  const v = spec.resolvedValuesMm || {};
  const typeLower = String(spec.componentType || "").toLowerCase();
  const feats = spec.features || [];

  const od = pos(v.outerDiameter);
  const id = pos(v.innerDiameter) ?? 0;
  const length = pos(v.length);
  const width = pos(v.width);
  const height = pos(v.height);
  const thickness = pos(v.thickness) ?? height ?? length;

  const hasGear = Boolean(spec.gearParams?.teeth || v.teeth || /gear|pinion|sprocket/.test(typeLower));
  const hasBoltFlange = feats.some((f) => f.type.includes("bolt") || f.type.includes("flange")) || /flange/.test(typeLower);
  const hasBearing = /bearing/.test(typeLower) || feats.some((f) => f.type.includes("ball") || f.type.includes("race"));
  const hasSteps = Array.isArray(spec.axialSteps) && spec.axialSteps.length > 1;
  const isRectangular = Boolean(length && width && !od && !hasGear && !hasSteps);

  const gearStep = hasSteps
    ? spec.axialSteps.find((st) => st.hasGearTeeth) || (hasGear ? spec.axialSteps.reduce((a, b) => (b.diameterMm > a.diameterMm ? b : a)) : null)
    : null;
  const dimensions = {
    ...(od ? { outerDiameter: od } : {}),
    ...(id > 0 ? { innerDiameter: id } : {}),
    ...(length ? { length } : {}),
    ...(width ? { width } : {}),
    ...(height ? { height } : {}),
    ...(gearStep ? { thickness: gearStep.lengthMm } : (thickness ? { thickness } : {})),
  };

  let geometryRecipe = null;
  let gearType = null;

  if (hasSteps) {
    // Center stepped shaft / stepped gear shaft along Z for clean CAD & Three.js alignment
    const totalStepLen = spec.axialSteps.reduce((s, st) => s + st.lengthMm, 0);
    let cursorZ = -totalStepLen / 2;
    const defaultTeeth = pos(v.teeth) ?? pos(spec.gearParams?.teeth);
    const defaultMod = pos(v.module) ?? pos(spec.gearParams?.module);
    const defaultHelix = num(spec.gearParams?.helixAngle) ?? (/helical/.test(typeLower) ? 15 : 0);
    const defaultPressure = pos(v.pressureAngle) ?? pos(spec.gearParams?.pressureAngle) ?? 20;

    // If hasGear is true but no step explicitly marked hasGearTeeth, mark the widest step
    const anyMarkedGear = spec.axialSteps.some((st) => st.hasGearTeeth);
    const maxStepDia = Math.max(...spec.axialSteps.map((st) => st.diameterMm));

    const axialSegments = spec.axialSteps.map((st, idx) => {
      const outerR = round(st.diameterMm / 2, 3);
      const innerR = id > 0 && id < st.diameterMm ? round(id / 2, 3) : 0;
      const isToothed = st.hasGearTeeth || (hasGear && !anyMarkedGear && st.diameterMm === maxStepDia);
      const stepTeeth = isToothed ? (st.teeth || (defaultTeeth ? Math.round(defaultTeeth) : 20)) : null;
      const stepMod = isToothed ? (st.module || defaultMod || round(st.diameterMm / (stepTeeth + 2), 3)) : null;
      const stepHelix = isToothed ? (st.helixAngle ?? defaultHelix ?? 0) : 0;

      const seg = {
        id: `step_${idx + 1}`,
        label: isToothed ? `Gear Stage ${idx + 1}` : `Step ${idx + 1} (Ø${st.diameterMm}mm)`,
        kind: isToothed ? "gear_teeth" : (st.taperEndDiameterMm ? "cone" : "cylinder"),
        zStart: round(cursorZ, 3),
        zEnd: round(cursorZ + st.lengthMm, 3),
        radius: outerR,
        innerRadius: innerR,
        diameterStart: st.diameterMm,
        diameterEnd: st.taperEndDiameterMm || st.diameterMm,
        boreDiameter: innerR * 2,
        ...(isToothed
          ? {
              teeth: stepTeeth,
              module: stepMod,
              helixAngle: stepHelix,
              pressureAngle: defaultPressure,
              featureType: stepHelix !== 0 ? "helical_gear_teeth" : "gear_teeth",
            }
          : {}),
      };
      cursorZ += st.lengthMm;
      return seg;
    });

    // Build stepped revolvedProfile envelope for OpenCASCADE B-Rep export/validation
    const revolvedProfile = [];
    for (const seg of axialSegments) {
      revolvedProfile.push({ z: seg.zStart, radius: seg.radius });
      revolvedProfile.push({ z: seg.zEnd, radius: seg.radius });
    }
    if (id > 0) {
      revolvedProfile.push({ z: axialSegments[axialSegments.length - 1].zEnd, radius: round(id / 2, 3) });
      revolvedProfile.push({ z: axialSegments[0].zStart, radius: round(id / 2, 3) });
    } else {
      revolvedProfile.push({ z: axialSegments[axialSegments.length - 1].zEnd, radius: 0 });
      revolvedProfile.push({ z: axialSegments[0].zStart, radius: 0 });
    }

    if (hasGear) {
      gearType = /helical/.test(typeLower) || defaultHelix !== 0 ? "helical" : /bevel/.test(typeLower) ? "bevel" : "spur";
    }

    const modifiers = [];
    spec.axialSteps.forEach((st, idx) => {
      if (st.hasKeyway) modifiers.push({ type: "keyway", targetSegment: `step_${idx + 1}`, width: round(Math.max(2, st.diameterMm * 0.2), 2), depth: round(Math.max(1.5, st.diameterMm * 0.1), 2) });
      if (st.hasGroove) modifiers.push({ type: "groove", targetSegment: `step_${idx + 1}`, width: 2.0, depth: round(Math.max(1.0, st.diameterMm * 0.08), 2) });
    });
    const keywayFeat = feats.find((f) => f.type.includes("keyway"));
    const keywayObj = keywayFeat
      ? {
          width: keywayFeat.widthMm || round(Math.max(4, (id || 30) * 0.28), 2),
          height: keywayFeat.depthMm || round(Math.max(2, (id || 30) * 0.08), 2),
        }
      : null;

    geometryRecipe = {
      style: "axial_segments",
      axialSegments,
      revolvedProfile,
      ...(id > 0 ? { boreRadius: round(id / 2, 3) } : {}),
      ...(keywayObj ? { keyway: keywayObj } : {}),
      ...(modifiers.length ? { modifiers } : {}),
    };
  } else if (hasGear) {
    const teeth = Math.max(6, Math.round(pos(v.teeth) ?? pos(spec.gearParams?.teeth) ?? 20));
    const mod = pos(v.module) ?? pos(spec.gearParams?.module) ?? (od ? round(od / (teeth + 2), 3) : 2.0);
    const gearOd = od ?? round(mod * (teeth + 2), 3);
    const faceW = thickness ?? round(gearOd * 0.25, 2);
    gearType = /helical/.test(typeLower) ? "helical" : /bevel/.test(typeLower) ? "bevel" : /worm/.test(typeLower) ? "worm" : "spur";
    const keywayFeat = feats.find((f) => f.type.includes("keyway"));
    geometryRecipe = {
      style: "gear",
      gear: {
        gearType,
        teeth,
        module: mod,
        outerDiameter: gearOd,
        faceWidth: faceW,
        pressureAngle: pos(v.pressureAngle) ?? pos(spec.gearParams?.pressureAngle) ?? 20,
        boreRadius: id > 0 && id < gearOd ? round(id / 2, 3) : 0,
        hubDiameter: 0,
        hubLength: 0,
        ...(keywayFeat ? { keyway: { width: keywayFeat.widthMm || round(Math.max(2, id * 0.25), 2), height: keywayFeat.depthMm || round(Math.max(1.5, id * 0.14), 2) } } : {}),
      },
    };
  } else if (hasBearing && od) {
    const ballFeat = feats.find((f) => f.type.includes("ball"));
    geometryRecipe = {
      style: "bearing",
      bearing: {
        outerDiameter: od,
        innerDiameter: id > 0 ? id : round(od * 0.45, 2),
        width: thickness || round(od * 0.28, 2),
        ballCount: ballFeat?.count || 8,
      },
    };
  } else if (hasBoltFlange && od) {
    const boltFeat = feats.find((f) => f.type.includes("bolt") || f.type.includes("hole") || f.type.includes("pattern"));
    const bcd = pos(v.pitchOrBoltCircleDiameter) || (boltFeat?.patternRadiusMm ? boltFeat.patternRadiusMm * 2 : round(od * 0.72, 2));
    geometryRecipe = {
      style: "flange",
      flange: {
        outerDiameter: od,
        innerDiameter: id > 0 && id < od ? id : round(od * 0.35, 2),
        thickness: thickness || round(od * 0.16, 2),
        boltCount: boltFeat?.count || 4,
        boltCircleDiameter: bcd,
        boltHoleDiameter: pos(v.holeDiameter) || boltFeat?.diameterMm || round(od * 0.09, 2),
      },
    };
  } else if (isRectangular || (length && width)) {
    const l = length || od || 80;
    const w = width || od || 50;
    const d = thickness || height || 15;
    const halfL = l / 2;
    const halfW = w / 2;
    const outline = [
      { x: -halfL, y: -halfW },
      { x: halfL, y: -halfW },
      { x: halfL, y: halfW },
      { x: -halfL, y: halfW },
    ];
    const holes = [];
    for (const f of feats) {
      if (f.type.includes("hole") || f.type.includes("bore")) {
        const r = (f.diameterMm || pos(v.holeDiameter) || 10) / 2;
        if (f.positionMm && f.positionMm.length >= 2) {
          holes.push({ cx: f.positionMm[0], cy: f.positionMm[1], radius: r });
        } else if (f.count === 1) {
          holes.push({ cx: 0, cy: 0, radius: r });
        } else if (f.count === 4) {
          const ox = halfL * 0.65;
          const oy = halfW * 0.65;
          holes.push({ cx: -ox, cy: -oy, radius: r }, { cx: ox, cy: -oy, radius: r }, { cx: ox, cy: oy, radius: r }, { cx: -ox, cy: oy, radius: r });
        } else {
          for (let k = 0; k < f.count; k += 1) {
            const ang = (2 * Math.PI * k) / f.count;
            const pr = f.patternRadiusMm || Math.min(halfL, halfW) * 0.55;
            holes.push({ cx: round(pr * Math.cos(ang), 3), cy: round(pr * Math.sin(ang), 3), radius: r });
          }
        }
      }
    }
    geometryRecipe = {
      style: "extruded",
      outline,
      holes,
      depth: d,
    };
  } else if (od) {
    const h = thickness || length || round(od * 0.5, 2);
    const outerR = od / 2;
    const innerR = id > 0 && id < od ? id / 2 : 0;
    const revolvedProfile = innerR > 0
      ? [
          { z: 0, radius: innerR },
          { z: 0, radius: outerR },
          { z: h, radius: outerR },
          { z: h, radius: innerR },
        ]
      : [
          { z: 0, radius: 0 },
          { z: 0, radius: outerR },
          { z: h, radius: outerR },
          { z: h, radius: 0 },
        ];
    geometryRecipe = {
      style: "revolved",
      revolvedProfile,
    };
  }

  const parameterConfidence = {};
  for (const [k, entry] of Object.entries(spec.resolvedValuesMm || {})) {
    const sp = spec.specifications.find((s) => s.canonicalKey === k && s.valueMm === entry);
    parameterConfidence[k] = sp?.evidenceStatus === "EXPLICIT" ? "MEASURED" : sp?.evidenceStatus === "DERIVED" ? "ESTIMATED" : "UNKNOWN";
  }

  return {
    componentType: spec.componentType || "mechanical component",
    confidence: spec.coverage?.ocrExtractionConfidence || 0.85,
    geometryType: geometryRecipe?.style || "parametric_solid",
    gearType,
    classificationSource: "engineering_drawing",
    requiresGearTypeConfirmation: false,
    dimensions,
    features: feats.map((f) => `${f.count > 1 ? `${f.count}x ` : ""}${f.type}${f.diameterMm ? ` (Ø${f.diameterMm}mm)` : ""}`),
    ...(hasGear && geometryRecipe?.gear ? { teeth: geometryRecipe.gear.teeth, module: geometryRecipe.gear.module } : {}),
    ...(hasBoltFlange && geometryRecipe?.flange ? { boltCount: geometryRecipe.flange.boltCount } : {}),
    ...(hasBearing && geometryRecipe?.bearing ? { ballCount: geometryRecipe.bearing.ballCount } : {}),
    materialEstimate: spec.material || "Unspecified (Engineering Drawing)",
    manufacturingProcess: spec.surfaceFinish ? `CNC Machining (${spec.surfaceFinish})` : "CNC Machining",
    reasoning: `Reconstructed from engineering drawing (${spec.views.length} view(s), ${spec.coverage.explicitCount} explicit dimensions, ${spec.coverage.derivedCount} derived).`,
    uncertainties: [
      ...(spec.unresolvedSpecifications || []),
      ...(spec.conflicts || []).map((c) => `Conflict on ${c.canonicalKey}: [${c.valuesMm.join(" vs ")} mm] resolved to ${c.chosenValueMm} mm (${c.chosenSource}).`),
    ],
    parameterConfidence,
    engineeringSpec: spec,
    geometryRecipe,
  };
}
