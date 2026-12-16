# elephant_v3 (candidate, not active)

Elephant-only YOLO26n trained in Colab, 2026-12-15. Kept for comparison and as
the base for the next retrain; `elephant_v2` stays the active model.

License: trained with Ultralytics, so these weights are AGPL-3.0 (see [NOTICE](../../NOTICE)).

## Files

| File | What |
|---|---|
| `best.pt` | Weights, classes `{0: elephant}` |
| `training_results.csv` | Per-epoch training log (60 epochs, best validation at epoch 55) |
| `test_metrics.json` | Ultralytics test-split metrics |
| `train_data.yaml` | The data.yaml used in Colab (path `/content/zogan_workspace/processed/zogan_elephant_v1`); a record only, not usable locally |

## Training

Base `yolo26n.pt`, 60 epochs, 640 px, batch 8, AdamW, lr0 0.002, seed 42, about 30 minutes on a Colab GPU.

Data: the [NESTLER Wild Animal Recognition Video Dataset](https://zenodo.org/records/17036940)
(doi:10.5281/zenodo.17036940, CC BY 4.0, published 2025-09-02 by the EU-funded NESTLER project).
It holds video and annotated frames of African wild animals, including elephants, from Ugandan
national parks. CC BY 4.0 allows commercial use; credit "NESTLER project, Zenodo
doi:10.5281/zenodo.17036940" when redistributing data or describing the model.

Part used: `Elephants-Gorillas-Kobs_Detection_Dataset.zip` (extracted video frames with
bounding boxes), elephant boxes only. Still unconfirmed: whether gorilla and kob frames were
kept as background or dropped, and whether other data was mixed in. The test split has 104
elephant boxes, the same as the African Wildlife test set (CC BY 4.0), which suggests it was. The dataset was built outside `zogan build-dataset`, so
there is no manifest or split-by-video check. All elephants are African: no Asian elephants.

Test split: precision 0.95, recall 0.86, mAP50 0.96, mAP50-95 0.75 (about 104 boxes).

## Comparison with elephant_v2 (confidence 0.70, 2026-12-15)

| Test (not training data for v2) | elephant_v2 | elephant_v3 |
|---|---|---|
| African Wildlife test: elephants found (of 104) | 91 | 83 |
| Same set: false elephants on 156 buffalo/rhino/zebra images | 0 | 0 |
| 3 Asian elephant videos (Wikimedia Commons): frames with a detection | 98–100% | 77–99% |
| 3 cattle/village videos (Wikimedia Commons): frames with a false elephant | 38–93% | 6–56% |

v3 gives far fewer cattle false alarms but misses more elephants, worst on low-resolution
close-ups. It fails the promotion rule (must win every test), so it is not the default. `zogan promote --candidate
models/elephant_v3/best.pt --test <african-wildlife data.yaml>` (2026-12-16) agrees: 83 vs 91 elephants found,
1 vs 0 false boxes.
Small test (one photo set, six short videos, frame-level only): treat as a trend.

## Next

Retrain on a dataset built with `zogan build-dataset` from `datasets/specs/zogan_v2.yaml`
plus the video frames, so cattle and people are background negatives and every source has
a license. Then rerun this comparison.
