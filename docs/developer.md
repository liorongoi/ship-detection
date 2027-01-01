# Developer guide

`README.md` tells how to set up, run and test. This page tells how the parts fit together and how
to make the usual changes. `docs/models.md` holds the measurements behind the numbers in the code,
and `docs/security.md` the protections.

## The parts

| Part | Process | Task |
|---|---|---|
| `interface` | The browser | Shows and asks. It knows only the web API |
| `service` | One, on 127.0.0.1 | Owns the database, the queue and the shapefiles. It never opens an image and never loads a model |
| `worker` | One for each job, picture or check, and up to five more that read along with a radar job on a graphics card | Reads images, runs the networks, writes a result file. It never opens the database |
| `llama-server` | One, on 127.0.0.1, while questions are asked | Runs the language model. Only in the NVIDIA version, if chosen in the installer |
| `contracts` | None | What the others share: the API records, `schema.sql`, the detector description |

A crash of a worker costs one group of tiles. A crash of the service leaves a complete database,
and the worker notices that its input closed, saves and ends.

## Jobs, runs and groups

What the screens call a **job** holds several runs, and is a **group** in the code (`groups.py`,
`image_group`, `groups.tsx`). What the code calls a **job** (`jobs.py`, the table `job`) is one
**run** on one image on the screens. An image keeps only its last result, so the group belongs to
the image, and all runs of an image are in the same one.

## The way of an image

1. `library.py` asks a worker to recognise it (`products.py`) and to make its map pictures.
2. `jobs.py` writes `order.json` in a job folder and starts a worker. `worker/job.py` plans tiles,
   leaves out land and cloud, runs the detector, and adds each group of tiles to `tiles.jsonl`.
3. The worker then marks surf (`surf.py`), glint and dust (`sea.py`), and adds length, course,
   movement and wakes (`attributes.py`, `bands.py`, `trails.py`, `wakes.py`). It writes
   `result.json`.
4. `jobs.py` stores the ships, with a reason for each one that a filter removed. Nothing is
   thrown away, so the operator can put it back.
5. `matcher.py` compares with AIS, and `shapefiles.py` writes the shapefile from the database.

The Insights screen starts at `insights.py`, which picks the images and their kept ships and asks a
worker how the images fit (`align.py`). `study.py` works out what they tell, with the methods in
`patterns.py`, and does the main numbers a second time in `_checks`. A topic with a failed check is
withheld everywhere. `report.py` writes the page and its layers, and
`pdf.py` has Edge or Chrome turn the page into a PDF.

The database counts changes that a shapefile does not have yet (`shapefile_due`), so none is lost.

## The chat assistant

`chat.py` starts llama.cpp, gives the question to the model, and lets it ask for lookups until it
answers. `facts.py` holds the lookups. The model has to begin with a lookup or a question
back, and leaves sums to `calculate`. An answer goes back if it holds a number that no lookup
returned, or if a second reading objects to it. After two such refusals it is withheld. To try it
without a graphics card, put `llama-server` in `D:\chat\llama`, the two files of the model in
`D:\chat`, and add `--chat D:\chat --chat-on-processor`. An answer then takes minutes.

- **A new lookup:** add its choices and its function to `facts.py`, its name to `ChatLookup` in
  `api.py`, and its words to `text.ts`. Return finished counts with notes, not raw rows.
- **Another model or a newer llama.cpp:** change `installer/chat.json`, and `MODEL` in `chat.py`.
  Then run the test in `docs/models.md` again.

## Training on the operator's own ships

`trainer.py` gathers the reviewed ships, keeps about a fifth apart in whole images, and starts the
worker with `learn` while the queue waits (`JobManager.hold`). `worker/learn.py` always begins from
the published detector and lets only the pyramid and the two networks after it learn. It leaves
`learned.safetensors` in `trained/<number>`, and `trainer.py` adds `about.json`. It also writes the
images that were kept apart to `trained/kept-apart.json`, so that the next version is compared on the
same ones. Others join them only when they hold less than a tenth of the ships. A job stores the
number of the version it uses, and gets the file and its checksum from `trainer.py` when it runs.
A new version of a published detector starts without trained versions, because they do not fit it.

## Usual changes

- **A field in the API:** change `contracts/shipdet_contracts/api.py`, run
  `python tools/write_openapi.py`, then `npm run types` in `interface`.
- **A column or table:** change `schema.sql`, raise its `user_version` and `VERSION` in `store.py`,
  and add a step to `STEPS` that brings an older library up to date. Add a new table to `TABLES`
  in `backup.py`.
- **A new version of a detector:** convert the weights with `worker/shipdet_worker/convert.py`, put
  the checksum in `descriptions.py`, run `tools/make_fast_models.py --networks`, make new self-test
  samples with `tools/make_sample.py`, and measure score limits and confidence again.
- **Another satellite:** add it to `Satellite`, recognise its products in `products.py`, read its
  bands in `scenes.py`, and describe its detector in `descriptions.py` and `detectors.py`.
- **A new insight:** add it to `study.py` with what it is based on, add a second way to work it out to
  `_checks`, and add a made-up sea with a known answer to `tests/test_insights.py`.
- **A text on the screen:** write it as t`${count} added` and put its Hebrew in `interface/src/he.ts`
  under `'{0} added'`. A message of the service is one whole sentence, with its Hebrew in
  `service/shipdet_service/hebrew.py`. The tests stop at a text without Hebrew. Change the guide in
  `interface/public/guide/he` too. The files that the app writes for other programs stay English.
- **A newer library:** the command is in `installer/build.ps1`. Every build stops if a library has
  a known weakness.

## Rules

- Only `internet.py` may contact anything outside.
- No screen may scroll, except the conversation in the chat. `interface/tests` checks each one from 1024 by 600 to 4K.
- The page reads from right to left in Hebrew, so the styles say `inline-start` and `inline-end`, not left and right.
  Maps, coordinates and names keep their direction.
- Messages say what happened and what to do, in plain words.
- Any number in a filter or detector needs a measurement in `docs/models.md`.

## A release

Raise the version in `pyproject.toml`, and push a commit with `[installer]` in its message.
GitHub then checks that no detector became more than a tenth slower than in the last release
(`tools/compare_speed.py`), and builds the standard and the NVIDIA installer. It installs each
without a network, finds the ships of a test image with it, and keeps it as an artifact with
`checksums.txt`. GitHub has no graphics card, so test the NVIDIA version on one as well.

Then push a commit with `[update]` in its message. It installs these over the older version that
`.github/workflows/update.yml` names while that one is open and at work, and checks that the update keeps the folder, the choices, the
language model and the library, and leaves no old icon behind.
