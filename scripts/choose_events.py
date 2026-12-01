"""Pick Maxar Open Data events at prompts, write their config, and run it.

Asks, in order:
  1. recent events anywhere, or Arctic ones, and how many to list;
  2. which of the listed events to run (by number);
  3. at most how many tiles per event (Enter for all);
  4. the main config to run with, and a name for this run, which sets the
     folders for its scenes, results and benchmarks;
then lists the events' tiles, writes config/tiles.<name>.yaml (the same overlay
list_maxar_open_tiles.py writes, plus those folders), and offers a dry run or a
real run of it: ./run_delta.sh for config/config.delta.yaml, snakemake otherwise.

Run it from the repo with the HABITAT venv's python (./choose_events.sh finds it):
    ./choose_events.sh
"""

import glob
import os
import re
import shlex
import socket
import subprocess
import sys

import yaml

from list_maxar_open_tiles import events_tiles, write_overlay
from search_events import ARCTIC_MIN_LAT, get_arctic_events, get_recent_events

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DELTA_CONFIG = "config/config.delta.yaml"


def ask(prompt, default=None, check=None):
    """Ask until check(answer) returns a value that isn't None; Enter gives default."""
    suffix = " [%s]" % default if default not in (None, "") else ""
    while True:
        answer = input("%s%s: " % (prompt, suffix)).strip()
        if not answer and default is not None:
            answer = str(default)
        value = check(answer) if check else answer
        if value is not None and value != "":
            return value
        print("  Please answer again.")


def positive_int(s):
    return int(s) if s.isdigit() and int(s) > 0 else None


def choice(options):
    """check() for a pick of one option by number."""
    return lambda s: options[int(s) - 1] if s.isdigit() and 1 <= int(s) <= len(options) else None


def numbers(count):
    """check() for a pick of several numbers: '1 3', '1,3', '2-4'."""
    def check(s):
        picked = []
        for part in re.split(r"[,\s]+", s):
            m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
            if not m:
                return None
            lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
            if not 1 <= lo <= hi <= count:
                return None
            picked += [i for i in range(lo, hi + 1) if i not in picked]
        return picked or None
    return check


def menu(title, options, default=1):
    print(title)
    for i, label in enumerate(options, 1):
        print("  %d) %s" % (i, label))
    return ask("Choose", default, choice(options))


def pick_events():
    kind = menu("Which events?", ["recent, anywhere", "Arctic (reaching %g°N)" % ARCTIC_MIN_LAT])
    n = ask("How many to list", 10, positive_int)
    print("Reading the Maxar Open Data catalog...")
    events = get_recent_events(n) if kind.startswith("recent") else get_arctic_events(n)
    if not events:
        raise SystemExit("No events found.")
    print("\n  #  %-42s %-24s  %s" % ("event", "imagery", "lat"))
    for i, e in enumerate(events, 1):
        print("%3d  %-42s %s to %s  %.1f to %.1f" % (
            i, e["name"], (e["start"] or "?")[:10], (e["end"] or "?")[:10],
            e["bbox"][1], e["bbox"][3]))
    print()
    picked = ask("Events to run, by number (e.g. 1 3, or 1-2)", None, numbers(len(events)))
    return [events[i - 1]["name"] for i in picked]


def default_dirs(base, name):
    """The main config's folders, with this run's name in place of the last part.

    Scenes go to <data>/<name>/scenes: data/scenes and data/sample/scenes both
    give data/<name>/scenes.
    """
    def sibling(path):
        return os.path.join(os.path.dirname(path.rstrip("/")), name)
    scene_dir = base["scene_dir"].rstrip("/")
    if os.path.basename(scene_dir) == "scenes":
        root = os.path.dirname(scene_dir)                   # data, or data/sample
        if os.path.basename(root) != "data" and os.path.dirname(root):
            root = os.path.dirname(root)                    # data/sample -> data
        scene_dir = os.path.join(root, name, "scenes")
    else:
        scene_dir = sibling(scene_dir)
    bench = base.get("benchmarks_dir")
    return {
        "scene_dir": scene_dir,
        "output_dir": sibling(base["output_dir"]),
        "benchmarks_dir": sibling(bench) if bench else os.path.join("benchmarks", name),
    }


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def main():
    os.chdir(REPO)
    print(__doc__.splitlines()[0] + "\n")
    events = pick_events()
    limit = ask("At most how many tiles per event (Enter for all)", "all",
                lambda s: "all" if s == "all" else positive_int(s))
    limit = None if limit == "all" else limit

    configs = sorted(glob.glob("config/config.*.yaml"))
    configs = [c for c in configs if not c.endswith(".schema.yaml")]
    on_delta = "delta" in socket.gethostname() or os.path.isdir("/projects/biyc")
    usual = DELTA_CONFIG if on_delta else "config/config.sample.yaml"
    base_path = menu("\nMain config to run with?", configs,
                     configs.index(usual) + 1 if usual in configs else 1)
    with open(base_path) as f:
        base = yaml.safe_load(f)

    name = ask("Name for this run", slug(events[0]) + ("-and-more" if len(events) > 1 else ""),
               lambda s: slug(s) or None)
    out = "config/tiles.%s.yaml" % name
    dirs = {key: ask("  " + key, value) for key, value in default_dirs(base, name).items()}
    if os.path.exists(out) and ask("%s exists. Replace it? (y/n)" % out, "n",
                                   lambda s: s.lower()[:1] if s.lower()[:1] in "yn" else None) != "y":
        raise SystemExit("Left %s as it was." % out)

    print("\nListing the events' tiles (up to a minute per large event)...", flush=True)
    tiles = events_tiles(events, limit=limit)
    if not tiles:
        raise SystemExit("No tiles left after filtering (cloud <= 10%, data >= 80%).")
    write_overlay(out, events, tiles, extra=dirs)

    configs_arg = "%s %s" % (base_path, out)
    if base_path == DELTA_CONFIG:
        cmd = ["./run_delta.sh"]
        env = dict(os.environ, CONFIG=configs_arg)
        shown = "CONFIG=%s ./run_delta.sh" % shlex.quote(configs_arg)
    else:
        cores = ask("CPU cores for snakemake", os.cpu_count() or 1, positive_int)
        cmd = ["snakemake", "--configfile", base_path, out, "--cores", str(cores)]
        env = dict(os.environ)
        shown = shlex.join(cmd)
    print("\n%d tiles from %d event(s). To run it yourself later:\n  %s\n"
          % (len(tiles), len(events), shown))

    while True:
        action = menu("What next?", ["dry run (-n)", "run", "quit"])
        if action == "quit":
            return
        if action == "run":
            sys.stdout.flush()
            # Hand the terminal over (run_delta.sh attaches to tmux).
            os.execvpe(cmd[0], cmd, env)
        if subprocess.run(cmd + ["-n"], env=env).returncode != 0:
            print("\nThe dry run failed (see the error above); a real run would fail the same way."
                  "\nYou can edit %s and dry run again." % out)
        print()


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        sys.exit(1)
