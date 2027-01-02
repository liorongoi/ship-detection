# Developer guide

`README.md` tells how to set up, run and test. This page tells how the parts fit together and how
to make the usual changes. `docs/plugins.md` tells how to connect an algorithm, and
`docs/security.md` holds the protections.

## The parts

| Part | Process | Task |
|---|---|---|
| `interface` | The browser | Shows and asks. It knows only the web API |
| `service` | One, on 127.0.0.1, or on a port for everyone on a shared server | Owns the database, the queue and the shapefiles. It never opens an image and never runs anything of a plug-in: it only reads `plugin.json` |
| `worker` | One for each job, picture or check, and up to five more that read along with a radar job on a graphics card | Reads images, runs the plug-in, writes a result file. It never opens the database |
| `llama-server` | One, on 127.0.0.1, while questions are asked | Runs the language model. Only in the NVIDIA version, if chosen in the installer |
| `contracts` | None | What the others share: the API records, `schema.sql`, what a plug-in is (`plugin.py`, `detector.py`) |
| `plugins` | In the worker, or started by it | The algorithms |

A crash of a worker costs one group of tiles. A crash of the service leaves a complete database,
and the worker notices that its input closed, saves and ends.

## One operator or several people

`main.py` starts the app for one operator: on 127.0.0.1, with a secret made at each start. This is what
the Windows installers use. `server.py` starts the same app for several people. There is one process,
one library for each algorithm and one queue for the graphics card. `create_app` and `Host` take a
`Shared`, which is None for one operator:

| File | Task |
|---|---|
| `server.py` | The commands `run`, `set`, `show`, `answers` and `person`, and `server.json` with the settings |
| `people.py` | Who may use it (`people.db`). A personal link holds a secret, of which only the SHA-256 is kept. `PERSON` is who asks right now |
| `exchange.py` | Which folders of the server people may look into, and the files on their way to and from a browser |
| `shared.py` | What each role may do, and the calls that only a server has |
| `certificate.py` | The app's own certificate, if the organisation gives none |

**A new call of the API** must be named in `MEMBER`, `ADMINISTRATOR`, `SHARED` or `LOCAL` in `shared.py`
if it changes something: a server refuses what is not named, and a test finds it. **A new path in a request**
must go through `given`, `on_server` or `fresh`. In the page, `shared()` in `api.ts` tells the two apart.

## The package for Linux servers

`installer/linux` makes one folder to copy to a server. `README.txt` there is for whoever installs it.

| File | Task |
|---|---|
| `build.sh` | Puts the package together. Libraries are taken for glibc 2.28, whatever computer builds it |
| `native.sh` | Compiles llama.cpp, because the published program needs a newer glibc |
| `precheck.sh` | Tells what is missing on a server, and changes nothing |
| `install.sh` | Installs or updates. Each version has its own folder in `app`, and `current` leads to the one in use. If anything fails, the version and the databases before are put back |
| `navalytics-plus` | Starts and stops it. It is run by systemd of the user if that may stay without a sign-in, or else by a small keeper of its own and the crontab |
| `uninstall.sh` | Removes only what the installer made, and the data only if asked |
| `try.sh` | Does all of this in bare Rocky Linux 8 and Ubuntu 22.04, as an ordinary user without a network |

The scripts use only bash and what every server has. They must pass `shellcheck`.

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

## Geo-registration

`registration.py` takes the images one after the other. A worker (`register.py plan`) chooses up to 60
squares of 2.56 km with coast or land, `map_sources.py` fetches the map and the heights there, and the
worker (`fit`) measures how far the image must be moved. The move, in metres to the east and north, is
kept in the table `registration`. `moves.py` applies it to everything that is shown or stored, and the
runs get it in `order.json`. Product files are never changed. Whatever opens an image of the library
must also pass on `image.sea_level` (see `docs/models.md`), or a radar image from an older library lies
beside its targets. `image_use.py` keeps a run and a
registration from using one image together.

The comparison uses the direction of edges, whichever side is brighter, so that radar and optical images
can be compared (CFOG, Ye et al. 2019, as in the geo-registration project). The squares vote together for
one shift within 600 m. Two thirds of them make the fit, and the others measure its error, which is the
distance that holds for 90 percent of them. An image is moved only if that error gets smaller and is not
above the accepted one. With heights, each pixel of a radar image is read where the radar put it.

Measured on 2 January 2027 on images of the Gulf of Oman, against Sentinel-2 images of March 2025:

| Image | Error before | After | Places checked |
|---|---|---|---|
| Sentinel-1C, 19 October 2026, coast only | 52.8 m | 31.2 m | 8 |
| The same with Copernicus heights, 90 m | 57.3 m | 20.9 m | 12 |
| Sentinel-2B, 19 October 2026 | 1.8 m | 1.2 m | 20 |
| Landsat 8, 8 July 2021 | 17.5 m | 4.7 m | 9 |

This is one place on earth and one image of each, so it shows that the method works and not how well it
does everywhere. The accepted error is 30 m at first because of the Sentinel-1 result. A map that was
displaced by 5 km was refused in all three tries. Landsat 9 is read by the same code and was not tried. The map
itself has errors too, which these numbers do not show: they say how well the image fits the map.

The map services are in layers, and each file knows only those above it: `map_model.py` (what a source
is), `map_addresses.py` (addresses, and passwords in them), `map_services.py` (what a service says of
itself), `map_pieces.py` (what to ask for a place), `map_sources.py` (the list, and every question), and
`registration.py`. Only `internet.py` opens a connection. A new kind of service needs a reader in
`map_services.py`, a branch in `map_pieces.py` and an answer in `tests/map_server.py`.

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
- **A newer library:** the commands are in `installer/build.ps1` and `installer/linux/build.sh`. Every build stops if a library has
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
GitHub builds the standard and the NVIDIA installer for Windows and the package for Linux servers. It installs each without a network, tests every
plug-in, runs one on a test image, and keeps it as an artifact with `checksums.txt`. GitHub has no
graphics card, so test the NVIDIA and the Linux version on one as well.
