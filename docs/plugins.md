# How to connect an algorithm

An algorithm is a folder in `plugins`. The app needs nothing else: no change to its code, screens or
installer. The folder holds `plugin.json`, which says what the algorithm looks for, and what it
needs to run.

## Choose a way

| Way | `kind` | You bring | Choose it if |
|---|---|---|---|
| Model file | `model` | An ONNX file | You trained a network that gives boxes or a mask, and its input needs only scaling. No code |
| Command | `command` | Any program | You have a tool that reads a GeoTIFF and writes GeoJSON, in any language |
| Python | `python` | A module with `load(setup)` | You need your own steps before or after the network, an NVIDIA card, or no network at all |

Each has an example to copy, in the folder `examples`: `water-areas` (model file), `hot-spots`
(command) and `bright-spots` (Python). The app does not run them from there. `plugins/ships` is a
large one in Python, with everything that a plug-in can do.

The app cuts the image into tiles, hides clouds, leaves out land or sea, joins what lies in two
tiles, puts everything on the map, and does the review, the insights, the report and the shapefiles.
The algorithm only gets a tile and says what is in it.

**Trust.** A Python plug-in or a command can do whatever a program of this user can. The app cannot
check it. Install only those you trust. A model file is safer: it holds no Python, and is loaded only
if its checksum is right.

## Step by step

1. Copy the example that is nearest to `plugins/<name>`. In an installed copy, `plugins` is in
   `%LOCALAPPDATA%\Programs\Navalytics Plus`. Close the app before you change it, and give `name` in
   `plugin.json` the same value.
2. Fill in `plugin.json`, and put the model, the program or the module beside it.
3. Try it on one image. The result is a GeoJSON file, which QGIS opens:

   ```
   visint-worker detect D:\images\S2B_MSIL1C_....SAFE found.geojson --plugin plugins\<name>
   ```

4. Save a piece of a real image as a test, with what the algorithm finds there now. Look at the
   result first, because the self-test later compares with it. The two numbers are the longitude and
   latitude of its middle:

   ```
   visint-worker sample D:\images\S2B_MSIL1C_....SAFE 56.31 25.18 --plugin plugins\<name>
   visint-worker selftest --plugins plugins
   ```

   Make one for each satellite. The self-test says "Not tested" for one without it.
5. Start the app, and choose the algorithm in Settings, Algorithm. If it is not in
   the list, the same window says what is wrong with its `plugin.json`.
Each algorithm has a library of its own, in `libraries/<name>` of the app's folder, because the results
of two could not be told apart. A change in Settings opens the other library, and loses nothing.

`visint-worker` is there after `pip install -e .` in this repository. In an installed copy, write
`python\python.exe -I -m visint_worker.cli` in its place, in the program folder.

## plugin.json

```json
{
  "name": "storage-tanks",
  "title": { "en": "Storage tanks", "he": "מכלי אחסון" },
  "noun": { "en": ["tank", "tanks"], "he": ["מכל", "מכלים", "מכל"] },
  "unknown": "owner, contents or purpose",
  "version": "1",
  "where": "land",
  "shape": "box",
  "classes": {
    "tank": { "en": "Tank", "he": "מכל" }
  },
  "features": [],
  "detectors": [
    {
      "satellites": ["S2"],
      "bands": ["B04", "B03", "B02"],
      "tile_size": 640,
      "overlap": 64,
      "cutoff": 0.5,
      "run": {
        "kind": "model",
        "file": "tanks.onnx",
        "sha256": "…",
        "output": "yolo",
        "divide": [3000]
      }
    }
  ]
}
```

A word that is misspelled or unknown is refused, with its place in the file.

| Field | Meaning |
|---|---|
| `name` | Small letters, digits, `-` and `_`. The folder has the same name |
| `title` | What the operator sees, in both languages |
| `noun` | What one of its finds is called: one and several, and in Hebrew also the form before another noun, as in ספינת משא. Every screen, message, report and answer uses it. "Target" if left out. Hebrew sentences around it are feminine |
| `unknown` | What nobody can tell about one from an image. The chat assistant says so when asked |
| `version` | Raise it with every change of the algorithm. It is stored with each result |
| `where` | `sea`, `land` or `anywhere`. The rest is not searched, where the area package has a coastline |
| `shape` | `box` for single things, `area` for outlines |
| `classes` | The types it tells apart, at most 24 letters each. Leave it out if there is only one |
| `features` | `motion` if targets can move: shows heading, speed, lanes and moving or standing. `ais` if they can carry AIS. `wakes` for ships: shows their wakes, and gives the shapefile the columns of Navalytics |
| `files` | Big files that are not in the repository, with their checksums: `{"models/net.safetensors": "…"}`. A build of the installer stops if one is missing or another |
| `detectors` | One entry for each group of satellites that share their settings |

Each entry of `detectors`:

| Field | Meaning | If left out |
|---|---|---|
| `satellites` | `S1`, `S2`, `L8`, `L9` | needed |
| `bands` | In the order in which the algorithm gets them. See below | needed |
| `tile_size` | Pixels, 32 to 8192 | 512 |
| `overlap` | Pixels that neighbours share. More than the largest target, for boxes | 64 |
| `cutoff` | The lowest score that counts. The operator can change it later without a new run | 0.5 |
| `smallest_m` | Shorter finds get a note that they are smaller than the algorithm is meant for | 0 |
| `same_within_px` | Two boxes whose middles are this near are one target | 10 |
| `confidence` | `slope` and `offset` that make a true share from a score. Measure them on reviewed targets | the score itself |
| `earlier_image` | Only for `S1`: also gives an older image of the same place. `ideal_age_days`, `oldest_days`, `newest_days` | none |
| `learns` | The name and version of the network, if the operator can train it further on reviewed targets. Needs `learn` in the Python module, below | none |
| `run` | One of the three ways, below | needed |

### The pixels

All bands of a tile lie on one grid, that of the finest band, in the UTM zone of the image. Coarser
bands are repeated, not smoothed. A pixel without data is 0.

| Satellite | Bands | Pixel | Values |
|---|---|---|---|
| `S1` | `VV`, `VH` | 10 m | As in the GRD product, not calibrated |
| `S2` | `B02` to `B08`, `B11`, `B12` | 10 m | Reflectance times 10 000, Level-1C, without the offset of newer products |
| `L8`, `L9` | `B1` to `B11` | 15 m | As in the Level-1 product, not converted to reflectance |

Train with the same values. A network that was trained on atmospherically corrected images
(Level-2A) or on photos from the air does not work here without new training.

**What these images cannot show.** A thing needs several pixels. At 10 m that means ships, large
aircraft, storage tanks, fields, water, burnt land and large buildings, but not cars or people.

## A model file

The app runs it with OpenVINO, on Intel graphics if these give the same numbers as the processor, else
on the processor. It has one input of 1 x bands x `tile_size` x `tile_size`, 32-bit floats.

| Field of `run` | Meaning |
|---|---|
| `file`, `sha256` | The ONNX file, and its checksum in small letters: `(Get-FileHash tanks.onnx).Hash.ToLower()` |
| `subtract`, `divide` | Each band becomes (value - subtract) / divide. One number for all bands, or one for each |
| `most` | Brighter values are cut to this before that |
| `output` | `boxes`, `yolo` or `mask` |
| `activation` | For a mask: `sigmoid`, `softmax`, or `none` if its values already are 0 to 1 |
| `background` | For a mask: `true` if its first layer means "nothing here" |
| `threshold` | For a mask: from which value on a pixel counts. 0.5 if left out |

| `output` | What the network must give |
|---|---|
| `boxes` | N x 4 corners (left, top, right, bottom) in pixels, then N scores, then N class numbers from 0 if there are classes |
| `yolo` | One output of 1 x (4 + classes) x N with middle x, middle y, width, height in pixels, and a score for each class, as YOLOv8 and later export it |
| `mask` | One output of 1 x classes x height x width, as large as the tile. Needs `"shape": "area"` |

Boxes of one class that mostly cover each other become one. Anything else, such as rotated boxes or two
inputs, needs the Python way.

An NVIDIA card is used only if the package `onnxruntime-gpu` is installed beside the app. The
installers do not hold it, and this path was never tried on a card.

## A command

```json
"run": {
  "kind": "command",
  "command": ["mytool.exe", "--in", "{input}", "--out", "{output}"],
  "coordinates": "degrees",
  "longest_seconds": 600
}
```

The app starts it once for each tile, in the plug-in's folder, without a shell. The first word is a
file in that folder, a program that Windows finds, or `{python}` for the app's own Python.

- **`{input}`** is a GeoTIFF with the bands in their order, 32-bit floats, its place on the map, and 0
  for no data.
- **`{output}`** is where it writes GeoJSON: a `FeatureCollection` of `Point`, `Polygon` or
  `MultiPolygon`. An empty list means that nothing is there.
- **`coordinates`** is `degrees` for longitude and latitude, or `pixels` from the top left corner.
- **Properties**, all optional: `score` (0 to 1, else 1), `class`, `length_m`, `width_m`, `heading`,
  `speed_kn`, `moving`.
- An end with another code than 0, no file, or more than `longest_seconds` stops the run with a
  message. What the program printed is then in the log.

A program that takes long to start is slow, because it starts for each tile. Give it large tiles, or
use the Python way.

## Python

```python
from visint_contracts.detector import RawDetection


class Mine:
    at_once = 4  # optional: how many tiles it takes at once
    ran_on = "Processor"  # optional: shown beside the result

    def find(self, tiles):
        # One list for each tile. piece.pixels is bands x rows x columns, 32-bit floats.
        return [
            [RawDetection(x=100.5, y=40.5, score=0.9, box=(95, 35, 106, 46), kind="tank")]
            for piece in tiles
        ]


def load(setup):
    # setup.folder, setup.satellite, setup.detector, setup.cutoff, setup.device (a torch device),
    # setup.threads, setup.allow_graphics, setup.scratch, setup.learned
    return Mine()
```

- Places are in pixels from the top left corner of the tile. The middle of the first pixel is 0.5, 0.5.
- For `"shape": "area"`, give `outline`: the outer ring and then its holes, each a tuple of points.
  `visint_worker.models.areas` makes outlines from a mask, and `visint_worker.tiling.around` a
  find from an outline.
- `length_m`, `width_m`, `heading`, `speed_kn` and `moving` are optional. Length, width and area follow
  from the shape if they are missing.
- `worth(self, pixels)` may say `False` after a quick look, so that the tile is skipped.
- `finish(self, scene, found)` may change or drop finds after the tiles are joined. `scene.read(tile)`
  gives pixels of any place.
- `check(self, job, found)` sees the finds after the filters of the app, as dictionaries with `column`,
  `row`, `lon`, `lat`, `score` and what is known. It may add to them: `reason` hides one, `flags`
  warns, and `length`, `width` (metres), `heading`, `speed` (knots), `motion`, `motion_by`, `kind` and `wake`
  measure it. `job.scene` gives pixels, `job.say({"stage": "…"})` tells the operator what is under way,
  and if `job.paused()` it returns `False`, to be called again later. Else it returns `True`.
  `plugins/ships/plugin.py` shows it.
- `piece.transform` and `piece.crs` lead to the map.
- NumPy, PyTorch, torchvision, safetensors, OpenVINO, rasterio and shapely are there. For others, add them to
  `pyproject.toml` and `installer/requirements.txt`.
- Load models from `setup.folder`, never from the internet: the app has to work without it. Do not open
  a `.pt` or `.pkl` file that you did not make, because it can hold a program. Use `safetensors`.

### Training on reviewed targets

With `learns`, Settings, Training data offers to train the detector. The module then also has:

```python
def learn(folder, order, say):
    ...  # train, and leave one file, learned.safetensors, in the folder
    return {"sha256": "…", "cutoff": 0.62, "targets": 80, "learned_targets": 320, ...}
```

`order` holds the satellite, the usual cut-off, and each reviewed image with its path, whether it is
kept apart to compare (`check`), how it is placed (`move` and `sea_level`, for `open_scene` and
`recognise`), and its targets with `lon`, `lat` and a `label`: `target`, `other`
or `unknown`. `say` tells the progress. `plugins/ships/shipfinder/learn.py` shows all the fields of the
answer. If the operator chooses a trained version, `load` gets it as `setup.learned`, with its folder,
file and checksum. Trained versions belong to the name in `learns`, so change that name when the
network changes.

## Before you rely on it

- Run it on images that it was not trained on, review the targets, and count what it missed and what it
  made up. The app does not know how good an algorithm is.
- Settings, Training data, Export gives the reviewed targets with their pixels, to train it further.
- Surf, sun glint and dust fool many algorithms at sea. `plugins/ships` checks for them in `surf.py` and
  `sea.py`, which another algorithm for the sea can copy.
- The chat assistant uses the noun of the plug-in, also in the questions to the language model. With
  that of the ships its instructions are nearly word for word those of Navalytics 0.12.0, which were
  tested. With another noun they were not: run `tools/try_chat_models.py`.

## Another satellite or image source

A plug-in cannot do this. The app reads Sentinel-1, Sentinel-2 and Landsat 8/9 only.
`docs/developer.md`, "Usual changes", names the files to change.
