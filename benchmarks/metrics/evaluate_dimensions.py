"""
evaluate_dimensions.py — Dimensional Error and Feature Recognition Evaluator

Computes:
- Dimensional Mean Absolute Error (MAE) in mm
- Dimensional Root Mean Square Error (RMSE) in mm
- Mean Absolute Percentage Error (MAPE) in %
- Feature recognition accuracy (%)
- Gear tooth count exact match & relative error (%)
- Hole detection accuracy (%)
"""

import math
import numpy as np

def evaluate_dimensional_metrics(ground_truth_dims, predicted_dims):
    """
    Compares key geometric dimensions between ground truth and prediction.
    ground_truth_dims: dict of {dim_name: float_val}
    predicted_dims: dict of {dim_name: float_val}
    """
    errors = []
    pct_errors = []
    comparisons = {}
    
    # Common dimensional keys across mechanical components
    dim_aliases = {
        "outer_diameter": ["outer_diameter", "od", "diameter", "max_diameter"],
        "bore": ["bore", "id", "inner_diameter", "central_bore", "min_diameter"],
        "length": ["length", "l", "total_length"],
        "width": ["width", "w", "base_width"],
        "height": ["height", "h", "upright_height"],
        "thickness": ["thickness", "t", "face_width", "flange_thickness"],
        "pitch_diameter": ["pitch_diameter", "pitch_d"],
        "bcd": ["bcd", "bolt_circle_diameter"]
    }
    
    for canon_key, aliases in dim_aliases.items():
        # Find if gt has this key
        gt_val = None
        for a in aliases:
            if a in ground_truth_dims and ground_truth_dims[a] is not None:
                gt_val = float(ground_truth_dims[a])
                break
                
        if gt_val is None or gt_val <= 0:
            continue
            
        # Find if pred has this key
        pred_val = None
        for a in aliases:
            if a in predicted_dims and predicted_dims[a] is not None:
                try:
                    pred_val = float(predicted_dims[a])
                    break
                except (ValueError, TypeError):
                    continue
                    
        if pred_val is not None:
            err = abs(pred_val - gt_val)
            pct = (err / gt_val) * 100.0
            errors.append(err)
            pct_errors.append(pct)
            comparisons[canon_key] = {
                "ground_truth": gt_val,
                "predicted": pred_val,
                "absolute_error_mm": err,
                "percentage_error": pct
            }
        else:
            # Missing predicted dimension penalized with full error
            comparisons[canon_key] = {
                "ground_truth": gt_val,
                "predicted": None,
                "absolute_error_mm": gt_val,
                "percentage_error": 100.0
            }
            errors.append(gt_val)
            pct_errors.append(100.0)
            
    if not errors:
        return {
            "mae_mm": None, "rmse_mm": None, "mape_pct": None,
            "comparisons": {}
        }
        
    mae = float(np.mean(errors))
    rmse = float(np.sqrt(np.mean(np.array(errors)**2)))
    mape = float(np.mean(pct_errors))
    
    return {
        "mae_mm": mae,
        "rmse_mm": rmse,
        "mape_pct": mape,
        "dimension_count": len(errors),
        "comparisons": comparisons
    }

def evaluate_feature_metrics(gt_features, pred_features):
    """
    Evaluates feature counts (teeth, holes, keyways, ribs).
    """
    results = {
        "gear_tooth_accuracy_pct": None,
        "hole_detection_accuracy_pct": None,
        "feature_accuracy_pct": 100.0
    }
    
    feature_scores = []
    
    # 1. Tooth count (if gear)
    if "tooth_count" in gt_features:
        gt_teeth = int(gt_features["tooth_count"])
        pred_teeth = pred_features.get("tooth_count")
        if pred_teeth is not None:
            try:
                pred_teeth = int(pred_teeth)
                diff = abs(pred_teeth - gt_teeth)
                tooth_acc = max(0.0, 100.0 - (diff / gt_teeth * 100.0))
                results["gear_tooth_accuracy_pct"] = float(tooth_acc)
                feature_scores.append(tooth_acc)
            except (ValueError, TypeError):
                results["gear_tooth_accuracy_pct"] = 0.0
                feature_scores.append(0.0)
        else:
            results["gear_tooth_accuracy_pct"] = 0.0
            feature_scores.append(0.0)
            
    # 2. Hole count
    if "holes" in gt_features:
        gt_holes = int(gt_features["holes"])
        pred_holes = pred_features.get("holes") or pred_features.get("hole_count") or pred_features.get("bolt_count")
        if pred_holes is not None:
            try:
                pred_holes = int(pred_holes)
                diff = abs(pred_holes - gt_holes)
                denom = max(gt_holes, 1)
                hole_acc = max(0.0, 100.0 - (diff / denom * 100.0))
                results["hole_detection_accuracy_pct"] = float(hole_acc)
                feature_scores.append(hole_acc)
            except (ValueError, TypeError):
                results["hole_detection_accuracy_pct"] = 0.0
                feature_scores.append(0.0)
        else:
            # If gt has 0 holes and pred has 0 holes
            if gt_holes == 0:
                results["hole_detection_accuracy_pct"] = 100.0
                feature_scores.append(100.0)
            else:
                results["hole_detection_accuracy_pct"] = 0.0
                feature_scores.append(0.0)
                
    # 3. Keyway detection
    if "keyway" in gt_features:
        gt_kw = bool(gt_features["keyway"])
        pred_kw = bool(pred_features.get("keyway"))
        feature_scores.append(100.0 if gt_kw == pred_kw else 0.0)
        
    if feature_scores:
        results["feature_accuracy_pct"] = float(np.mean(feature_scores))
    else:
        results["feature_accuracy_pct"] = 100.0
        
    return results
