# The models of the ship plug-in

Measured with Navalytics up to 0.12.0, whose code for ships is now in `plugins/ships`. Files without a
folder, such as `wakes.py`, are in `plugins/ships/shipfinder`.

The plug-in was compared with Navalytics 0.12.0 on whole jobs on the processor, in December 2026. Every
find was the same, with its place, score, size, course, movement, wake, reason and warnings:

| Image | Part | Finds, before the lowest score |
|---|---|---|
| Sentinel-2, 13 December 2024, Gulf of Oman | all | 199 |
| Landsat 8, 15 December 2021, Strait of Hormuz | all | 793 |
| Sentinel-1, 15 December 2024, with one of 22 September | 90 by 90 km off Fujairah | 318 |

All three detectors come from [rslearn_projects](https://github.com/allenai/rslearn_projects)
(commit `dc6b524`, Apache-2.0). Each is a Swin V2 Base network with a feature pyramid and a
Faster R-CNN head. The weights are converted once with `tools/convert_model.py`, and
loaded only if their checksum matches the one in `plugins/ships/shipfinder/descriptions.py`.

| | Sentinel-1 | Sentinel-2 | Landsat 8/9 |
|---|---|---|---|
| Product | IW GRD | Level-1C | Level-1 |
| Bands | VV, VH, and the same from an image 30 to 90 days older | B04 B03 B02 B05 B06 B07 B08 B11 B12 | B2 to B8, then a second look |
| Pixel | 10 m | 10 m | 15 m |
| Scaling | amplitude / 250, limited to 0–4 | first three / 3000, others / 8160, limited to 0–1 | 5000–17000 to 0–255, whole numbers, / 255 |
| Cut-off | 0.7 | 0.8 | 0.7, then 0.85 in the second look for scores up to 0.9 |

Tiles are 512 pixels. Ours overlap by 64 pixels; the published pipeline uses 51. Detections
within 10 pixels of a better one are dropped.

## Getting the weights

`python tools/get_models.py` does all of this, and puts them in `plugins/ships/models`. By hand, add `--kind classifier` to the
conversion of the Landsat second look and `--kind describer` for the last two.

| Published checkpoint | Converted file | MD5 of the checkpoint |
|---|---|---|
| [Sentinel-1, 1.3 GB](https://storage.googleapis.com/ai2-rslearn-projects-data/projects/20261103_static_labels/data_20261103c3_model_20261107_satlaspretrain_unfreeze4_13_1hist_randhist/best.ckpt) | `skylight-s1.safetensors` | `kT+WC3umOG1t+d9mHMixEg==` |
| [Sentinel-2, 1.2 GB](https://storage.googleapis.com/ai2-rslearn-projects-data/projects/sentinel2_vessels/data_20250213_02_all_bands/best.ckpt) | `skylight-s2.safetensors` | `Wa4FXPhhGbr96wm9N+lQsA==` |
| [Landsat, 1.2 GB](https://storage.googleapis.com/ai2-rslearn-projects-data/landsat_vessels/detector/best.ckpt) | `skylight-landsat.safetensors` | `jkQm0nKv+ZSp+vstevdh9Q==` |
| [Landsat second look, 1.0 GB](https://storage.googleapis.com/ai2-rslearn-projects-data/projects/rslearn-landsat-recheck/phase123_20240919_01_copy/best.ckpt) | `skylight-landsat-check.safetensors` | `wAHg1nKW2ivVgY+BznVLIQ==` |
| [Sentinel-1 description, 1.2 GB](https://storage.googleapis.com/ai2-rslearn-projects-data/projects/2026_09_17_vessel_attribute_l1/sentinel1_l1/best.ckpt) | `skylight-s1-describe.safetensors` | `4Ni3Zg1A/L0NePtaSkqbJQ==` |
| [Sentinel-2 description, 1.1 GB](https://storage.googleapis.com/ai2-rslearn-projects-data/projects/2026_09_17_vessel_attribute_l1_01/sentinel2_l1/best.ckpt) | `skylight-s2-describe.safetensors` | `52U6Yy3VU6JktgBV0NmGIA==` |

Then run `python tools/make_fast_models.py plugins/ships/models`, which makes the weights for fast detection on
a processor.

## What has been checked

`tools/compare_with_reference.py` of Navalytics runs our networks beside the published code. The outputs were
equal to the last digit on made-up Sentinel-1 and Sentinel-2 tiles, on two real Landsat tiles and
in the Landsat second look.

Whole Sentinel-2 images, against the ships Ai2 published for them. "Same" is within 100 m.

| Image | Published | Ours | Same |
|---|---|---|---|
| S2B 2020-05-16 T39PUR | 64 | 69 | 60 |
| S2B 2024-12-21 T39PVS | 72 | 66 | 61 |

Published lists are themselves model output, not ground truth. This table shows that the pipeline
behaves like the original, not how many ships it finds.

Sentinel-1, on 80 areas of 10 by 10 km from 22 images of the Gulf, the Arabian Sea and the Red
Sea, against 400 ships marked by Ai2 (`vessel-detection-sentinels`). A detection within 100 m of a
marked ship is right. Marks were first shifted, by one distance per image, to fit the image.

| | Marked ships found | Detections that are marked ships |
|---|---|---|
| With an earlier image | 74 % | 80 % |
| Without | 86 % | 67 % |
| With an earlier image, repeated spots set aside | 90 % | 79 % |
| Without, repeated spots set aside | 90 % | 63 % |

85 of the 400 marks have something bright at the same spot weeks earlier. In the area with most of
them, nearly every spot is in both images, so these are fixed structures and the detector is right
to skip them. The set-aside rows leave those marks out. This also leaves out any ship that lay
where another ship had been, which the detector can miss. The marks are not complete, and the
detector may have been trained on some of these images, so take these numbers as an indication.

Without an earlier image the detector gets an empty one. Giving it the same image twice finds
only 26 %, because every ship then looks like a fixed object.

On a processor, OpenVINO does the heavy part. On the self-test images it gives the same 47 and 22
ships as PyTorch, within 0.005 pixels and 0.0003 in score.

Where there are Intel graphics, those do the heavy part instead, at the same precision (f32). On one
laptop (Core i7-1255U, Iris Xe) that took 0.48 s a tile in place of 1.97 s, with the same 22 ships.
Every time a model is loaded, the app first compares both on a made-up tile, and stays with the
processor if they differ by more than 0.01 or the driver fails. Half precision (f16) was faster
still, but changed the numbers by up to 0.5, so it is not used.

| Whole Sentinel-2 image on that laptop, 69 ships each time | Time | Peak memory |
|---|---|---|
| PyTorch on the processor | 40 min | 1.9 GB |
| OpenVINO on the processor | 25 min | 2.2 GB |
| OpenVINO on Intel graphics | 12 min | 2.6 GB |

Letting the graphics work on the next tiles while the processor finishes the current ones was
tried: 2 % faster, but 4.5 GB of memory. It was taken out again.

Radar tiles without a single bright spot are skipped. None of the 1142
detections in the 80 areas, with and without an earlier image, was in a skipped tile.

Landsat, on 400 areas of about 8 by 8 km from around the world, set aside by Ai2 for checking, with
1095 marked ships. A detection within 150 m of a marked ship is right.

| | Marked ships found | Detections that are marked ships |
|---|---|---|
| No second look | 83 % | 66 % |
| Second look for every detection, as published in 2024 | 60 % | 73 % |
| **Second look only for scores from 0.7 to 0.9, as in this app** | 78 % | 71 % |

The limit of 0.9 was chosen on these same areas. Split into 150 and 250 areas, it was the better
choice in both parts. Ai2 has since replaced this second look with a model built on OlmoEarth,
which has not been tried here.

## Reading radar images

Bending a Sentinel-1 image to the map takes longer than finding its ships on a graphics card. With a
card, further processes therefore read along (`readers.py`), up to six with the job itself, one core
staying free. Measured on 26 December 2026 on a processor with 4 cores, on an image off Fujairah with
an earlier one, on every eighth row of tiles:

| Processes | Reading a whole image, estimated | Memory |
|---|---|---|
| 1 | 18.8 min | 1.6 GB |
| 4 | 3.4 min | 3.6 GB |

The first of these also filled the disk cache; another measurement gave 12.9 and 4.1 minutes. The tiles
were the same to the last bit, and a job around Fujairah gave the same 71 detections, also after a pause.
Not yet measured with a graphics card. Sentinel-2 gains nothing: its files are unpacked on all cores
anyway. Landsat was not tried.

## Training on reviewed ships

The operator can train a detector further (`learn.py`). Measured on 26 December 2026 with the
Sentinel-2 detector on Ai2's marked areas in the Yellow Sea and the Bohai Sea, 276 areas from 4
days. A detection within 100 m of a mark is right. False ships are counted at the cut-off with which
both versions find as many ships as the published one does at 0.8.

| Learned from | Checked on | Ships found | False, published | False, trained |
|---|---|---|---|---|
| 103 ships | Other parts of the same images, 333 ships | 303 | 181 | 127 |
| Two of the days, each pair in turn | The other two days, 333 ships | 303 | 157 | 107 |
| The same 103 ships | 110 areas in other parts of the world, 221 ships | 184 | 71 | 75 |

So it helps in the sea that it learned from, also on other days, and changes little elsewhere. The
gain differs: from 122 to 76 on two of the days, and only from 35 to 31 on the others, where the
published detector was good already. Training on areas from all over the world gave no gain,
because Ai2 had trained on such areas already.

- Letting only the two networks after the pyramid learn gave no clear gain in that last test. The
  same with the pyramid is what the app does. The backbone was not tried.
- Training moves the scores. At 0.8 a trained version found fewer ships, so each gets a cut-off of
  its own. It is set on the ships that are kept apart, which makes the comparison a little too kind.
- These were complete marks. An operator who does not draw missed ships gives less to learn from.
- The other two detectors, and training on a graphics card, have not been measured. Neither has the
  confidence of a trained version, which still uses the curve of the published one.

## Sentinel-2 marks

152 areas of about 8 by 8 km from around the world, set aside by Ai2 for checking, with 486
marked ships in them. A detection within 100 m of a marked ship is right.

| Only scores above | Marked ships found | Detections that are marked ships |
|---|---|---|
| 0.7 | 97 % | 67 % |
| **0.8, as in this app** | 95 % | 73 % |
| 0.9 | 92 % | 83 % |
| 0.95 | 86 % | 89 % |

The limit stays low because a false ship is declined with one key, while a missed ship is not
seen at all. The operator can raise it for each image.

## Confidence

The detectors' scores are not chances: at a score of 0.9, only about one Sentinel-2 detection in
three is a marked ship. The app therefore shows a confidence, which is meant to be read as "of 100
ships with this number, about so many are ships". It is a smooth curve through the score with two
numbers for each detector, fitted on the marked areas above, for scores above 0.3.

The check: the curve was fitted on four fifths of the areas and tried on the rest, five times.
Each cell holds the mean confidence and the share that really were marked ships.

| | below 20 % | 20 to 40 % | 40 to 60 % | 60 to 80 % | above 80 % |
|---|---|---|---|---|---|
| Sentinel-2, 1004 detections | 5 / 7 | 29 / 27 | 50 / 47 | 71 / 61 | 95 / 96 |
| Sentinel-1 with an earlier image, 417 | 14 / 25 | 32 / 38 | 50 / 60 | 71 / 70 | 89 / 85 |
| Sentinel-1 without, 571 | 9 / 72 | 30 / 43 | 51 / 37 | 72 / 64 | 84 / 89 |
| Landsat, 1693 | 14 / 21 | 28 / 21 | 52 / 49 | 71 / 67 | 88 / 90 |

So a confidence above 60 % is right to within about 10 points. Lower numbers only say "doubtful",
above all for Sentinel-1 without an earlier image. The marks are not complete, and the detectors
may have been trained on some of these images. The areas also hold more ships and more coast than
an average image, and with fewer ships around, a doubtful detection is less often right.

## Sentinel-1 positions near mountains

The map points inside a Sentinel-1 product lie on the terrain, about 20 km apart. The published
pipeline uses them as they are, so a mountain behind the coast also moves the sea in front of it.
Ours first moves every point to sea level (`at_sea_level` in `scenes.py`). Checked on the image of
2024-12-23 off Yemen by matching the coast with the Sentinel-2 image taken two days earlier:

| Stretch of coast | Published way | Ours |
|---|---|---|
| Tile column 9500, row 2400 | 400 m W, 200 m S | 140 m E, 20 m S |
| Tile column 4000, row 3700 | 400 m E, 120 m N | 20 m W, 20 m N |

A straight coast shows a shift across it well and a shift along it poorly. A third stretch did not
change; there the wide sand beach is as dark as the sea in the radar image, so the coast line
itself cannot be compared.

The heights of these points count from the ellipsoid, and a product gives the sea the height 0. The real
sea lies up to 107 m below it or 85 m above it. Since January 2027, the points are moved by that height
too. It comes from the public EGM96 model (`geoid.py`), at every half degree. Between its points that is
within 0.6 m of the model at 99 of 100 places, and within about 2 m everywhere.

Images that were in a library before stay as they were: `image.sea_level` is 0 for them, and their map
picture, their targets, later searches and geo-registration all keep the old place. So nothing that
was reviewed or exported moves, and a registration is not added to a second correction. Such an
image takes the new place only if it is removed and added again.

Checked in January 2027 against a Sentinel-2 map, at the places that geo-registration compares, without
moving the image. "Side" is the median towards the satellite:

| Image off Fujairah | Places | Side before | Side after |
|---|---|---|---|
| Sentinel-1C evening, 19 Oct 2026 | 36, then 34 | 38 m | -4 m |
| Sentinel-1D morning, 16 Oct 2026 | 49, then 52 | 33 m | 5 m |

For the evening image, the error that holds for 90 percent of the 12 check places fell from 57 m to 21 m. That is
what geo-registration reached before, and it now finds nothing more to correct in this image.

## How radar and optical images fit

`align.py` compares the edges of the coast in two images, in squares of 2.56 km, and takes the shift
on which the squares agree. A result counts only if the squares, drawn again by lot, stay within 40 m,
and two halves of them agree as well. Checked on 25 December 2026 off Fujairah, where the settings
were chosen on the pair of 21 and 23 December only. The second image lies this far from the first:

| First | Second | East | North | Doubt |
|---|---|---|---|---|
| Sentinel-2, 13 Dec | Sentinel-2, 23 Dec | 3 m W | 2 m N | 2 m |
| Sentinel-1 morning, 3 Nov | Sentinel-1 morning, 21 Dec | 4 m W | 2 m S | 2 m |
| Sentinel-1 evening, 31 Oct | Sentinel-1 evening, 18 Dec | 3 m W | 1 m S | 2 m |
| Sentinel-2, 13 Dec | Sentinel-1 morning, 3 Nov | 30 m W | 6 m N | 6 m |
| Sentinel-2, 13 Dec | Sentinel-1 morning, 21 Dec | 28 m W | 3 m N | 10 m |
| Sentinel-2, 23 Dec | Sentinel-1 morning, 3 Nov | 29 m W | 3 m N | 6 m |
| Sentinel-2, 23 Dec | Sentinel-1 morning, 21 Dec | 26 m W | 2 m N | 10 m |
| Sentinel-2, 13 Dec | Sentinel-1 evening, 31 Oct | 14 m E | 18 m N | 15 m |
| Sentinel-2, 13 Dec | Sentinel-1 evening, 18 Dec | 36 m E | 18 m N | 17 m |
| Sentinel-2, 23 Dec | Sentinel-1 evening, 18 Dec | 41 m E | 16 m N | 18 m |
| Sentinel-1 morning, 21 Dec | Sentinel-1 evening, 18 Dec | 59 m E | 14 m N | 6 m |

Images of one kind and one pass fit to 4 m. Radar and optical images do not, and radar images of the
morning and evening pass lie on opposite sides. The likely reason is the height of the sea. A Sentinel-1
product places the sea on the ellipsoid, but off Fujairah the sea is 25 m below it (EGM96). With the angle of the radar
there, that moves the morning image by 26 m W and 5 m N, and the evening image by 36 m E and
7 m N, which is what was measured within its doubt. So ships shift like the coast, and the insights
move the radar ships by the measured shift. This table was made before the height of the sea was taken
into account (see above).

## Insights

The limits in `study.py` and `patterns.py` are choices, not measurements. They were tried on made-up
seas with a known answer (`tests/test_insights.py`): two lanes and an anchorage are found with their
place, course and ships a day, and ships that sail anywhere give no lane. A lane needs more ships in one
stream than the same places with courses drawn by lot give.

A ship ties a stream together only if so many of the ships ahead of it and behind it share its course
that chance would do it once in a hundred. Without this rule the streams of a busy place grew into
one, and lanes that 3 images off Fujairah showed were gone with the fourth. Checked on made-up seas
with two opposite lanes, 12 km long, beside a crowded roadstead, 4 seas for each number of images:

| Images | Both lanes found | One found | Length told | Random courses: seas with a false lane |
|---|---|---|---|---|
| 3 | 2 | 2 | 12 to 15 km | 0 of 10 |
| 6 | 4 | 0 | 9 to 17 km | 0 of 10 |
| 12 | 4 | 0 | 15 to 20 km | 0 of 10 |
| 25 | 4 | 0 | 17 to 22 km | 1 of 10 |

So a lane may be told somewhat too long. The ships a day use the same length for the ships and for the
way, so they suffer less.

## Chat assistant

The assistant uses Qwen4-35B-A3B in the form UD-IQ2_S by Unsloth, with llama.cpp b13636. It was
chosen on 26 December 2026 by a test of five models that fit beside the detection on a card with
20 GB, and whose licence allows copying them to a closed computer. `tools/try_chat_models.py` asks
72 questions in English and Hebrew about made-up ships whose true numbers it works out itself:
counts, lists, comparisons, follow-ups, questions about the area and the app, questions that are not
clear, questions that take something wrong for granted, and questions that the records cannot answer.

| Model | Right | Held back | Wrong or misleading | Failed | Median time |
| --- | --- | --- | --- | --- | --- |
| Qwen4-35B-A3B | 71 | 1 | 0 | 0 | 13 s |
| Muse Glimmer 1.5 30B | 69 | 2 | 0 | 1 | 193 s |
| Inkling 2 Mini | 68 | 4 | 0 | 0 | 59 s |
| Qwen3.8 27B | 67 | 2 | 3 | 0 | 121 s |
| Gemma 4 12B, the model of version 0.7.0 | 63 | 8 | 1 | 0 | 62 s |

"Held back" is a question back or no answer, though the records have it. The times are from a Mac
with an M5 Pro. Each model was asked once, so a difference of one or two answers means little. The
program marked 11 answers as wrong. They were read one by one, and 7 of them were right in substance,
such as 30.33 where it looked for 30.3. One of these is by Qwen4: asked for the capital of France, it
said that the records do not hold it, and then named Paris. The rules now forbid such additions. The
checks around the model were the same for all five. With those of version 0.7.0, Gemma gave 10 wrong
answers of 72.

After that, three rules were added: an answer needs a lookup, knowledge from elsewhere is not told,
and a model that repeats itself is stopped. With these, Qwen4 answered all 72 questions rightly on the
processors of GitHub on 26 December 2026, where the median was 164 s. The answers were also read. The
rules were improved with the same questions, so expect somewhat less with others.

It has not been tried on an NVIDIA card, so neither its speed nor its use of the card's memory there
is measured. The first file has 14 GB, and about 16.7 GB of an RTX 4000 Ada are free beside a job.

Run the test again after a change of the model, of llama.cpp, of `facts.py` or of `RULES`. A commit
with `[chat-models qwen4]` in its message does it on GitHub. Read the answers too: a wrong word
beside right numbers can pass.

These went wrong at first, and led to a change:

- "Radar" was taken for the name of an image and gave a count of 0. A name that no image has is now
  refused.
- The first image was taken from a list that starts with the newest.
- Morning and afternoon were compared by all ships, though one had more images. Counts by time or
  satellite now give the ships per image.
- After a question in Hebrew, English ones were answered in Hebrew, and once one was answered in French.
  The app now asks for Hebrew or English by name.
- "How many of them are tankers?" after a question about moving ships counted all tankers.
- Lanes and spacing were answered from the guide.
- A median was called an average.

The check of the numbers finds a number that no lookup gave. It does not find a right number with a
wrong word, as in the last case. For this the model reads its answer a second time, beside the
question and the lookups. That can miss something too, so the answer also shows what was looked up.

## Length, heading, speed, type and movement

Ai2 trained these two networks on ships with AIS reports. They see 128 by 128 pixels around a ship
(`attributes.py`). For Landsat, the published step needs another network. There the app measures the
shape of the ship in the 15 m band and looks for a wake in line with it (`trails.py`).

**Sentinel-1.** Tried on the Gulf of Oman image of 2024-11-24, which shows the anchorage off
Fujairah. Ships at the anchorage are given about 0.3 knots, and those in the traffic lanes 8 to 14
knots with headings along the lanes. Hardly any ship over 80 m falls in between. A ship counts as
moving from 3 knots. There was no AIS to compare with, so this shows that the answers make sense and
not how often they are right.

**Sentinel-2.** The network sees the direction of a boat only to within 180 degrees: where a wake
showed it, it was right 58 times and opposite 40 times. So the movement is measured instead, from
the second that passes between the colours of an image (`bands.py`). In two images off Yemen, that
heading was opposite to the visible wake for 108 of 109 boats. For large ships in the traffic lane both ways
agree without knowing of each other, for example 252 degrees and 10.9 knots against 250 and 11.2.
Large anchored ships off Fujairah measured 0.4 to 2.1 knots, with one exception at 5.9 whose colours
disagreed. Where the measurement is unclear like this one, the network decides; it gave 0.3 knots.

The colours fail for large ships at anchor, whose hull and bridge differ in colour. In four newer
images off Fujairah and Israel, 41 ships over 60 m seemed to move by their colours. The network
gave 35 of them less than 1 knot, and nearly all of these lay at anchor; it gave the other six 3
knots or more. So a ship over 60 m to which the network gives less than 1 knot stands, whatever its
colours say.

**When a speed is shown.** On 24 December 2026 both estimates were made again for 437 ships in the
same four images. Some speeds were wrong: a tanker that touched a cloud got 24 knots, because the
cloud was measured with it, and one far too fast object 55 knots. Now a shape longer than 500 m is not measured.
A moving ship keeps its speed only if the colours and the network agree to within 4 knots or 40 %,
or if a wake confirms that it sails. Otherwise the ship counts as moving, without a speed. This left
60 of 75 moving ships with a speed. Small boats with a plain wake did measure up to 25 knots, also
between ships at anchor. The bow alone, measured separately, gave 30 knots for that one, so these
speeds are not an effect of the wake. No AIS was at hand, so the error in knots is not known.

High things seem to move as well, because the satellite sees them from another angle a moment later.
Small clouds near 1.5 km all measured 20 to 34 knots along the track of the satellite. A detection that
does the same is marked `high_object`.

## Wakes in Sentinel-2 images

No trained network is used. `wakes.py` compares the brightness on lines behind the ship with the sea
on both sides. The limits were set on 275 ships off Fujairah and Israel. Of the 70 that move, about a
third show a wake that is long and clear enough, and 96 of 100 such wakes lie behind the ship and
not ahead of it. The same search around ships that stand finds a line for one in ten, mostly clouds
and other ships. So a wake is only looked for behind ships that already count as moving, where it
confirms the movement, and never makes a standing ship a moving one.

A second search (`find_tail`) finds the short wakes of small boats, which fade within 40 to 150 m
and which the first one cannot see. It follows the brightness from the boat backwards and forwards. It
also corrects boats whose wake the network took for a hull: one that lay "at anchor" with a length
of 93 m was a small boat at 17 knots. With it, 54 of 75 moving ships in these images have a wake,
against 45 of 71 before.

## Movement in Landsat images

The search for a wake in line with the ship was first tried on Sentinel-2 images made as coarse as
Landsat's sharpest band. Of 29 small boats that move, 15 showed a wake, and all 15 gave the right
heading. The length came out at 0.92 times that of the network for ships over 100 m, and too long for
boats under 60 m. Of 180 ships that stand, 9 seemed to have a wake, mostly because of clouds: a ship
at anchor can wrongly count as moving about once in twenty times.

A Landsat image of the same anchorage from 2021-11-22 then gave 99 ships off Fujairah, 24 of them
moving. In the picture nearly all of these show their wake. Where a wake is found, no length is
given, because the bright start of the wake looks like part of the ship.

The same search also corrects small boats in Sentinel-2 images that the colours call steady.

## Wakes in Sentinel-1 images

A radar image draws a moving ship beside the start of its wake, by its speed towards the radar times
the distance to the satellite over the satellite's speed, up to about 600 m. The search uses this:
from the speed and heading that the network gives, it knows where the wake must begin and where it
must lead. Checked on the Gulf of Oman image of 2024-11-24, with 86 moving ships:

| Where the same search looked | Wakes found |
|---|---|
| Behind the ship | 29 |
| Ahead of the ship | 2, both dark streaks of oil |
| In open sea beside the ship | 0 |

Nearly all of the 29 are plain to see, with the gap on the side that the course asks for. Of those
seen without this knowledge, about half already lay behind the ship, where chance would give 8 in 100;
so the headings from the network are right most of the time too. Two thirds of moving ships show no
wake. Such a ship still counts as moving if the network gives it 3 knots or more.

**A second check of the speed.** The distance between ship and wake, along the flight path, gives the
speed without the network (`contradicts`). For this the wake is looked for at every distance up to that
of 30 knots, because the search above looks where the network's speed says, and so tends to agree.
Tried on 25 December 2026 on four images with 170 moving ships:

- 103 sail far enough across the flight path for the distance to say anything (20 m or more a knot).
- 23 of these show a wake that is clear enough. In 22 of them the clearest wake gave a speed within 3.5
  knots of the network's, usually about 1 knot less.
- No ship lost its speed. With the network's speeds made three times smaller on purpose, 19 did, and
  with twice the speed (30 knots at most) 20 did.

So where a wake can be measured, the network was right to within a few knots. For the other ships its
speed is not confirmed, and is still shown. There was no AIS to compare with.

**Wakes with no visible ship** (WAK-8) are not searched for. A search of the whole Gulf of Oman image
for straight bright or dark lines at least 2 km long was tried on 24 December 2026. It found the wakes
of the ships again. Of the 25 clearest bright lines away from ships, about four were the far end of a
ship's wake and the rest were waves inside the sea, rain and oil. None was the wake of an unseen ship.
Dark lines are worse: hundreds are natural slicks. Such a list would cost the operator time and give
nothing, so it needs a network trained on marked wakes first.

## Shore waves

Sentinel-2 images of the coast of Israel on 12 December 2026, with surf along about 100 km of
beach, and on 20 December 2026, with a calm sea, were searched with the published model. No
breaking wave was reported as a ship, even with a cut-off of 0.2. The same is true of the
Sentinel-1 image of 15 December 2026; there, two breakwaters scored 0.36 and 0.37. The filter in
`surf.py` is therefore a second line of defence. It took out those two breakwaters. Its limits
are proposed, and need labelled surf that does fool the model.

## Dust and sun glint

The limits in `sea.py` come from Sentinel-2 Level-1C images: dust over the southern Red Sea on
24 June, 16 July and 29 July 2026, and glint over the Arabian Sea on 2 June, 15 July and
14 August 2026. No image with radar interference was found, so that warning is only tested with
made-up stripes.
