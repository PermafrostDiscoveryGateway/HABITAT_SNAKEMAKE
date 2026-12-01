"""List Maxar Open Data events: the most recent ones, or those in the Arctic.

Maxar's Open Data Program (https://www.maxar.com/open-data, CC BY-NC 4.0)
groups its imagery by event (a wildfire, a flood, ...). The bucket's STAC
catalog (events/catalog.json) links to one collection per event, and each
collection gives the event's bounding box and the date range of its imagery.
This reads only those collections, not the tiles, so it takes a second or two.

An event's name is what list_maxar_open_tiles.py takes as --event:
    python scripts/search_events.py recent -n 5
    python scripts/search_events.py arctic
    python scripts/list_maxar_open_tiles.py --event <name> --out config/tiles.<name>.yaml

Events are sorted newest first by the date of their latest imagery: many
events also include imagery from before the event, sometimes years earlier.

Can also be imported:
    from search_events import get_recent_events, get_arctic_events
"""

import argparse
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

CATALOG = "https://maxar-opendata.s3.amazonaws.com/events/catalog.json"

# Latitude an event must reach to count as Arctic. The Arctic Circle (66.56)
# would leave out the northern boreal and permafrost regions HABITAT maps, such
# as Yellowknife (62.5); 60 is the usual southern edge of "the North" in Canada.
ARCTIC_MIN_LAT = 60.0


def _get_json(url):
    with urllib.request.urlopen(url) as r:
        return json.load(r)


def _parse_date(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _event(url, collection):
    bboxes = collection["extent"]["spatial"]["bbox"]
    start, end = collection["extent"]["temporal"]["interval"][0]
    return {
        "name": url.rsplit("/", 2)[-2],
        "title": collection.get("title") or collection["id"],
        # [west, south, east, north] covering every bbox the collection lists.
        "bbox": [min(b[0] for b in bboxes), min(b[1] for b in bboxes),
                 max(b[2] for b in bboxes), max(b[3] for b in bboxes)],
        "start": _parse_date(start),
        "end": _parse_date(end),
    }


def get_events():
    """Every event in the catalog, newest first (by its latest imagery)."""
    catalog = _get_json(CATALOG)
    base = CATALOG.rsplit("/", 1)[0] + "/"
    urls = [base + link["href"].removeprefix("./")
            for link in catalog["links"] if link["rel"] == "child"]
    with ThreadPoolExecutor(16) as pool:
        events = list(pool.map(lambda u: _event(u, _get_json(u)), urls))
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(events, reverse=True, key=lambda e: e["end"] or e["start"] or oldest)


def get_recent_events(n=10):
    """The n events with the most recent imagery."""
    return get_events()[:n]


def get_arctic_events(n=None, min_lat=ARCTIC_MIN_LAT):
    """Events reaching min_lat or further north, newest first; n limits them.

    An event counts if any part of its bounding box is that far north, so an
    event can also cover tiles further south (NWT-Canada-Aug-23 reaches down to
    British Columbia).
    """
    events = [e for e in get_events() if e["bbox"][3] >= min_lat]
    return events[:n] if n else events


def parse_args():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    recent = sub.add_parser("recent", help="the most recent events anywhere")
    recent.add_argument("-n", type=int, default=10, help="how many (default 10)")
    arctic = sub.add_parser("arctic", help="events reaching --min-lat or further north")
    arctic.add_argument("-n", type=int, help="at most this many (default all)")
    arctic.add_argument("--min-lat", type=float, default=ARCTIC_MIN_LAT,
                        help="latitude an event must reach (default %(default)s)")
    for s in (recent, arctic):
        s.add_argument("--json", action="store_true", help="print JSON instead of a table")
    return p.parse_args()


def main():
    args = parse_args()
    if args.command == "recent":
        events = get_recent_events(args.n)
    else:
        events = get_arctic_events(args.n, args.min_lat)
    if args.json:
        json.dump(events, sys.stdout, indent=2, default=lambda d: d.isoformat())
        print()
        return
    if not events:
        print("No events found", file=sys.stderr)
        return
    print("%-45s %-10s %-10s  %s" % ("name (--event)", "from", "to", "bbox W S E N"))
    for e in events:
        print("%-45s %-10s %-10s  %s" % (
            e["name"],
            e["start"].date() if e["start"] else "?",
            e["end"].date() if e["end"] else "?",
            " ".join("%.2f" % x for x in e["bbox"])))


if __name__ == "__main__":
    main()
