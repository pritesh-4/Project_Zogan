"""
Train an Apache-2.0 RF-DETR detector on a dataset built by build_dataset.py, then export it for `zogan run`.

rfdetr reads the dataset as it is (Ultralytics layout: data.yaml, images/<split>, labels/<split>). The output
folder gets the ONNX model plus classes.txt (from data.yaml's names, in class-id order), which is all the ONNX
backend in src/zogan/ai/detector.py needs. Compare it with the active model before switching:

    zogan train-rfdetr --data /content/datasets/zogan_v2 --out models/elephant_rfdetr_v1
    zogan promote --candidate models/elephant_rfdetr_v1/rfdetr-nano.onnx --dataset /content/datasets/zogan_v2

Needs `pip install -e ".[rfdetr]"` (rfdetr and torch; a GPU, e.g. Colab, for real training).
"""

import argparse
import sys
from pathlib import Path

import yaml

SIZES = ("nano", "small", "medium")  # the Apache-2.0 RF-DETR sizes


def class_names(dataset: Path) -> list:
    """data.yaml names as a list in class-id order (YOLO allows a list or an {id: name} map)."""
    names = yaml.safe_load((dataset / "data.yaml").read_text(encoding="utf-8"))["names"]
    return [names[i] for i in sorted(names)] if isinstance(names, dict) else list(names)


def best_checkpoint(run_dir: Path) -> Path:
    for name in ("checkpoint_best_ema.pth", "checkpoint_best_regular.pth", "checkpoint_best_total.pth"):
        if (run_dir / name).is_file():
            return run_dir / name
    raise FileNotFoundError(f"No checkpoint_best_*.pth in {run_dir}")


def train(dataset: Path, out: Path, size: str, epochs: int, batch_size: int, grad_accum: int, resume=None) -> Path:
    """Trains, exports ONNX into `out` with classes.txt, and returns the ONNX path."""
    import rfdetr

    names = class_names(dataset)  # fail on a bad dataset before loading torch models
    model_cls = getattr(rfdetr, f"RFDETR{size.capitalize()}")
    run_dir = out / "run"
    model_cls().train(
        dataset_dir=str(dataset),
        output_dir=str(run_dir),
        epochs=epochs,
        batch_size=batch_size,
        grad_accum_steps=grad_accum,
        resume=resume,
    )
    rfdetr.RFDETR.from_checkpoint(str(best_checkpoint(run_dir))).export(output_dir=str(out))
    onnx = max(out.glob("*.onnx"), key=lambda p: p.stat().st_mtime)
    (out / "classes.txt").write_text("\n".join(names) + "\n", encoding="utf-8")
    return onnx


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Train an RF-DETR detector (Apache-2.0) and export it to ONNX.")
    parser.add_argument("--data", type=Path, required=True, help="Dataset folder built by build_dataset.py")
    parser.add_argument("--out", type=Path, required=True, help="Output folder, e.g. models/elephant_rfdetr_v1")
    parser.add_argument("--size", choices=SIZES, default="nano")
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--grad-accum", type=int, default=2, help="Effective batch = batch x grad-accum")
    parser.add_argument("--resume", default=None, help="Checkpoint to resume from, e.g. <out>/run/last.ckpt")
    args = parser.parse_args(argv)

    if not (args.data / "data.yaml").is_file():
        parser.error(f"No data.yaml in {args.data}: build it with `zogan build-dataset`")
    onnx = train(args.data, args.out, args.size, args.epochs, args.batch, args.grad_accum, args.resume)
    print(f"\nExported {onnx}\nCompare before using it:\n  zogan promote --candidate {onnx} --dataset {args.data}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
