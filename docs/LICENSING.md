# Licensing

- **Code:** [Apache License 2.0](../LICENSE). See [NOTICE](../NOTICE).
- **Ultralytics YOLO (AGPL-3.0):** the current detector backend and training tools use [Ultralytics](https://github.com/ultralytics/ultralytics), which is AGPL-3.0, and Ultralytics treats models trained with it (including `elephant_v2`) as AGPL-3.0 too. A deployment using that backend must meet AGPL-3.0 or hold an Ultralytics license. An Apache-2.0 backend is planned ([roadmap Track A](ROADMAP.md)).
- **Weights in this repository (AGPL-3.0):** `models/yolo26n.pt` (Ultralytics' pretrained model, unchanged), `models/elephant_v2` and `models/elephant_v3`.
- **Data (CC BY 4.0):** `elephant_v2` was trained on the [African Wildlife](https://www.kaggle.com/datasets/biancaferreira/african-wildlife) dataset by Bianca Ferreira, as adapted by Ultralytics; the test photo `tests/fixtures/elephant.jpg` comes from it. `elephant_v3` was trained on the [NESTLER Wild Animal Recognition Video Dataset](https://doi.org/10.5281/zenodo.17036940) (NESTLER project). Every dataset source records its license in `datasets/specs/`.
- Built with [PyTorch](https://pytorch.org/), [OpenCV](https://opencv.org/) and [ByteTrack](https://github.com/ifzhang/ByteTrack).

## What this means for v1.0

**Decided 2026-12-21:** v1.0 ships with the Ultralytics backend and `elephant_v2` as the default detector, and
`models/yolo26n.pt` as the person model that blurs people ([PRIVACY.md](PRIVACY.md)). No Apache-2.0 model has been
trained on the project's dataset yet, so none could pass `zogan promote`, and an untested default would be worse
than a licensed one.

In practice, as we understand it (this is not legal advice):

- Running Zogan unchanged, its source is already public under its licenses.
- If you **change** Zogan and let others use it over a network, AGPL-3.0 asks you to offer them your changed
  source. Publishing your fork on GitHub does this.
- If neither suits your organisation, use the Apache-2.0 path below, or buy an Ultralytics license.

**The Apache-2.0 path, available now:** train an RF-DETR model (`zogan train-rfdetr`, Colab notebook step 10), which
exports `.onnx` + `classes.txt`. `zogan run --model path/to/model.onnx` then runs it with ONNX Runtime, with no
Ultralytics involved. For blurring, set `PRIVACY_PERSON_MODEL` to an RF-DETR COCO export (it has a `person` class).
It becomes the default only when `zogan promote` shows it beats `elephant_v2` on every test slice
([models/README.md](../models/README.md)).
