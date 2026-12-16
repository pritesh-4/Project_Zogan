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

The newer tools (`zogan weather-benchmark`, `zogan promote`, 2026-12-16) count the African Wildlife test split as
216 images with 104 elephants and find 91 of them with 0 false boxes; the row above came from an earlier count.

## Weather robustness (synthetic)

`zogan weather-benchmark` on the African Wildlife test split (216 images, 104 elephants), 2026-12-16. Each image
was corrupted with `src/zogan/ai/weather.py` at five strengths. Clean: 91/104 elephants (87.5 %), 0 false boxes.
Cells: elephants found, false elephant boxes per 100 images.

| Condition | Severity 1 | Severity 2 | Severity 3 | Severity 4 | Severity 5 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| defocus | 84.6% / 0.0 | 74.0% / 2.8 | 63.5% / 7.4 | 47.1% / 8.8 | 28.8% / 8.8 |
| fog | 86.5% / 0.0 | 83.7% / 0.5 | 80.8% / 0.5 | 81.7% / 0.0 | 77.9% / 0.5 |
| glare | 88.5% / 0.0 | 85.6% / 0.5 | 84.6% / 0.5 | 86.5% / 0.5 | 85.6% / 0.0 |
| haze_dust | 83.7% / 0.0 | 82.7% / 0.5 | 84.6% / 1.4 | 83.7% / 0.9 | 71.2% / 1.4 |
| jpeg | 86.5% / 0.5 | 83.7% / 1.4 | 59.6% / 0.9 | 36.5% / 2.8 | 13.5% / 4.6 |
| lens_dirt | 86.5% / 0.0 | 85.6% / 0.0 | 80.8% / 0.9 | 75.0% / 1.4 | 75.0% / 1.9 |
| lens_drops | 87.5% / 0.0 | 88.5% / 0.5 | 85.6% / 0.0 | 83.7% / 0.5 | 77.9% / 0.9 |
| low_light | 82.7% / 0.0 | 70.2% / 0.9 | 51.0% / 2.3 | 31.7% / 5.1 | 14.4% / 12.5 |
| motion_blur | 79.8% / 0.0 | 62.5% / 0.9 | 48.1% / 2.3 | 33.7% / 1.9 | 18.3% / 3.7 |
| rain | 83.7% / 0.0 | 82.7% / 0.9 | 66.3% / 2.3 | 26.9% / 2.8 | 6.7% / 3.7 |
| snow | 84.6% / 0.5 | 76.0% / 1.4 | 61.5% / 0.5 | 34.6% / 0.5 | 22.1% / 0.0 |

- Holds up: fog, dust, glare, water drops and a dirty lens cost at most 16 points, even at strength 5.
- Breaks down: darkness, motion blur, heavy rain, snow and heavy compression. Darkness also brings false boxes
  (12.5 per 100 images at strength 5).
- The camera visibility monitor's DARK and BLUR thresholds were set from this run (the levels at which 20 % / 50 %
  of the clean recall is lost). Heavy rain, snow and compression barely move contrast or sharpness (rain streaks
  even raise sharpness), so the monitor can report a clear view while the detector misses most elephants.
- The corruptions are synthetic and the photos are African savanna. Field footage of real monsoon rain, dust and
  night at the deployment site decides.
