# Developer guide

`README.md` tells how to set up, run and test. This page tells how the parts fit together and how
to make the usual changes. `docs/plugins.md` tells how to connect an algorithm, and
`docs/security.md` holds the protections.

## The parts

| Part | Process | Task |
|---|---|---|
| `interface` | The browser | Shows and asks. It knows only the web API |
| `service` | One, on 127.0.0.1 | Owns the database, the queue and the shapefiles. It never opens an image and never runs anything of a plug-in: it only reads `plugin.json` |
| `worker` | One for each job, picture or check, and up to five more that read along with a radar job on a graphics card | Reads images, runs the plug-in, writes a result file. It never opens the database |
| `llama-server` | One, on 127.0.0.1, while questions are asked | Runs the language model. Only in the NVIDIA version, if chosen in the installer |
| `contracts` | None | What the others share: the API records, `schema.sql`, what a plug-in is (`plugin.py`, `detector.py`) |
| `plugins` | In the worker, or started by it | The algorithms |

A crash of a worker costs one group of tiles. A crash of the service leaves a complete database,
and the worker notices that its input closed, saves and ends.

## Jobs, runs and groups

What the screens call a **job** holds several runs, and is a **group** in the code (`groups.py`,
`image_group`, `groups.tsx`). What the code calls a **job** (`jobs.py`, the table `job`) is one
**run** on one image on the screens. An image keeps only its last result, so the group belongs to
the image, and all runs of an image are in the same one.

## Workflows

A job can have a **workflow**, which finds new images and has them searched. It has the id of its
group. One thread looks after all workflows:

| File | Task |
|---|---|
| `workflows.py` | When to look, what becomes of each image, what the operator is told. All of it is in `workflow` and `workflow_item`, so that the work goes on after a restart |
| `sources.py` | How to look and how to get an image. Each source is a class behind `Source`: the online archive, the catalog, and a folder |
| `folders.py` | What lies in a folder, told by names and sizes alone |

Downloads, imports and runs go through the same code as those the operator starts. To add a source,
write its class, name it in `Workflows.__init__` and in `WorkflowPlan.source`, and offer it in
`workflow-editor.tsx`.

An image has one result, so the first workflow that finds it puts it into its job. A source that
cannot be reached costs no image a try: `ready` says so, and the images wait. They also wait while
the folder that imports are saved in is away (`Catalog.away`).

A watched folder or catalog can be where the app saves what other jobs fetched. Those images are no
new arrivals, so `Catalog.saved` and the column `saved` leave them out.

Geo-registration is an object with three methods, `GeoRegistration` in `workflows.py`, set as
`service.workflows.geo`. Without one, the switch is off and says so.

## The catalog

`catalog.py` keeps a list of the images in the operator's folders, in a SQLite file of its own
(`catalog/catalog.db`, `catalog.sql`). All libraries share it. It is an index: the folders are the
truth, so a damaged one is set aside and made again, and it is not in a backup.

- One thread looks at each folder when it is time. Only new and changed files go to a worker
  (`place` in `intake.py`), which reads the satellite, time, place and cloud. The service itself
  never opens an image.
- `keep` is called for every import, once the algorithm has accepted the image. It writes a copy
  under a draft name in the home folder, checks it, and renames it, so a half copy is never listed.
- Others use `problem`, `search`, `fetch` and `keep`. `away` tells that an import cannot be saved now,
  and `saved` which files the app put there itself. Another store of images, such as
  a database server, would stand behind the same methods.

## The way of an image

1. `library.py` asks a worker to recognise it (`products.py`) and to make its map pictures.
2. `jobs.py` writes `order.json` in a job folder and starts a worker. `worker/job.py` plans tiles,
   leaves out cloud, and land or sea if the plug-in says so, runs the plug-in (`plugins.py`,
   `models.py`, `commands.py`), and adds each group of tiles to `tiles.jsonl`.
3. The worker then joins what lies in two tiles (`tiling.py`), and works out length, width and area
   from the shape where the plug-in did not measure them (`shape.py`). It writes `result.json`.
4. `jobs.py` stores the targets, with a reason for each one that a filter removed. Nothing is
   thrown away, so the operator can put it back.
5. `matcher.py` compares with AIS, if the plug-in has the feature `ais`, and `shapefiles.py` writes the shapefile from the database.

The Insights screen starts at `insights.py`, which picks the images and their kept targets and asks a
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
  Then run `tools/try_chat_models.py` again.

## What the screens take from the plug-in

`GET /api/algorithms` tells the page the title, the classes, the shape and the features. Without
`motion` there is no heading, speed or lane on any screen, and without `ais` no AIS. With the shape
`area` the map and the pictures draw outlines, and the operator draws them too. The library remembers
the plug-in of its results (table `plugin`), and is
never used with another. `host.py` keeps one library for each, and changes between them.

The code and its texts say "target" everywhere. `named()` in `contracts/visint_contracts/plugin.py`
puts in the noun of the plug-in where a text leaves the service, `t()` and `many()` in
`interface/src/language.ts` do it on the page, and `_Words` in `chat.py` for the language model. So
write "target", and not another word for it.

## Usual changes

- **A field in the API:** change `contracts/visint_contracts/api.py`, run
  `python tools/write_openapi.py`, then `npm run types` in `interface`.
- **A column or table:** change `schema.sql`, raise its `user_version` and `VERSION` in `store.py`,
  and add a step to `STEPS` that brings an older library up to date. Add a new table to `TABLES`
  in `backup.py`.
- **A new version of an algorithm:** raise `version` in its `plugin.json`, renew the checksum of its
  model file, make new test images with `visint-worker sample`, and run the self-test.
- **Another satellite or image source:** add it to `Satellite`, its bands to `BANDS` in
  `contracts/visint_contracts/plugin.py`, recognise its products in `products.py`, read its bands in
  `scenes.py`, allow its files in `rasters.py`, and add it to the check in `schema.sql`.
- **Something of the ship detection:** it is in `plugins/ships`, with its tests in `tests/ships`. Compare
  the ships of whole images before and after, and write new numbers in `docs/models.md`.
- **A new insight:** add it to `study.py` with what it is based on, add a second way to work it out to
  `_checks`, and add a made-up sea with a known answer to `tests/test_insights.py`.
- **A text on the screen:** write it as t`${count} added` and put its Hebrew in `interface/src/he.ts`
  under `'{0} added'`. A message of the service is one whole sentence, with its Hebrew in
  `service/visint_service/hebrew.py`. The tests stop at a text without Hebrew. Change the guide in
  `interface/public/guide/he` too. The files that the app writes for other programs stay English.
- **A newer library:** the command is in `installer/build.ps1`. Every build stops if a library has
  a known weakness.

## Rules

- Only `internet.py` may contact anything outside.
- No screen may scroll, except the conversation in the chat. `interface/tests` checks each one from 1024 by 600 to 4K.
- The page reads from right to left in Hebrew, so the styles say `inline-start` and `inline-end`, not left and right.
  Maps, coordinates and names keep their direction.
- Messages say what happened and what to do, in plain words.
- Any number in an algorithm needs a measurement, written down beside the plug-in.

## A release

Raise the version in `pyproject.toml`, and push a commit with `[installer]` in its message.
GitHub builds the standard and the NVIDIA installer. It installs each without a network, tests every
plug-in, runs one on a test image, and keeps it as an artifact with `checksums.txt`. GitHub has no
graphics card, so test the NVIDIA version on one as well.
