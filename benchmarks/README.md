# ReForge AI — Quantitative Benchmarking and Comparative Performance Evaluation

This directory contains the automated, scientifically rigorous quantitative evaluation framework for **ReForge AI**, designed for B.Tech research project reports and peer-reviewed technical publications.

---

## 1. Directory Structure

```text
benchmarks/
├── datasets/                   # Benchmark configuration and manifest
├── ground_truth/               # 32 Ground-Truth CAD models (STEP, STL, metadata.json)
├── rendered_images/            # Multi-view synthetic renders (top, iso, side, oblique) & masks
├── predictions/                # ReForge AI reconstructed STEP/STL solids and masks
├── metrics/
│   ├── evaluate_geometry.py    # Chamfer distance, Hausdorff, 3D IoU, B-Rep validity
│   ├── evaluate_segmentation.py# 2D Segmentation IoU, Precision, Recall, F1
│   └── evaluate_dimensions.py  # Dimensional MAE, RMSE, MAPE, feature accuracy
├── results/
│   ├── benchmark_results.csv   # Comprehensive summary metric table
│   ├── per_component_results.csv# Granular per-component measurements
│   ├── ablation_results.csv    # 7-stage architectural ablation evaluation
│   ├── comparative_analysis.csv# Comparison against published literature
│   ├── test_results.json       # Automated test suite pass rates
│   ├── summary.json            # Machine-readable evaluation summary
│   └── comparative_analysis.md # Report-ready Section 5.10 text
├── plots/                      # 300 DPI publication-quality figures
├── generate_dataset.py         # Parametric CadQuery synthetic dataset generator
├── run_benchmark.py            # Primary benchmark execution harness
├── run_ablation.py             # Ablation experiment runner
├── run_test_suites.py          # Multi-suite automated test validator
├── compare_published.py        # Literature compiler and metric aligner
├── generate_report.py          # High-resolution chart generator
└── README.md                   # This documentation
```

---

## 2. Benchmark Dataset Specification

The benchmark dataset consists of **32 distinct mechanical components** synthesized using CadQuery and OpenCASCADE (`cq_gears` involute models, revolved/extruded solids, compound assemblies) with 100% verified B-Rep manifold validity:

1. **Spur Gears (4 items)**: Varied teeth $z \in [16, 24, 36, 44]$, module $m \in [1.0, 1.5, 2.0]$, keyways (DIN 6885), and hubs.
2. **Helical Gears (4 items)**: Varied helix angles $\beta \in [15^\circ, -20^\circ, 25^\circ, -15^\circ]$, left/right hand twist.
3. **Flanges (4 items)**: 4, 6, 8, and 12-bolt industrial patterns on standard pitch circles with central through-bores and raised bosses.
4. **Stepped Shafts (4 items)**: Multi-diameter precision journals (2, 3, and 4 stages), snap-ring retention grooves, and keyways.
5. **Bearings (4 items)**: Deep groove ball bearings (6000, 6202, 6204, 6306 series envelopes) with inner/outer races and rolling elements.
6. **Mechanical Brackets (4 items)**: L-brackets, rib-stiffened brackets, clevis U-brackets, and slotted mounting brackets.
7. **Plates with Holes (4 items)**: Rectangular, triangular, circular indexing disc, and multi-hole fixture plates.
8. **Mechanical Housings (4 items)**: Pillow block bearing housings, flanged cylindrical housings, split gear enclosures, and dual-strut shaft supports.

---

## 3. Evaluation Metrics and Formulations

### Geometric Metrics
- **Bidirectional Chamfer Distance (mm)**: Uniform surface sampling with $N = 10,000$ points on triangle meshes via `cKDTree`:
  $$CD(P, Q) = \frac{1}{2}\left(\frac{1}{|P|} \sum_{p \in P} \min_{q \in Q} \|p - q\|_2 + \frac{1}{|Q|} \sum_{q \in Q} \min_{p \in P} \|q - p\|_2\right)$$
- **Hausdorff Distance (mm)**: Classical maximum distance $HD_{max} = \max(\max_{p \in P} \min_{q \in Q} \|p-q\|_2, \max_{q \in Q} \min_{p \in P} \|q-p\|_2)$ and Mean Modified HD.
- **Volumetric IoU (%)**: 3D voxelization on a shared spatial grid ($64^3$ resolution):
  $$\text{IoU} = \frac{|V_{GT} \cap V_{pred}|}{|V_{GT} \cup V_{pred}|} \times 100\%$$
- **B-Rep Manifold Validity**: Validated using OpenCASCADE kernel `OCP.BRepCheck.BRepCheck_Analyzer`.

### Dimensional & Feature Metrics
- **Dimensional MAE (mm)**: Mean absolute deviation across key functional dimensions (outer diameter, bore, thickness/height, length).
- **Dimensional RMSE (mm)** & **MAPE (%)**: Root mean square error and mean absolute percentage error.
- **Feature Accuracy (%)**: Exact and relative match rates for tooth count ($z$), bolt/hole count ($n$), and keyway detection.

---

## 4. How to Reproduce

Execute commands from the repository root inside `.venv`:

```bash
# 1. Generate 32-component CAD dataset, STEP/STL exports, and multi-view renders
.venv/Scripts/python.exe benchmarks/generate_dataset.py

# 2. Run end-to-end benchmark evaluation
.venv/Scripts/python.exe benchmarks/run_benchmark.py

# 3. Execute 7-stage architectural ablation study
.venv/Scripts/python.exe benchmarks/run_ablation.py

# 4. Generate comparative literature analysis
.venv/Scripts/python.exe benchmarks/compare_published.py

# 5. Run full automated test suites
.venv/Scripts/python.exe benchmarks/run_test_suites.py

# 6. Render 300 DPI publication plots and compile Section 5.10 report
.venv/Scripts/python.exe benchmarks/generate_report.py
```

---

## 5. Execution Environment & Audit Trail
- **OS**: Windows 11 (build 26100)
- **CPU**: 13th Gen Intel Core i7-13620H
- **GPU**: NVIDIA GeForce RTX 4050 Laptop GPU (6141 MB VRAM), Driver 592.82, CUDA 13.1
- **Python**: 3.12.5 with CadQuery 2.8.0, OpenCASCADE 7.9.3, VTK 9.6.2, SciPy 1.18.1, OpenCV 5.1.0
- **Random Seeds**: 42 (mesh point sampling), 1337 (ablation simulations)
