# Navalytics Plus

A Windows app that finds ships in satellite images as Navalytics 0.12.0 does, **and takes other
algorithms too**. It reads Sentinel-1, Sentinel-2 and Landsat 8/9 images, and has a queue, a map, a
review, insights, shapefiles, a chat assistant and training on reviewed targets, all offline and in
English and Hebrew. It works for one operator on Windows, or for several people from one Linux server.
What it looks for comes from a plug-in, a folder in `plugins`. The one for ships
is `plugins/ships`.

A catalog lists the images in the operator's own folders. A job can look for new images by itself, in
the catalog, in a folder or in the online archive, put them in their right place on the map
(geo-registration) and search them.

It is installed beside Navalytics and shares nothing with it. A backup of Navalytics 0.12.0 can be
restored into its library for ships.

**[docs/plugins.md](docs/plugins.md)** tells how to connect an algorithm:

| Way | You bring |
|---|---|
| Model file | An ONNX file and its settings, no code |
| Command | Any program that reads a GeoTIFF and writes GeoJSON |
| Python | A module with one function, for everything else |

Three examples are in `examples`: `bright-spots` (Python), `water-areas` (model file) and `hot-spots`
(command). They show the way and are not detectors to rely on.

| Folder | What it holds |
|---|---|
| `plugins` | The algorithms. The numbers behind the ship detection are in `docs/models.md` |
| `examples` | Algorithms to copy from |
| `contracts` | The records, database tables and plug-in description that the parts share |
| `service` | The web service: on 127.0.0.1 for one operator, or over HTTPS for the people of a server |
| `worker` | Reads images and runs the algorithms, in its own process |
| `interface` | The browser interface |
| `installer` | The offline installers for Windows, and in `linux` the one for servers |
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

Run the app. It opens in the browser, and keeps its libraries in the folder you name. The models take
about 7 GB to download once, and 2.4 GB after that:

```
python tools/get_models.py
cd interface && npm ci && npm run build && cd ..
python tools/make_area.py D:\targets\area
visint-service --folder D:\targets --area D:\targets\area
```

Or for several people, as on a server (`docs/developer.md`). `person add` prints a personal link:

```
python -m visint_service.server --folder data --program app person add Dana --administrator
python -m visint_service.server --folder data --program app run
```

Or run a plug-in on one image without it, and test all of them:

```
visint-worker recognise D:\images\S2B_MSIL1C_....SAFE
visint-worker detect D:\images\S2B_MSIL1C_....SAFE targets.geojson --plugin plugins\ships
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
