# Running locally

Every run needs a config file passed with `--configfile`. These are provided:

| Config | Use |
|---|---|
| `config/config.test.yaml` | Smoke test: synthetic scene, untrained model |
| `config/config.demo.yaml` | Real model on a 1 km × 1 km window of Yellowknife, so every step finishes quickly on a laptop |
| `config/config.sample.yaml` | Real model on a free Maxar Open Data scene of Yellowknife |
| `config/config.local.yaml` | Real scenes on this machine (edit the paths first) |

Add `-n` to any command for a dry run that lists the jobs without running them.

## Smoke test

```bash
snakemake --configfile config/config.test.yaml --cores 2
```

On the first run this:

1. builds `.venv-habitat/` (`build_environment`, a few minutes);
2. creates a synthetic 1024×1024, 4-band scene in EPSG:3413, a footprint shapefile for it, and an untrained UNet++ model (`make_test_data`, written to `test_data/`);
3. runs HABITAT on the scene on the CPU (`process_scene`, about a minute).

The result is `results/test/synthetic_scene_final.shp`. Because the model is untrained, the polygons are meaningless; what matters is that the file exists and is georeferenced inside the footprint.

## Model weights

The trained operational model is `ResNet50-UNet++_512_0.5FTL_0.90A_0.75G_0.5CE_3class.pth` (~187 MB), in the public [HABITAT_model_weights](https://drive.google.com/drive/folders/1wnSIv_oDZlFMHtophpVCiaKSC97uvqEQ) Google Drive folder that HABITAT's README links to. The sample, local and Delta configs set `weights_url`, so the `download_model` rule fetches it on the first run. To download it by hand instead:

```bash
mkdir -p data/model_weights
curl -L -o "data/model_weights/ResNet50-UNet++_512_0.5FTL_0.90A_0.75G_0.5CE_3class.pth" \
  "https://drive.usercontent.google.com/download?id=1RW9YmjTa0CiRUJ4-vQraZS2F0rehCA_f&export=download&confirm=t"
```

The other file in that folder (`..._4class.pth`) is an older 4-class model.

## Sample scene: Yellowknife (free imagery)

HABITAT's input imagery is licensed Maxar data, usually obtained through the [Polar Geospatial Center](https://www.pgc.umn.edu/). For testing without it, `config/config.sample.yaml` builds a scene from [Maxar Open Data](https://www.maxar.com/open-data) (CC BY-NC 4.0). It is a 2 km × 2 km window of downtown Yellowknife, NWT, taken by WorldView-3 on 2023-08-08:

```bash
snakemake --configfile config/config.sample.yaml --cores 8
```

The `download_imagery` rule (`scripts/fetch_maxar_open_sample.py`) works as follows:
- it reads just that window from the public cloud-optimized GeoTIFFs, so only about 120 MB is downloaded rather than the full files;
- it pansharpens the Blue, Green, Red and NIR1 bands with the panchromatic band;
- it writes a 4,096 × 4,096 pixel, 0.5 m, 4-band uint16 scene to `data/sample/scenes/`.

HABITAT then runs on it with the real weights, and the polygons go to `results/sample/`.

The scene is close to, but not the same as, the PGC pansharpened scenes HABITAT was trained on: the pansharpening method differs, and the projection is UTM 11N rather than polar stereographic. Use it to check that the workflow and model behave sensibly on real imagery, not to measure accuracy.

To add another sample, add an entry under `maxar_open_samples` in the config, giving the `ms_url` and `pan_url` of an ARD tile and a `lon`/`lat` inside it, and list its name under `scenes`. Event catalogs are at `https://maxar-opendata.s3.amazonaws.com/events/catalog.json`.

### Finding events

Maxar Open Data is organised by event (a wildfire, a flood, ...). `scripts/search_events.py` lists them from the catalog, newest first by the date of their latest imagery:

```bash
.venv-habitat/bin/python scripts/search_events.py recent -n 5   # the 5 most recent events anywhere
.venv-habitat/bin/python scripts/search_events.py arctic        # events reaching 60°N or further north
```

Both print a JSON list, `[]` when nothing matches:

```json
[
  {
    "name": "NWT-Canada-Aug-23",
    "title": "Northwest Territories Fires",
    "bbox": [-119.715, 49.782, -114.247, 62.542],
    "start": "2023-08-08T19:00:54+00:00",
    "end": "2023-08-21T19:06:38+00:00"
  }
]
```

`bbox` is `[west, south, east, north]` in degrees, and `start`/`end` are the dates of the event's earliest and latest imagery (UTC). `arctic` takes `--min-lat` (default 60; the Arctic Circle, 66.56, currently matches no event) and `-n`. An event counts as Arctic if any part of it reaches that latitude, so it may also cover tiles further south. `name` is what `scripts/list_maxar_open_tiles.py --event` takes to turn an event into a config overlay of its tiles. From Python, `get_recent_events(n)` and `get_arctic_events(n, min_lat)` return the same list.

### Choosing events interactively

```bash
./choose_events.sh
```

This asks step by step:

1. Recent events anywhere, or Arctic ones, and how many to list. It shows them numbered, with their imagery dates and latitude range.
2. Which to run, by number (`2`, `1 3` or `1-2`).
3. At most how many tiles per event (Enter for all; a small number for a test).
4. The main config to run with (`config.delta.yaml` is the default on Delta, `config.sample.yaml` elsewhere) and a name for the run. The name sets this run's `scene_dir`, `output_dir` and `benchmarks_dir`, next to the main config's (e.g. `results/<name>`); Enter accepts each, or type another path.

It then lists the tiles, writes `config/tiles.<name>.yaml`, prints the command to run it again later, and offers a dry run, a real run (`./run_delta.sh` with `config.delta.yaml`, which starts tmux; `snakemake --cores N` otherwise) or quit. It needs the HABITAT venv, which `choose_events.sh` finds from the configs' `environment.path` (or set `HABITAT_PYTHON`). The steps below do the same without prompts.

### Running only the most recent events

`scripts/list_maxar_open_tiles.py` turns events into a config overlay: one scene per tile, under `scenes` and `maxar_open_samples`. Since the overlay sets `scenes`, a run with it downloads and processes only those tiles, and leaves alone whatever else is in `scene_dir`. Name the events, or take the newest ones:

```bash
.venv-habitat/bin/python scripts/list_maxar_open_tiles.py --recent 3 --out config/tiles.recent.yaml
.venv-habitat/bin/python scripts/list_maxar_open_tiles.py --arctic 2 --out config/tiles.arctic.yaml
.venv-habitat/bin/python scripts/list_maxar_open_tiles.py --event NWT-Canada-Aug-23 Iceland-Volcano_Eruption-Dec-2023 --out config/tiles.mine.yaml
```

Then pass the overlay after the main config:

```bash
snakemake --configfile config/config.sample.yaml config/tiles.recent.yaml --cores 8
```

On Delta: `CONFIG="config/config.delta.yaml config/tiles.recent.yaml" ./run_delta.sh`.

Events can be large (Cyclone-Ditwah-Sri-Lanka-Nov-2025 has 242 tiles), so for a test add `--limit N` to keep at most N tiles per event. `--max-cloud` and `--min-data` filter acquisitions as before. Listing a large event's tiles takes up to a minute. The overlay is a snapshot: rerun the script to pick up events published since. Tiles from 4-band GeoEye-1 imagery work as well as 8-band WorldView.

## Real scenes

Edit `config/config.local.yaml`:

```yaml
scene_dir: data/scenes            # input Maxar GeoTIFFs (4+ bands; HABITAT uses bands 2-4)
scene_suffix: .tif
# scenes: [scene_a, scene_b]      # optional; default is every *.tif in scene_dir

footprint: data/footprints/footprints.shp   # S_FILENAME column = scene file name; null to skip clipping
no_data_value: 0                            # used only when footprint is null

weights: data/model_weights/<name>.pth      # pickled torch model from HABITAT's model_train.py
output_dir: results/local
# benchmarks_dir: benchmarks      # optional; where each step's timing goes (default benchmarks/)

device: cpu          # or mps on Apple silicon
threads_per_scene: 4

model:               # must match how the weights were trained
  size: 512
  overlap: 0.5
  classes: 3
  encoder: resnet50
```

Then:

```bash
snakemake --configfile config/config.local.yaml --cores 4
```

`--cores` caps the total CPU threads. Each scene uses `threads_per_scene` of them, so `--cores 8` with `threads_per_scene: 4` runs two scenes at once.

!!! note
    Each scene's footprint is looked up in the footprint shapefile by its file name (`S_FILENAME`). A scene that is missing from the shapefile fails.

## Parameters and required files

`config/config.schema.yaml` defines every config key: its type, its default, whether it is required, and what it means. It is a [JSON Schema](https://json-schema.org/), and the Snakefile validates each config against it before running (`snakemake.utils.validate`). A misspelled or unknown key, a value of the wrong type, or a missing required key stops the run with a message naming the key, and keys left out get the schema's defaults.

Only `environment.path`, `scene_dir`, `output_dir` and `weights` are required. The files a run reads are:

| File | Config key | Requirements |
|---|---|---|
| Scenes | `scene_dir`, `scene_suffix`, `scenes` | GeoTIFFs with at least 4 bands (Blue, Green, Red, NIR; HABITAT uses bands 2-4), with a CRS and geotransform |
| Model weights | `weights` (or `weights_url`) | A whole pickled torch model trained with the settings under `model` |
| Footprints (optional) | `footprint` | Shapefile with an `S_FILENAME` attribute equal to each scene's file name |

The schema is also meant for tools that launch this workflow, such as the PDG generic pipeline, so they can find out what to ask for without reading the Snakefile:

- `x-role` marks keys that are files or directories (`input-file`, `input-dir`, `input-list`, `output-dir`), and `x-format` gives an input's format.
- `x-workflow` describes the workflow as a whole: the command to run it, each scene's input and output paths, the resources a scene's job needs, and HABITAT settings that are fixed in its code and so cannot be configured (`fixed_in_habitat`).

JSON Schema validators ignore these `x-` keys.

When adding a config key, add it to the schema too, or the run will reject it.

## Outputs

| Path | Contents |
|---|---|
| `<output_dir>/<scene>_final.shp` (+ `.dbf`, `.shx`, `.prj`, `.cpg`) | Infrastructure polygons with a `class` attribute |
| `logs/process_scene/<scene>.log` | HABITAT's output for the scene, starting with the HABITAT commit used |
| `<benchmarks_dir>/<run_id>/process_scene/<scene>.tsv` | Runtime for the scene (`s` column, in seconds). `<run_id>` is the UTC time the run started, e.g. `20261026T153045Z` |
| `<benchmarks_dir>/<run_id>/<rule>.tsv`, `<benchmarks_dir>/<run_id>/<rule>/<scene>.tsv` | The same for every other step: `build_environment`, `download_model`, `make_test_data`, `download_imagery` |
| `<benchmarks_dir>/<run_id>/run.json` | What the run was: start and end time, status, config, HABITAT and workflow commits, scenes |
| `logs/build_environment.log` | Environment build output |

HABITAT deletes its intermediate rasters (clipped, stitched, morphed, georeferenced) once a scene is done.

Snakemake skips scenes whose output already exists, so an interrupted run can just be started again. To redo one scene, delete its `_final.shp` or pass `--forcerun process_scene` with that output as the target.

## Using the benchmarks

Every step writes a Snakemake benchmark file into `<benchmarks_dir>/<run_id>/` (`benchmarks_dir` defaults to `benchmarks/` in the checkout; `run_id` is the UTC time the run started). Each run has its own folder, so repeating a run never overwrites the one before. Snakemake skips scenes that are already done, so to measure the same inputs again, add `--forcerun process_scene` (or delete the outputs). The `s` column is the wall time in seconds. The memory, I/O and CPU-load columns are `NA` on macOS, so don't rely on them locally; on Delta, Slurm's accounting is the better source anyway ([Benchmarks and job statistics](05-running-on-delta.md#benchmarks-and-job-statistics)).

To see every step of the latest run in one table (it also writes `<benchmarks_dir>/<run_id>/summary.tsv`):

```bash
python3 scripts/benchmark_table.py --config config/config.sample.yaml
```

`--list` lists the runs, `--run <run_id>` shows one (the start of the id is enough), and `--compare` sets the latest run against the one before, step by step. These are described under [Benchmarks and job statistics](05-running-on-delta.md#benchmarks-and-job-statistics).

The runtimes in `<benchmarks_dir>/<run_id>/process_scene/` are the basis for estimating GPU-hours on Delta. To combine those of one run:

```bash
cat benchmarks/<run_id>/process_scene/*.tsv | awk '$1!="s" {n++; s+=$1} END {printf "%d scenes, mean %.0f s\n", n, s/n}'
```
