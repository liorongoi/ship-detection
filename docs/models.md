# Models

All three detectors come from [rslearn_projects](https://github.com/allenai/rslearn_projects)
(commit `dc6b524`, Apache-2.0). Each is a Swin V2 Base network with a feature pyramid and a
Faster R-CNN head. The weights are converted once with `python -m shipdet_worker.convert`, and
loaded only if their checksum matches the one in `worker/shipdet_worker/detectors.py`.

| | Sentinel-1 | Sentinel-2 | Landsat 8/9 |
|---|---|---|---|
| Product | IW GRD | Level-1C | Level-1 |
| Bands | VV, VH, and the same from an image 30 to 90 days older | B04 B03 B02 B05 B06 B07 B08 B11 B12 | B2 to B8, then a second look |
| Pixel | 10 m | 10 m | 15 m |
| Scaling | amplitude / 250, limited to 0–4 | first three / 3000, others / 8160, limited to 0–1 | 5000–17000 to 0–255, whole numbers, / 255 |
| Cut-off | 0.7 | 0.8 | 0.7, then 0.85 in the second look |

Tiles are 512 pixels. Ours overlap by 64 pixels; the published pipeline uses 51. Detections
within 10 pixels of a better one are dropped.

## What has been checked

`tools/compare_with_reference.py` runs our networks beside the published code. The outputs were
equal to the last digit on made-up Sentinel-1 and Sentinel-2 tiles, on two real Landsat tiles and
in the Landsat second look.

Whole Sentinel-2 images, against the ships Ai2 published for them. "Same" is within 100 m.

| Image | Published | Ours | Same |
|---|---|---|---|
| S2B 2020-05-16 T39PUR | 64 | 69 | 60 |

Published lists are themselves model output, not ground truth. This table shows that the pipeline
behaves like the original, not how many ships it finds.

Not checked yet: a whole real Sentinel-1 image, and a whole real Landsat image.
