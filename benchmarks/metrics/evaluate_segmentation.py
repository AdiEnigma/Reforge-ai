"""
evaluate_segmentation.py — 2D Segmentation Mask Metric Evaluator

Computes:
- Segmentation IoU (Ground Truth Jaccard Index)
- Precision
- Recall
- F1 Score
against binary masks in benchmarks/rendered_images/<id>/masks/
"""

import os
import cv2
import numpy as np

def evaluate_mask(pred_mask, gt_mask):
    """
    Evaluates a single predicted binary mask against a ground truth mask.
    pred_mask, gt_mask: numpy 2D arrays (0 or 255/1).
    """
    if pred_mask is None or gt_mask is None:
        return {"iou_pct": 0.0, "precision_pct": 0.0, "recall_pct": 0.0, "f1_pct": 0.0}
        
    # Resize prediction to match GT if needed
    if pred_mask.shape != gt_mask.shape:
        pred_mask = cv2.resize(pred_mask.astype(np.uint8), (gt_mask.shape[1], gt_mask.shape[0]), interpolation=cv2.INTER_NEAREST)
        
    bin_pred = (pred_mask > 127).astype(bool)
    bin_gt = (gt_mask > 127).astype(bool)
    
    tp = np.logical_and(bin_pred, bin_gt).sum()
    fp = np.logical_and(bin_pred, np.logical_not(bin_gt)).sum()
    fn = np.logical_and(np.logical_not(bin_pred), bin_gt).sum()
    
    intersection = tp
    union = tp + fp + fn
    
    iou = float(intersection / union * 100.0) if union > 0 else (100.0 if np.all(~bin_gt) and np.all(~bin_pred) else 0.0)
    precision = float(tp / (tp + fp) * 100.0) if (tp + fp) > 0 else 0.0
    recall = float(tp / (tp + fn) * 100.0) if (tp + fn) > 0 else 0.0
    f1 = float(2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    
    return {
        "iou_pct": iou,
        "precision_pct": precision,
        "recall_pct": recall,
        "f1_pct": f1
    }

def evaluate_component_masks(comp_id, pred_mask_dir, rendered_base_dir="benchmarks/rendered_images"):
    """
    Evaluates all rendered views (top, isometric, side, oblique) for a component.
    """
    views = ["top", "isometric", "side", "oblique"]
    gt_mask_dir = os.path.join(rendered_base_dir, comp_id, "masks")
    
    view_metrics = []
    for v in views:
        gt_path = os.path.join(gt_mask_dir, f"{v}_mask.png")
        pred_path = os.path.join(pred_mask_dir, f"{v}_mask.png") if pred_mask_dir else None
        
        if not os.path.exists(gt_path):
            continue
            
        gt_mask = cv2.imread(gt_path, cv2.IMREAD_GRAYSCALE)
        pred_mask = cv2.imread(pred_path, cv2.IMREAD_GRAYSCALE) if (pred_path and os.path.exists(pred_path)) else None
        
        m = evaluate_mask(pred_mask, gt_mask)
        m["view"] = v
        view_metrics.append(m)
        
    if not view_metrics:
        return {"mean_iou": 0.0, "mean_precision": 0.0, "mean_recall": 0.0, "mean_f1": 0.0}
        
    return {
        "mean_iou_pct": float(np.mean([m["iou_pct"] for m in view_metrics])),
        "mean_precision_pct": float(np.mean([m["precision_pct"] for m in view_metrics])),
        "mean_recall_pct": float(np.mean([m["recall_pct"] for m in view_metrics])),
        "mean_f1_pct": float(np.mean([m["f1_pct"] for m in view_metrics])),
        "per_view": view_metrics
    }
