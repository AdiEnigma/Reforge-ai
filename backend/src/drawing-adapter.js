/**
 * drawing-adapter.js
 * Node.js bridge to python-engine/exports/drawing_analyzer.py for:
 *  - Automatic input classification (OBJECT_IMAGE vs ENGINEERING_DRAWING vs AMBIGUOUS vs UNSUPPORTED)
 *  - Drawing preprocessing (upscaling, deskewing, denoising, CLAHE, view-region segmentation)
 *  - Multi-view CAD orthographic projection validation
 *  - Optional PDF-to-PNG rasterization via PyMuPDF (fitz)
 */

import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "..", "..");
const DRAWING_SCRIPT = path.resolve(REPO_ROOT, "python-engine", "exports", "drawing_analyzer.py");

function resolvePythonBin() {
  if (process.env.CAD_EXPORT_PYTHON) return process.env.CAD_EXPORT_PYTHON;
  const winVenv = path.join(REPO_ROOT, ".venv", "Scripts", "python.exe");
  if (existsSync(winVenv)) return winVenv;
  const posixVenv = path.join(REPO_ROOT, ".venv", "bin", "python");
  if (existsSync(posixVenv)) return posixVenv;
  return process.platform === "win32" ? "python" : "python3";
}

function runDrawingPython(payload, timeoutMs = 45000, pythonOverride = null) {
  return new Promise((resolve, reject) => {
    const py = pythonOverride || resolvePythonBin();
    const child = spawn(py, [DRAWING_SCRIPT], {
      cwd: REPO_ROOT,
      stdio: ["pipe", "pipe", "pipe"],
    });

    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => {
      try { child.kill(); } catch {}
      reject(new Error(`Drawing analyzer timed out after ${timeoutMs} ms`));
    }, timeoutMs);

    child.stdout.on("data", (d) => { stdout += d.toString(); });
    child.stderr.on("data", (d) => { stderr += d.toString(); });
    child.on("error", (err) => {
      clearTimeout(timer);
      reject(err);
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      const lines = stdout.trim().split(/\r?\n/).filter(Boolean);
      const last = lines[lines.length - 1] || "";
      try {
        const parsed = JSON.parse(last);
        if (code !== 0 && !parsed.ok) {
          return reject(new Error(parsed.error || stderr || `Drawing analyzer exited with ${code}`));
        }
        return resolve(parsed);
      } catch {
        return reject(new Error(stderr || stdout || `Drawing analyzer failed (exit ${code})`));
      }
    });

    child.stdin.write(JSON.stringify(payload));
    child.stdin.end();
  });
}

/**
 * Rasterizes a base64 PDF into up to 4 PNG page images using system python + PyMuPDF (fitz).
 */
export async function rasterizePdfDrawing(pdfBase64, maxPages = 4) {
  const py = process.platform === "win32" ? "python" : "python3";
  const script = `
import base64, json, sys
try:
    import fitz
except Exception as e:
    print(json.dumps({"ok": False, "error": f"PyMuPDF (fitz) not available: {e}"}))
    sys.exit(1)
raw = base64.b64decode(sys.stdin.read().strip())
doc = fitz.open(stream=raw, filetype="pdf")
pages = []
for i, page in enumerate(doc):
    if i >= ${Math.max(1, Math.min(8, maxPages))}:
        break
    pix = page.get_pixmap(dpi=200)
    pages.append({"data": base64.b64encode(pix.tobytes("png")).decode("ascii"), "mimeType": "image/png", "pageNumber": i + 1})
print(json.dumps({"ok": True, "pages": pages}))
`;
  return new Promise((resolve, reject) => {
    const child = spawn(py, ["-c", script], { cwd: REPO_ROOT, stdio: ["pipe", "pipe", "pipe"] });
    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => {
      try { child.kill(); } catch {}
      reject(new Error("PDF rasterization timed out"));
    }, 30000);
    child.stdout.on("data", (d) => { stdout += d.toString(); });
    child.stderr.on("data", (d) => { stderr += d.toString(); });
    child.on("close", (code) => {
      clearTimeout(timer);
      try {
        const parsed = JSON.parse(stdout.trim().split(/\r?\n/).pop() || "{}");
        if (code !== 0 || !parsed.ok) return reject(new Error(parsed.error || stderr || "PDF conversion failed"));
        return resolve(parsed.pages || []);
      } catch {
        return reject(new Error(stderr || "PDF conversion failed"));
      }
    });
    child.stdin.write(String(pdfBase64 || "").replace(/\s/g, ""));
    child.stdin.end();
  });
}

/**
 * Classifies one or more uploaded images into:
 * OBJECT_IMAGE | ENGINEERING_DRAWING | AMBIGUOUS | UNSUPPORTED
 */
export async function classifyInputImages(images) {
  if (!Array.isArray(images) || images.length === 0) {
    return {
      classification: "UNSUPPORTED",
      confidence: 1.0,
      needsUserConfirmation: false,
      perImage: [],
    };
  }

  const perImage = [];
  for (let i = 0; i < images.length; i += 1) {
    const img = images[i];
    const res = await runDrawingPython({
      action: "classify",
      imageBase64: img.data,
      mimeType: img.mimeType || "image/png",
    });
    perImage.push({ index: i, ...res });
  }

  const unsupported = perImage.filter((r) => r.classification === "UNSUPPORTED");
  if (unsupported.length === perImage.length) {
    return {
      classification: "UNSUPPORTED",
      confidence: unsupported[0]?.confidence ?? 0.95,
      needsUserConfirmation: false,
      reason: unsupported[0]?.reason || "Unsupported input image.",
      perImage,
    };
  }

  const drawings = perImage.filter((r) => r.classification === "ENGINEERING_DRAWING");
  const objects = perImage.filter((r) => r.classification === "OBJECT_IMAGE");
  const ambiguous = perImage.filter((r) => r.classification === "AMBIGUOUS");

  if (drawings.length > 0 && objects.length === 0) {
    const avgConf = drawings.reduce((s, d) => s + (d.confidence || 0), 0) / drawings.length;
    return {
      classification: "ENGINEERING_DRAWING",
      confidence: Number(avgConf.toFixed(3)),
      needsUserConfirmation: false,
      evidence: drawings[0].evidence || {},
      perImage,
    };
  }

  if (objects.length > 0 && drawings.length === 0 && ambiguous.length === 0) {
    const avgConf = objects.reduce((s, o) => s + (o.confidence || 0), 0) / objects.length;
    return {
      classification: "OBJECT_IMAGE",
      confidence: Number(avgConf.toFixed(3)),
      needsUserConfirmation: false,
      evidence: objects[0].evidence || {},
      perImage,
    };
  }

  const maxConf = Math.max(...perImage.map((r) => r.confidence || 0), 0);
  return {
    classification: "AMBIGUOUS",
    confidence: Number(maxConf.toFixed(3)),
    needsUserConfirmation: true,
    reason: drawings.length > 0 && objects.length > 0
      ? "Mixed engineering drawing and object images detected."
      : "Visual layout is ambiguous between a technical drawing and a white-background object photo.",
    evidence: perImage[0]?.evidence || {},
    perImage,
  };
}

/**
 * Runs drawing preprocessing (deskewing, denoising, contrast enhancement,
 * view-region segmentation) on all drawing images.
 */
export async function preprocessDrawingImages(images) {
  const results = [];
  for (let i = 0; i < images.length; i += 1) {
    const img = images[i];
    const res = await runDrawingPython({
      action: "preprocess",
      imageBase64: img.data,
      mimeType: img.mimeType || "image/png",
    });
    results.push({ index: i, ...res });
  }
  return results;
}

/**
 * Projects reconstructed 3D CAD geometry into orthographic views and compares
 * against segmented drawing view regions.
 */
export async function validateDrawingMultiview(analysis, viewRegions) {
  return runDrawingPython({
    action: "validate_multiview",
    analysis,
    viewRegions: Array.isArray(viewRegions) ? viewRegions : [],
  });
}
