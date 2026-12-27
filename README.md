# VISINT baseline

A Windows app for interpreting satellite images, **without an algorithm of its own**. It brings the
rest: reading Sentinel-1, Sentinel-2 and Landsat 8/9 images, the queue, the map, the review, the
insights, shapefiles, the chat assistant and the installers, all offline and in English and Hebrew. What it looks
for comes from a plug-in, a folder in `plugins`.

**Start with [docs/plugins.md](docs/plugins.md)**, which tells how to connect an algorithm:

| Way | You bring |
|---|---|
| Model file | An ONNX file and its settings, no code |
| Command | Any program that reads a GeoTIFF and writes GeoJSON |
| Python | A module with one function, for everything else |

Three examples come with it: `bright-spots` (Python), `water-areas` (model file) and `hot-spots`
(command). They show the way and are not detectors to rely on.

| Folder | What it holds |
|---|---|
| `plugins` | The algorithms |
| `contracts` | The records, database tables and plug-in description that the parts share |
| `service` | The local web service, on 127.0.0.1 only |
| `worker` | Reads images and runs the algorithms, in its own process |
| `interface` | The browser interface |
| `installer` | The offline installer |
| `tests`, `tools`, `docs` | Automatic tests, developer tools, and the developer guide (`docs/developer.md`) |

## Setting up for development

Needs Python 3.12.

```
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
pytest
ruff check .
```

Run the app. It opens in the browser, and keeps its library in the folder you name:

```
cd interface && npm ci && npm run build && cd ..
python tools/make_area.py D:\targets\area
visint-service --folder D:\targets --area D:\targets\area
```

Or run a plug-in on one image without it, and test all of them:

```
visint-worker recognise D:\images\S2B_MSIL1C_....SAFE
visint-worker detect D:\images\S2B_MSIL1C_....SAFE targets.geojson --plugin plugins\bright-spots
visint-worker selftest --plugins plugins
```

After changing the web API, run `python tools/write_openapi.py`, and `npm run types` in
`interface`.

Every screen must fit its window without scrolling. The interface tests check that too:

```
cd interface
npx playwright install chromium
npm test
```
