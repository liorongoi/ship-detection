# Ship detection

A Windows app that finds ships in Sentinel-1, Sentinel-2 and Landsat 8/9 images. It works without
an internet connection, with or without an NVIDIA graphics card.

| Folder | What it holds |
|---|---|
| `contracts` | The records, database tables and detector description that the parts share |
| `service` | The local web service, on 127.0.0.1 only |
| `worker` | Reads images and runs the models, in its own process |
| `interface` | The browser interface. `mockup` is a clickable sketch without real detection |
| `installer` | The offline installer (phase 7) |
| `tests`, `tools`, `docs` | Automatic tests, developer tools, and notes on the models |

## Setting up for development

Needs Python 3.12.

```
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
pytest
ruff check .
```

Find ships in one image, given a folder with the converted model files:

```
shipdet-worker recognise D:\images\S2B_MSIL1C_....SAFE
shipdet-worker detect D:\images\S2B_MSIL1C_....SAFE ships.geojson --models D:\models
```

After changing the web API, run `python tools/write_openapi.py`.

Every screen must fit its window without scrolling. To check the mock-up:

```
cd interface
npm ci
npx playwright install chromium
npm test
```
