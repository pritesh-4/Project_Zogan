# Datasets

Candidate public data for the Zogan detector (one class: elephant; people,
cattle and other animals are kept as unlabeled background images so the model
learns not to fire on them). Licenses and sizes were checked on the source
pages on 2026-12-14. Spec: `datasets/specs/zogan_v2.yaml`.

| Source | What | Domain | Size | License | Status |
|---|---|---|---|---|---|
| [Ultralytics African Wildlife](https://docs.ultralytics.com/datasets/detect/african-wildlife) | 1,463 photos: elephant, buffalo, rhino, zebra | day | ~100 MB | CC BY 4.0 | ready (YOLO) |
| [Open Images V7](https://storage.googleapis.com/openimages/web/factsfigures_v7.html) | Human-drawn boxes; take Elephant, Person, Cattle | day | choose with `max_samples` | CC BY 4.0 annotations, CC BY 2.0 images | ready (FiftyOne YOLO export) |
| [NESTLER Wild Animal Recognition Video](https://zenodo.org/records/17036940) | Videos + annotated frames of 12 African species incl. elephants (Uganda); `Elephants-Gorillas-Kobs_Detection_Dataset.zip` has boxes | day | 812 MB detection set, 127 MB elephant videos | CC BY 4.0 | detection set used for elephant_v3; needs a spec entry with a `group_regex` so each video stays in one split |
| [BIRDSAI](https://lila.science/datasets/conservationdrones/) | 48 real aerial thermal night videos, ~62k frames, elephants + humans | thermal | 2.1 GB train + 1.6 GB test | CDLA-Permissive | needs MOT CSV → YOLO converter |
| [Snapshot Serengeti](https://lila.science/datasets/snapshot-serengeti/) | Camera traps, ~150k boxes on ~78k images | day + night IR | download boxed subset only | CDLA-Permissive | needs COCO-CT → YOLO converter |
| [WCS Camera Traps](https://lila.science/datasets/wcscameratraps) | Camera traps in 12 countries, ~375k boxes | day + night IR | download boxed subset only | CDLA-Permissive | needs COCO-CT → YOLO converter |

Gaps no public set fills well: **ground-level thermal** footage, **Asian
elephants** at forest edges, and **people and cattle at night**. LILA removes
human images for privacy. Your own footage is the only real fix for these
gaps, and it also matches your cameras.

Every source above allows commercial use. Avoid CC BY-NC sources (many Roboflow
and Kaggle sets) unless the project stays non-commercial for good.

## Download (in Colab, onto Drive)

```python
SRC = "/content/drive/MyDrive/zogan/sources"

# 1. African Wildlife (YOLO, ready as is)
!wget -q https://github.com/ultralytics/assets/releases/download/v0.0.0/african-wildlife.zip
!unzip -q african-wildlife.zip -d {SRC}/african-wildlife

# 2. Open Images V7 subset → YOLO
!pip install -q fiftyone
import fiftyone as fo, fiftyone.zoo as foz
CLASSES = ["Elephant", "Person", "Cattle"]
# Person and Cattle images become background negatives; their boxes (and Open Images'
# Man/Boy/.../Bull) are dropped automatically by build_dataset.py.
EXPORT = CLASSES + ["Man", "Woman", "Boy", "Girl", "Bull"]
for split in ["train", "validation"]:
    merged = fo.Dataset()
    for cls in CLASSES:  # one class at a time, or Person crowds out the elephants
        ds = foz.load_zoo_dataset("open-images-v7", split=split, label_types=["detections"],
                                  classes=[cls], max_samples=3000, shuffle=True, seed=0,
                                  dataset_name=f"oi-{split}-{cls}", drop_existing_dataset=True)
        merged.merge_samples(ds)
    field = next(iter(merged.get_field_schema(embedded_doc_type=fo.Detections)))
    print(split, len(merged), "images")
    merged.export(export_dir=f"{SRC}/open-images-v7", dataset_type=fo.types.YOLOv5Dataset,
                  label_field=field, classes=EXPORT, split=split)
```

`build_dataset.py` re-splits everything by its own hash, so the source's
train/validation folders only matter for download. Check that a few labels
look right before building: open some images in CVAT or run `src/zogan/ai/validate_dataset.py`.

Open Images caveat: boxes cover only the classes verified present in each
image. An image fetched for "Person" or "Cattle" may contain an unboxed
elephant, and that teaches the model to ignore elephants. Rare, but spot-check
the background images, or run `src/zogan/ai/data/autolabel.py` with a COCO model and
review any elephant it finds.

## Field data from your own cameras

Two folders on a running device become dataset sources (each needs a `license` line in the spec, e.g. "own
footage, consent recorded"):

- `logs/uncertain/` (`UNCERTAIN_FRAMES_ENABLED`): frames where the model saw a possible elephant below the alert
  threshold. `labels/` holds the model's guesses: open the folder in CVAT or Label Studio (YOLO format), fix the
  real elephants, and delete the box of every look-alike while keeping its empty label file (a background image).
  Never train on the folder unreviewed: by definition the model was unsure about every box in it.
- `zogan review export --out ...`: frames of alerts marked as false alarms, as background negatives.

Both write a `manifest.csv` whose `group` keeps one camera-day (or one clip) inside one split.
