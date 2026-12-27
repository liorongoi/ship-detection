# VISINT baseline

A Windows app that finds targets in Sentinel-1, Sentinel-2 and Landsat 8/9 images. It works without
an internet connection, with or without an NVIDIA graphics card.

| Folder | What it holds |
|---|---|
| `contracts` | The records, database tables and detector description that the parts share |
| `service` | The local web service, on 127.0.0.1 only |
| `worker` | Reads images and runs the models, in its own process |
| `interface` | The browser interface. `mockup` is the clickable sketch it began as |
| `installer` | The offline installer (phase 7) |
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
visint-service --folder D:\targets --models D:\models
```

Or find targets in one image without it, given a folder with the converted model files:

```
visint-worker recognise D:\images\S2B_MSIL1C_....SAFE
visint-worker detect D:\images\S2B_MSIL1C_....SAFE targets.geojson --models D:\models
```

After changing the web API, run `python tools/write_openapi.py`, and `npm run types` in
`interface`.

Every screen must fit its window without scrolling. The interface tests check that too:

```
cd interface
npx playwright install chromium
npm test
```
