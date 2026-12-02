"""Pipeline diagrams for the docs: Snakemake's rule graph, labelled with where each step runs.

For each config below, this runs

    snakemake --configfile <config> --rulegraph mermaid-js

and rewrites the graph with one box per rule, labelled with where the rule runs on Delta
and roughly how long it takes:

- `localrule: True` in the rule files            -> login node
- the rule's resources in profiles/delta/config.yaml
  (set-resources over default-resources)         -> GPU job (A40) or CPU job
- STEP_TIMES below                               -> rough time

The graph goes to docs/diagrams/<name>.mmd, and into every Markdown file that has a
block between `<!-- rulegraph:<name> -->` and `<!-- /rulegraph -->` (docs/index.md,
README.md, docs/02-running-locally.md). Run it from the repository folder after changing
a rule, a config below or the profile:

    python3 scripts/rulegraph_docs.py           # write the diagrams and the doc blocks
    python3 scripts/rulegraph_docs.py --check   # exit 1 if any of them is out of date (CI)

Needs `snakemake` on PATH and the HABITAT submodule checked out (the Snakefile reads its
commit). `--rulegraph` shows only the rules a config needs, whether or not their outputs
exist already, hence one diagram per config.
"""

import argparse
import difflib
import os
import re
import shutil
import subprocess
import sys

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Diagram name -> config it is drawn for.
DIAGRAMS = {
    "sample": "config/config.sample.yaml",
    "test": "config/config.test.yaml",
}
DIAGRAM_DIR = "docs/diagrams"
PROFILE = "profiles/delta/config.yaml"
RULE_FILES = ["Snakefile", "rules"]
# Files whose rulegraph blocks are kept in sync.
DOC_FILES = ["README.md", "docs/index.md", "docs/02-running-locally.md"]

# Rough time per step, from the runs measured on Delta (docs/05-running-on-delta.md,
# "Measured on Delta"). Update them together; a rule left out gets no time.
STEP_TIMES = {
    "build_environment": "~5 min first time, seconds after",  # 299 s from scratch, 15 s with the venv in place
    "download_model": "~20 s",  # 18 s
    "download_imagery": "~1 min per sample",  # 44 s, Yellowknife
    "process_scene": "0.5–5 min per scene",  # 29 to 310 s, 23 scenes
}

TARGET = "all"

# Box colours by where the rule runs.
CLASS_DEFS = {
    "target": "fill:#eeeeee,stroke:#666666,color:#222222",
    "login": "fill:#fff3c4,stroke:#b38f00,color:#222222",
    "cpu": "fill:#d6ecff,stroke:#1f6fb2,color:#222222",
    "gpu": "fill:#d9f2d9,stroke:#2e8b2e,color:#222222",
}

BLOCK_RE = re.compile(r"(<!-- rulegraph:(\w+) -->\n)(.*?)(<!-- /rulegraph -->)", re.S)


def local_rules():
    """Rules marked `localrule: True` in the Snakefile and rules/*.smk."""
    paths = []
    for entry in RULE_FILES:
        path = os.path.join(REPO, entry)
        if os.path.isdir(path):
            paths += sorted(os.path.join(path, f) for f in os.listdir(path) if f.endswith(".smk"))
        else:
            paths.append(path)
    found = set()
    for path in paths:
        with open(path) as fh:
            text = fh.read()
        # A rule's body is everything up to the next line that isn't indented.
        for m in re.finditer(r"^rule (\w+):\n((?:[ \t].*\n|\n)*)", text, re.M):
            if re.search(r"^\s+localrule:\s*True\b", m.group(2), re.M):
                found.add(m.group(1))
    return found


def where(rule, profile, local):
    """(class, label) saying where a rule runs on Delta."""
    if rule == TARGET:
        return "target", "default target"
    if rule in local:
        return "login", "login node"
    res = dict(profile.get("default-resources") or {})
    res.update((profile.get("set-resources") or {}).get(rule) or {})
    partition = str(res.get("slurm_partition", ""))
    if res.get("gpu"):
        m = re.match(r"gpu([A-Z]+\d+)", partition)
        return "gpu", f"GPU job ({m.group(1)})" if m else "GPU job"
    if partition.startswith("gpu"):
        # No entry of its own: falls back to the GPU defaults (see the profile).
        return "gpu", f"Slurm job on {partition}, no GPU requested"
    return "cpu", "CPU job"


def rulegraph(configfile):
    """Rule names and (from, to) edges of Snakemake's rule graph for a config."""
    snakemake = shutil.which("snakemake")
    if not snakemake:
        sys.exit("snakemake is not on PATH")
    run = subprocess.run([snakemake, "--configfile", configfile, "--rulegraph", "mermaid-js"],
                         cwd=REPO, capture_output=True, text=True)
    if run.returncode != 0:
        sys.exit(f"snakemake --rulegraph failed for {configfile}:\n{run.stderr}")
    names = dict(re.findall(r"^\s*(id\d+)\[(\w+)\]\s*$", run.stdout, re.M))
    edges = re.findall(r"^\s*(id\d+)\s*-->\s*(id\d+)\s*$", run.stdout, re.M)
    if not names:
        sys.exit(f"No rules in snakemake's rule graph for {configfile}:\n{run.stdout}")
    return set(names.values()), {(names[a], names[b]) for a, b in edges}


def order(rules, edges):
    """Rules with every rule after the ones it needs, ties by name, so the output is stable."""
    done, out = set(), []
    while len(out) < len(rules):
        ready = sorted(r for r in rules - done if all(a in done for a, b in edges if b == r))
        if not ready:
            sys.exit("The rule graph has a cycle")
        out.append(ready[0])
        done.add(ready[0])
    return out


def mermaid(configfile, profile, local):
    rules, edges = rulegraph(configfile)
    rules = order(rules, edges)
    lines = [
        "flowchart TB",
        f"    %% Generated by scripts/rulegraph_docs.py from the rule graph of {configfile}",
        "    %% and profiles/delta/config.yaml. Don't edit by hand; run the script.",
    ]
    classes = {}
    for rule in rules:
        cls, place = where(rule, profile, local)
        classes.setdefault(cls, []).append(rule)
        label = " · ".join([place] + ([STEP_TIMES[rule]] if rule in STEP_TIMES else []))
        lines.append(f'    {rule}["<b>{rule}</b><br/>{label}"]')
    position = {r: i for i, r in enumerate(rules)}
    for a, b in sorted(edges, key=lambda e: (position[e[1]], position[e[0]])):
        lines.append(f"    {a} --> {b}")
    for cls, style in CLASS_DEFS.items():
        if cls in classes:
            lines.append(f"    classDef {cls} {style}")
            lines.append(f"    class {','.join(classes[cls])} {cls}")
    return "\n".join(lines) + "\n"


def doc_block(graph):
    return f"```mermaid\n{graph}```\n"


def update_docs(graphs):
    """New text of each doc file, with its rulegraph blocks replaced."""
    out = {}
    for path in DOC_FILES:
        with open(os.path.join(REPO, path)) as fh:
            text = fh.read()

        def replace(m):
            if m.group(2) not in graphs:
                sys.exit(f"{path}: no diagram called {m.group(2)!r} (known: {', '.join(graphs)})")
            return m.group(1) + doc_block(graphs[m.group(2)]) + m.group(4)

        out[path] = BLOCK_RE.sub(replace, text)
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true",
                        help="don't write anything; exit 1 if a diagram or doc block is out of date")
    args = parser.parse_args()

    with open(os.path.join(REPO, PROFILE)) as fh:
        profile = yaml.safe_load(fh)
    local = local_rules()

    graphs = {name: mermaid(cfg, profile, local) for name, cfg in DIAGRAMS.items()}
    wanted = {os.path.join(DIAGRAM_DIR, f"{name}.mmd"): g for name, g in graphs.items()}
    wanted.update(update_docs(graphs))

    stale = []
    for path, new in wanted.items():
        full = os.path.join(REPO, path)
        old = open(full).read() if os.path.exists(full) else ""
        if old == new:
            continue
        stale.append(path)
        if args.check:
            sys.stdout.writelines(difflib.unified_diff(
                old.splitlines(True), new.splitlines(True), f"a/{path}", f"b/{path}"))
        else:
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as fh:
                fh.write(new)
            print(f"wrote {path}")

    if args.check and stale:
        print("\nOut of date: " + ", ".join(stale)
              + "\nRun `python3 scripts/rulegraph_docs.py` and commit the result.", file=sys.stderr)
        return 1
    if not stale:
        print("Diagrams are up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
