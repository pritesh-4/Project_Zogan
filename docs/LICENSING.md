# Licensing

- **Code:** [Apache License 2.0](../LICENSE). See [NOTICE](../NOTICE).
- **Ultralytics YOLO (AGPL-3.0):** the current detector backend and training tools use [Ultralytics](https://github.com/ultralytics/ultralytics), which is AGPL-3.0, and Ultralytics treats models trained with it (including `elephant_v2`) as AGPL-3.0 too. A deployment using that backend must meet AGPL-3.0 or hold an Ultralytics license. An Apache-2.0 backend is planned ([roadmap Track A](ROADMAP.md)).
- **Weights in this repository (AGPL-3.0):** `models/yolo26n.pt` (Ultralytics' pretrained model, unchanged), `models/elephant_v2` and `models/elephant_v3`.
- **Data (CC BY 4.0):** `elephant_v2` was trained on the [African Wildlife](https://www.kaggle.com/datasets/biancaferreira/african-wildlife) dataset by Bianca Ferreira, as adapted by Ultralytics; the test photo `tests/fixtures/elephant.jpg` comes from it. `elephant_v3` was trained on the [NESTLER Wild Animal Recognition Video Dataset](https://doi.org/10.5281/zenodo.17036940) (NESTLER project). Every dataset source records its license in `datasets/specs/`.
- Built with [PyTorch](https://pytorch.org/), [OpenCV](https://opencv.org/) and [ByteTrack](https://github.com/ifzhang/ByteTrack).
