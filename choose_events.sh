#!/usr/bin/env bash
# Pick Maxar Open Data events at prompts, write their config overlay, and run it
# (scripts/choose_events.py; docs/02-running-locally.md, "Choosing events
# interactively"). Needs the HABITAT venv, which the build_environment rule
# builds on a config's first real run: this uses the first one it finds at a
# config's environment.path, or $HABITAT_PYTHON if set.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
export PATH="$HOME/.local/bin:$PATH"   # snakemake from `uv tool install`, as run_delta.sh

PYTHON="${HABITAT_PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
    for config in config/config.*.yaml; do
        # environment:\n  path: <dir>
        env_dir=$(awk '/^environment:/ {e=1; next} e && /^[^ #]/ {e=0} e && $1 == "path:" {print $2; exit}' "$config")
        if [[ -n "$env_dir" && -x "$env_dir/bin/python" ]]; then
            PYTHON="$env_dir/bin/python"
            break
        fi
    done
fi
if [[ -z "$PYTHON" ]]; then
    echo "No HABITAT venv found. Run a config once to build it (on Delta: ./run_delta.sh)," >&2
    echo "or set HABITAT_PYTHON to a python with pyproj and PyYAML." >&2
    exit 1
fi

exec "$PYTHON" scripts/choose_events.py "$@"
