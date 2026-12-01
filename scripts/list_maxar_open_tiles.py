"""Write a config overlay that runs every tile of one or more Maxar Open Data events.

Maxar's Open Data Program (https://www.maxar.com/open-data, CC BY-NC 4.0)
publishes each event as Analysis-Ready Data: a grid of ~5 km square tiles,
each with an 8-band multispectral COG, a panchromatic COG and a STAC item
(JSON) giving its bounds, cloud cover and data area. This lists the items
under events/<event>/ard/ in the public bucket, keeps one acquisition per
tile (least cloud, then most data, then nearest nadir), and writes a YAML
file with `scenes` and `maxar_open_samples` entries that cover each whole
tile. The download_imagery rule then builds one scene per tile and each
becomes its own process_scene job.

Use it as a second config file after your usual one; its keys replace
`scenes` and add to `maxar_open_samples`:
    python scripts/list_maxar_open_tiles.py --event NWT-Canada-Aug-23 \
        --out config/tiles.nwt.yaml
    snakemake --configfile config/config.delta.yaml config/tiles.nwt.yaml ...

Since the overlay sets `scenes`, a run with it processes only these tiles, not
everything already in scene_dir. Instead of naming events, take the newest ones
from the catalog (scripts/search_events.py):
    python scripts/list_maxar_open_tiles.py --recent 3 --out config/tiles.recent.yaml
    python scripts/list_maxar_open_tiles.py --arctic 2 --out config/tiles.arctic.yaml

Needs pyproj and PyYAML (both in the HABITAT environment).
"""

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import yaml
from pyproj import Transformer

from search_events import ARCTIC_MIN_LAT, get_arctic_events, get_recent_events

BUCKET = "https://maxar-opendata.s3.amazonaws.com"
S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
# events/<event>/ard/<utm zone>/<quadkey>/<yyyy-mm-dd>/<catalog id>.json
ITEM_KEY = re.compile(r"/ard/\d+/\d+/\d{4}-\d{2}-\d{2}/[0-9A-Fa-f]+\.json$")


def parse_args():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--event", nargs="+",
                       help="event folder(s) in the bucket, e.g. NWT-Canada-Aug-23")
    which.add_argument("--recent", type=int, metavar="N",
                       help="the N events with the most recent imagery")
    which.add_argument("--arctic", type=int, metavar="N",
                       help="the N most recent events reaching --min-lat")
    p.add_argument("--min-lat", type=float, default=ARCTIC_MIN_LAT,
                   help="latitude for --arctic (default %(default)s)")
    p.add_argument("--out", required=True, help="YAML file to write")
    p.add_argument("--bbox", type=float, nargs=4, metavar=("W", "S", "E", "N"),
                   help="only tiles whose centre is in this lon/lat box")
    p.add_argument("--max-cloud", type=float, default=10,
                   help="skip acquisitions with more cloud than this percent (default 10)")
    p.add_argument("--min-data", type=float, default=80,
                   help="skip acquisitions covering less than this percent of the tile "
                        "(default 80; the fetch step needs at least 50)")
    p.add_argument("--limit", type=int, help="keep at most this many tiles per event")
    return p.parse_args()


def list_keys(prefix):
    """All object keys under prefix in the public bucket (ListObjectsV2)."""
    keys, token = [], None
    while True:
        query = {"list-type": "2", "prefix": prefix}
        if token:
            query["continuation-token"] = token
        with urllib.request.urlopen(BUCKET + "/?" + urllib.parse.urlencode(query)) as r:
            root = ET.fromstring(r.read())
        keys += [c.findtext(S3_NS + "Key") for c in root.iter(S3_NS + "Contents")]
        token = root.findtext(S3_NS + "NextContinuationToken")
        if not token:
            return keys


@lru_cache
def to_lonlat(epsg):
    return Transformer.from_crs(epsg, 4326, always_xy=True)


def fetch_item(key):
    with urllib.request.urlopen(BUCKET + "/" + key) as r:
        return key, json.load(r)


def scene_entry(key, item):
    props = item["properties"]
    left, bottom, right, top = props["proj:bbox"]
    res = 0.5  # output pixel size used by fetch_maxar_open_sample.py
    # Centre of the tile in lon/lat; the fetch script projects it back. Stay a
    # pixel inside the edges so the round trip can't push the window outside.
    lon, lat = to_lonlat(props["proj:epsg"]).transform((left + right) / 2, (bottom + top) / 2)
    size_m = min(right - left, top - bottom) - 2 * res
    tile_km2 = (right - left) * (top - bottom) / 1e6
    base = BUCKET + "/" + key[:-len(".json")]
    return {
        "quadkey": props["quadkey"],
        "name": "%s_%s_%s" % (props["quadkey"], props["platform"].lower(),
                              props["datetime"][:10].replace("-", "")),
        "cloud": props.get("tile:clouds_percent", 0),
        "data": 100 * props.get("tile:data_area", tile_km2) / tile_km2,
        "off_nadir": props.get("view:off_nadir", 0),
        "sample": {
            "ms_url": base + "-ms.tif",
            "pan_url": base + "-pan.tif",
            "lon": round(lon, 6),
            "lat": round(lat, 6),
            "size_m": int(size_m),
        },
    }


def event_tiles(event, max_cloud=10, min_data=80, bbox=None, limit=None):
    """The chosen tiles of one event: one acquisition per tile, after filtering."""
    prefix = "events/%s/ard/" % event
    keys = [k for k in list_keys(prefix) if ITEM_KEY.search(k)]
    if not keys:
        print("%s: no ARD items under %s/%s" % (event, BUCKET, prefix), file=sys.stderr)
        return []
    with ThreadPoolExecutor(16) as pool:
        entries = [scene_entry(k, item) for k, item in pool.map(fetch_item, keys)]
    print("%s: %d acquisitions over %d tiles" % (
        event, len(entries), len({e["quadkey"] for e in entries})), file=sys.stderr)

    entries = [e for e in entries if e["cloud"] <= max_cloud and e["data"] >= min_data]
    if bbox:
        w, s, e_, n = bbox
        entries = [e for e in entries
                   if w <= e["sample"]["lon"] <= e_ and s <= e["sample"]["lat"] <= n]

    best = {}
    for e in sorted(entries, key=lambda e: (e["cloud"], -e["data"], e["off_nadir"])):
        best.setdefault(e["quadkey"], e)
    chosen = sorted(best.values(), key=lambda e: e["name"])[:limit]
    for e in chosen:
        print("  %-32s cloud %3.0f%%  data %3.0f%%" % (e["name"], e["cloud"], e["data"]),
              file=sys.stderr)
    return chosen


def events_tiles(events, **filters):
    """The chosen tiles of several events (event_tiles' filters apply to each)."""
    # Two events can image the same tile on the same day; keep one scene per name.
    chosen = {}
    for event in events:
        for e in event_tiles(event, **filters):
            chosen.setdefault(e["name"], e)
    return list(chosen.values())


def write_overlay(path, events, tiles, extra=None):
    """Write the config overlay for these tiles; extra keys (e.g. output_dir) go last."""
    overlay = {
        "scenes": [e["name"] for e in tiles],
        "maxar_open_samples": {e["name"]: e["sample"] for e in tiles},
        # A main config's footprint shapefile lists its own scenes' file names,
        # never these tiles, so it would only make process_scene fail. The
        # fetched windows mark pixels without data as 0 (no_data_value) instead.
        "footprint": None,
    }
    overlay.update(extra or {})
    header = ("# Generated by scripts/list_maxar_open_tiles.py from Maxar Open Data\n"
              "# (CC BY-NC 4.0) event(s) %s:\n"
              "# %d whole ~5 km tiles, one scene each.\n"
              "# Pass after the main config: --configfile <main>.yaml %s\n"
              % (", ".join(events), len(tiles), path))
    with open(path, "w") as f:
        f.write(header)
        yaml.safe_dump(overlay, f, sort_keys=False, width=200)
    print("Wrote %d tiles to %s" % (len(tiles), path), file=sys.stderr)


def main():
    args = parse_args()
    if args.event:
        events = args.event
    elif args.recent:
        events = [e["name"] for e in get_recent_events(args.recent)]
    else:
        events = [e["name"] for e in get_arctic_events(args.arctic, args.min_lat)]
    if not events:
        raise SystemExit("No events found")
    print("Events: %s" % ", ".join(events), file=sys.stderr)

    tiles = events_tiles(events, max_cloud=args.max_cloud, min_data=args.min_data,
                         bbox=args.bbox, limit=args.limit)
    if not tiles:
        raise SystemExit("No tiles left after filtering")
    write_overlay(args.out, events, tiles)


if __name__ == "__main__":
    main()
