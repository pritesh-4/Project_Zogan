# 🐘 Project Zogan — Models Directory & Changelog

This directory manages trained, fine-tuned, and deployed model checkpoints for Project Zogan.

```text
models/
├── README.md              # Model changelog, specifications, and deployment guide
├── yolo26n.pt             # Pretrained baseline weights (COCO)
├── elephant_v2/           # ACTIVE model
│   ├── best.pt
│   └── README.md          # Metrics and limits
└── elephant_v3/           # Candidate (elephant-only), not active
    ├── best.pt
    ├── README.md          # Training details and comparison with v2
    ├── training_results.csv
    ├── test_metrics.json
    └── train_data.yaml    # Colab training config, record only
```

The active model is set by `CUSTOM_MODEL_PATH` in `src/zogan/config/settings.py` (currently `models/elephant_v2/best.pt`).
A candidate becomes active only if it beats the active model on every comparison test. `zogan promote` checks this:
on every test slice the candidate must find at least as many elephants and give no more false boxes (confidence
0.70, IoU 0.5, as in the model cards), and be better on at least one. A trade-off, such as fewer false alarms but
more missed elephants, fails; that is a decision for a person.

```bash
zogan promote --candidate models/elephant_vN/best.pt --test path/to/data.yaml --test path/to/negatives.yaml
zogan promote --candidate runs/detect/zogan_v3/weights/best.pt --dataset datasets/built/zogan_v3 --apply
```

`--dataset` adds every slice of a `zogan build-dataset` dataset (all, plus one per domain). `--apply` writes a passing
candidate's path and pin to `config/device.yaml`; for the repo default, copy the two printed lines into `settings.py`.

The active weights are pinned by `CUSTOM_MODEL_SHA256` (SHA-256 of `elephant_v2/best.pt`). If the file at
`CUSTOM_MODEL_PATH` changes, startup prints a warning and the detector stays DEGRADED in health reports; it still
runs, because a field device with an unverified detector is better than one with none. Every alert records the
model that produced it (name and first 12 hex characters of the hash). `zogan promote` prints both settings; to
compute the hash by hand:

```bash
python -c "from zogan.ai.model_manager import file_sha256; print(file_sha256('models/elephant_vN/best.pt'))"
```

All weights here were trained with Ultralytics and are AGPL-3.0, unlike the repo's Apache-2.0 code (see [NOTICE](../NOTICE)).

---

## 📋 Model Changelog & Specifications

### `elephant_v3` (candidate)

Elephant-only YOLO26n, 2026-12-15. Fewer cattle false alarms than v2 but lower elephant recall; not promoted.
Details and comparison: [elephant_v3/README.md](elephant_v3/README.md).

### `elephant_v2` (active)

4-class YOLO26n trained on African Wildlife. Metrics and limits: [elephant_v2/README.md](elephant_v2/README.md).

### `yolo26n.pt` (Baseline Fallback Model)

* **Model Name**: Pretrained YOLO26n (COCO)
* **Target Class**: Elephant (COCO class ID 20)
* **Intended Use**: Baseline benchmarking and fallback verification.

---

## 🔄 How to Switch Models

### Option A: Configuration (Code or Device File)
In [`settings.py`](../src/zogan/config/settings.py), or per device in `config/device.yaml`:
```python
# Active custom model
CUSTOM_MODEL_PATH = "models/elephant_v2/best.pt"

# Set False to fall back to the general COCO pretrained model
USE_CUSTOM_MODEL = False
```

### Option B: Command-Line Flag (CLI)
```powershell
# Run with the active custom model (default)
zogan run

# Try the candidate without changing config
zogan run --model models/elephant_v3/best.pt

# Force fallback to pretrained model
zogan run --pretrained
```

---

## 💾 Model Weights & Git Best Practices

* Model weights (`.pt` files) are binary PyTorch archives (~5.3 MB for YOLO nano models).
* For larger models or frequent checkpoints, track via Git LFS:
  ```powershell
  git lfs track "*.pt"
  ```
* Checkpoints in `runs/detect/` should be treated as training artifacts, while release models are curated into `models/<name>/best.pt`.
