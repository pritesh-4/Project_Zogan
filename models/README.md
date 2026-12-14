# 🐘 Project Zogan — Models Directory & Changelog

This directory manages trained, fine-tuned, and deployed model checkpoints for Project Zogan.

```text
models/
├── README.md              # Model changelog, specifications, and deployment guide
├── yolo26n.pt             # Pretrained baseline weights
└── elephant_v2/
    ├── best.pt            # Default model
    └── README.md          # Metrics and limits
```

---

## 📋 Model Changelog & Specifications

### `elephant_v2` (default)

4-class YOLO26n trained on African Wildlife. Metrics and limits: [elephant_v2/README.md](elephant_v2/README.md).

### `yolo26n.pt` (Baseline Fallback Model)

* **Model Name**: Pretrained YOLO26n (COCO)
* **Target Class**: Elephant (COCO class ID 20)
* **Intended Use**: Baseline benchmarking and fallback verification.

---

## 🔄 How to Switch Models in `scripts/run_camera.py`

### Option A: Configuration Flag (Code)
In [`config/settings.py`](file:///c:/Users/HP/Documents/c_programm/Projects/Elephant_detector/config/settings.py):
```python
# Set True for custom fine-tuned model (default)
USE_CUSTOM_MODEL = True

# Set False to fall back to general COCO pretrained model
USE_CUSTOM_MODEL = False
```

### Option B: Command-Line Flag (CLI)
```powershell
# Run with custom model (default)
python scripts/run_camera.py

# Force fallback to pretrained model
python scripts/run_camera.py --pretrained

# Explicit weights path
python scripts/run_camera.py --model models/elephant_v2/best.pt
```

---

## 💾 Model Weights & Git Best Practices

* Model weights (`.pt` files) are binary PyTorch archives (~5.3 MB for YOLO nano models).
* For larger models or frequent checkpoints, track via Git LFS:
  ```powershell
  git lfs track "*.pt"
  ```
* Checkpoints in `runs/detect/` should be treated as training artifacts, while release models are curated into `models/<name>/best.pt`.
