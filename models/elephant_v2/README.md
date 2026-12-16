# elephant_v2 (default model)

YOLO26n trained in Colab on the full Ultralytics African Wildlife dataset (CC BY 4.0; original dataset by Bianca Ferreira), 2026-12-14.

License: trained with Ultralytics (AGPL-3.0), which Ultralytics treats as covering trained weights, so these weights are not covered by the repo's Apache-2.0 license. See [NOTICE](../../NOTICE).

- Classes: 0 buffalo, 1 elephant, 2 rhino, 3 zebra. Only `elephant` raises alerts; the others are just drawn.
- Training: 50 epochs, 640 px, batch 8, base `yolo26n.pt`.
- Validation (all 4 classes): precision 0.97, recall 0.89, mAP50 0.96, mAP50-95 0.80.

`elephant_v1` was removed after this comparison; it is in git history before this change.

## Elephants found at the live threshold (confidence 0.70, IoU 0.5)

| Images not used to train either model | elephant_v1 | elephant_v2 |
| :--- | :--- | :--- |
| African Wildlife test (210 images, 96 elephants) | 46, 12 false boxes | 83, 0 false boxes |
| `datasets/elephant` test (71 images, 95 elephants) | 47, 0 false boxes | 86, 0 false boxes |
| Open Images sample (21 images, 13 elephants) | 4, 6 false boxes | 10, 5 false boxes |

The first two sets come from the same source as the training data, and the third is very small.
Not tested on night, thermal, Asian elephant or field camera footage. No person or cattle classes.
