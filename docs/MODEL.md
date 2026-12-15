# The model and how to improve it

The default detector is **`elephant_v2`** (`models/elephant_v2/best.pt`), a YOLO26n trained on the Ultralytics African Wildlife dataset; it alerts on elephants only. Details and metrics: [models/elephant_v2/README.md](../models/elephant_v2/README.md). Fallback: COCO-pretrained `models/yolo26n.pt`.

The weights are pinned by hash (`CUSTOM_MODEL_SHA256`); a changed file is reported at startup. Every alert records which model produced it.

**Improving it.** The training workflow builds datasets from video (split by video so tests stay honest), pre-labels them, trains in Colab and evaluates per domain (day, night IR, thermal):

```bash
zogan extract-frames ...    # video → de-duplicated frames
zogan autolabel ...         # pre-labels to correct in CVAT / Label Studio
zogan build-dataset datasets/specs/example.yaml
zogan train --data datasets/zogan_v2/data.yaml --name zogan_v2
zogan evaluate --weights runs/detect/zogan_v2/weights/best.pt --dataset datasets/zogan_v2
```

Reviewed false alarms (from the Telegram buttons or `zogan review`) can be exported as background images for the next retrain. See [docs/DATASETS.md](DATASETS.md) and `notebooks/train_colab.ipynb`. No training data is stored in git.
