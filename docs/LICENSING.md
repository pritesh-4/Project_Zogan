# Licensing

- **Code:** [Apache License 2.0](../LICENSE). See [NOTICE](../NOTICE).
- **Ultralytics YOLO (AGPL-3.0):** the current detector backend and training tools use [Ultralytics](https://github.com/ultralytics/ultralytics), which is AGPL-3.0, and Ultralytics treats models trained with it (including `elephant_v2`) as AGPL-3.0 too. A deployment using that backend must meet AGPL-3.0 or hold an Ultralytics license. An Apache-2.0 backend is planned ([roadmap Track A](ROADMAP.md)).
- **Data:** `elephant_v2` was trained on the Ultralytics African Wildlife dataset (CC-BY-4.0). Every dataset source records its license in `datasets/specs/`.
- Built with [PyTorch](https://pytorch.org/), [OpenCV](https://opencv.org/) and [ByteTrack](https://github.com/ifzhang/ByteTrack).
