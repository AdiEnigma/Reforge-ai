/**
 * generation-history-service.js
 * Immutable generation history persistence in SQLite (`generation_history`).
 * Each Generate or Regenerate creates a new record with a unique generationId
 * and never overwrites previous generations.
 */

import crypto from "node:crypto";

export function createGenerationId() {
  return `gen_${Date.now()}_${crypto.randomBytes(4).toString("hex")}`;
}

export function recordGeneration(db, {
  generationId = createGenerationId(),
  workbenchId = null,
  userId = null,
  generationType = "generate",
  inputImages = [],
  geometryRef = null,
  metrics = null,
  validation = null,
  config = null,
  errors = [],
  warnings = [],
  status = "FAILED",
  createdAt = Date.now(),
}) {
  if (!db) return null;

  const stmt = db.prepare(`
    INSERT INTO generation_history (
      id, workbench_id, user_id, generation_type,
      input_images_json, geometry_ref_json, metrics_json,
      validation_json, config_json, errors_json, warnings_json,
      status, created_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
  `);

  stmt.run(
    generationId,
    workbenchId || null,
    userId || null,
    generationType === "regenerate" ? "regenerate" : "generate",
    JSON.stringify(inputImages || []),
    JSON.stringify(geometryRef || null),
    JSON.stringify(metrics || null),
    JSON.stringify(validation || null),
    JSON.stringify(config || null),
    JSON.stringify(errors || []),
    JSON.stringify(warnings || []),
    String(status || "FAILED"),
    createdAt
  );

  return getGeneration(db, generationId);
}

function hydrateRow(row) {
  if (!row) return null;
  const parse = (s, fb) => {
    try { return s ? JSON.parse(s) : fb; } catch { return fb; }
  };
  return {
    generationId: row.id,
    workbenchId: row.workbench_id,
    userId: row.user_id,
    generationType: row.generation_type,
    inputImages: parse(row.input_images_json, []),
    geometryRef: parse(row.geometry_ref_json, null),
    metrics: parse(row.metrics_json, null),
    validation: parse(row.validation_json, null),
    config: parse(row.config_json, null),
    errors: parse(row.errors_json, []),
    warnings: parse(row.warnings_json, []),
    status: row.status,
    createdAt: row.created_at,
  };
}

export function getGeneration(db, generationId) {
  if (!db || !generationId) return null;
  const row = db.prepare("SELECT * FROM generation_history WHERE id = ?").get(generationId);
  return hydrateRow(row);
}

export function listGenerations(db, { workbenchId = null, userId = null, limit = 50 } = {}) {
  if (!db) return [];
  const clauses = [];
  const params = [];
  if (workbenchId) {
    clauses.push("workbench_id = ?");
    params.push(workbenchId);
  }
  if (userId) {
    clauses.push("user_id = ?");
    params.push(userId);
  }
  const where = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
  const safeLimit = Math.max(1, Math.min(200, Number(limit) || 50));
  params.push(safeLimit);

  const rows = db
    .prepare(`SELECT * FROM generation_history ${where} ORDER BY created_at DESC LIMIT ?`)
    .all(...params);
  return rows.map(hydrateRow);
}
