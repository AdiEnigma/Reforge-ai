"""
run_test_suites.py — Automated Test Suite Pass Rate Evaluator

Executes and aggregates results across:
1. Backend test suite (Node test runner)
2. Frontend test suite (Node test runner)
3. Python CAD test suite (Pytest)
4. Vision engine test suite (Pytest)

Generates: benchmarks/results/test_results.json
"""

import os
import sys
import json
import time
import subprocess

RESULTS_DIR = os.path.abspath("benchmarks/results")
os.makedirs(RESULTS_DIR, exist_ok=True)

def run_suite(name, cmd, cwd):
    t0 = time.time()
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=180
        )
        elapsed = time.time() - t0
        output = proc.stdout + proc.stderr
        passed = (proc.returncode == 0)
        return {
            "suite_name": name,
            "command": cmd,
            "passed": passed,
            "returncode": proc.returncode,
            "duration_sec": round(elapsed, 2),
            "output_tail": "\n".join(output.strip().split("\n")[-10:])
        }
    except Exception as e:
        return {
            "suite_name": name,
            "command": cmd,
            "passed": False,
            "error": str(e),
            "duration_sec": round(time.time() - t0, 2)
        }

def collect_all_tests():
    root = os.path.abspath(".")
    suites = [
        ("Backend Test Suite", "npm test", os.path.join(root, "backend")),
        ("Frontend Test Suite", "npm test", os.path.join(root, "frontend")),
        ("Python CAD Test Suite", r"..\.venv\Scripts\python.exe -m pytest tests", os.path.join(root, "python-engine")),
        ("Vision Engine Unit Test Suite", r"..\.venv\Scripts\python.exe -m pytest tests/test_opencv_features.py tests/test_tooth_count.py", os.path.join(root, "vision-engine")),
    ]
    
    results = []
    for name, cmd, cwd in suites:
        print(f"Running {name}...")
        res = run_suite(name, cmd, cwd)
        results.append(res)
        status_str = "PASSED" if res["passed"] else "FAILED"
        print(f"  -> {status_str} in {res['duration_sec']}s")
        
    total_passed = sum(1 for r in results if r["passed"])
    overall_pass_rate = (total_passed / len(results)) * 100.0
    
    test_report = {
        "timestamp": time.time(),
        "total_suites_evaluated": len(results),
        "total_suites_passed": total_passed,
        "automated_test_pass_rate_pct": overall_pass_rate,
        "suites": results
    }
    
    out_path = os.path.join(RESULTS_DIR, "test_results.json")
    with open(out_path, "w") as f:
        json.dump(test_report, f, indent=2)
        
    print(f"\n[DONE] Saved test results to {out_path} (Pass rate: {overall_pass_rate:.1f}%)")
    return test_report

if __name__ == "__main__":
    collect_all_tests()
