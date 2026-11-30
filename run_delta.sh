#!/usr/bin/env bash
# Run HABITAT on Delta (see docs/05-running-on-delta.md).
#
# Usage, from anywhere, on a Delta login node:
#   ./run_delta.sh                 # run config/config.delta.yaml
#   ./run_delta.sh -n              # dry run; any arguments go to snakemake
#   CONFIG=config/other.yaml ./run_delta.sh
#   CONFIG="config/config.delta.yaml config/tiles.nwt.yaml" ./run_delta.sh
#                                  # several config files, later ones win
#   UPDATE_HABITAT=false ./run_delta.sh   # keep the pinned HABITAT commit
#
# Each run's benchmarks go to benchmarks_dir/<run_id>/ (the UTC start time), so
# repeating a run never overwrites the one before. ./benchmarks.sh shows the
# table of the latest run; add --compare for the latest against the one before.
# A rerun of finished scenes does nothing: add --forcerun process_scene to run them again.
#
# A real run is started inside a tmux session (habitat), since snakemake has
# to keep running on the login node until every Slurm job is done. Detach
# with Ctrl-b d; reattach from the same login node with
#   tmux attach -t habitat
#
# Nothing needs to be activated first: snakemake comes from `uv tool install`
# (~/.local/bin), and every job runs with the venv the build_environment rule builds
# at environment.path in the config.

set -euo pipefail

CONFIG="${CONFIG:-config/config.delta.yaml}"
UPDATE_HABITAT="${UPDATE_HABITAT:-true}"

# Repo root = the directory holding this script, wherever it's checked out.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

# Shared allocation directories stay group-writable.
umask 002

# A virtualenv or conda env activated in this shell would only get in the way.
unset VIRTUAL_ENV CONDA_PREFIX PYTHONPATH PYTHONHOME

export PATH="$HOME/.local/bin:$PATH"

if [[ ! -f HABITAT/full_pipeline.py ]]; then
    echo "Fetching the HABITAT submodule"
    git submodule update --init
fi
if ! command -v uv >/dev/null; then
    echo "Installing uv into ~/.local/bin"
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
if ! command -v snakemake >/dev/null; then
    echo "Installing snakemake + the Slurm executor plugin with uv"
    uv tool install snakemake --with snakemake-executor-plugin-slurm
fi

read -ra CONFIGS <<< "$CONFIG"
CMD=(snakemake --configfile "${CONFIGS[@]}" --profile profiles/delta "$@")

DRY_RUN=false
USER_CONFIG=false
for arg in "$@"; do
    [[ "$arg" == "-n" || "$arg" == "--dry-run" || "$arg" == "--dryrun" ]] && DRY_RUN=true
    [[ "$arg" == "--config" || "$arg" == "-C" ]] && USER_CONFIG=true
done

# Already in tmux, or just a dry run: run here. Only a real run moves HABITAT
# to the latest origin/main, so a dry run never changes the checkout.
if [[ -n "${TMUX:-}" || "$DRY_RUN" == true ]]; then
    if [[ "$DRY_RUN" == false && "$UPDATE_HABITAT" == true ]]; then
        scripts/update_habitat.sh
    fi
    # The run's id (its benchmark folder is benchmarks_dir/<run_id>). Every Slurm job
    # must get the same one, so they write into the same folder. It goes to them as
    # --config run_id=..., which Snakemake passes on to every job; the environment
    # variable is only a fallback, since sbatch may not pass the environment through
    # (SBATCH_EXPORT=NONE, a site default). It is made here rather than before the
    # tmux launch, so that a tmux server started by this script never keeps an old one.
    # The id's format is also in rules/common.smk (RUN_ID) and
    # scripts/benchmark_table.py (RUN_FORMAT, RUN_ID); change them together.
    export HABITAT_RUN_ID="${HABITAT_RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}"
    # Added at the end, as a --config before them would swallow target names.
    # A --config of the caller's own would replace this one (the last --config
    # wins), so then the id travels only in the environment variable.
    if [[ "$USER_CONFIG" == false ]]; then
        CMD+=(--config "run_id=$HABITAT_RUN_ID")
    else
        echo "Note: --config given, so run $HABITAT_RUN_ID reaches the Slurm jobs only through HABITAT_RUN_ID."
    fi
    echo "Running in $REPO_ROOT on $(hostname), run $HABITAT_RUN_ID:"
    echo "  ${CMD[*]}"
    exec "${CMD[@]}"
fi

SESSION="habitat"
if tmux has-session -t "$SESSION" 2>/dev/null; then
    echo "tmux session $SESSION already exists on $(hostname); attaching to it."
    exec tmux attach -t "$SESSION"
fi

echo "Starting tmux session $SESSION on $(hostname)."
echo "Detach with Ctrl-b d; reattach later with: ssh $(hostname) then tmux attach -t $SESSION"
# Re-run this script inside tmux ($TMUX is set there, so it runs snakemake
# directly), then keep a shell open so the output stays readable afterwards.
# The script is named by its full path: "$0" may be relative to a directory
# other than the repo root, where tmux starts.
SELF="$REPO_ROOT/$(basename "${BASH_SOURCE[0]}")"
tmux new-session -d -s "$SESSION" -c "$REPO_ROOT" \
    "$(printf '%q ' env CONFIG="$CONFIG" UPDATE_HABITAT="$UPDATE_HABITAT" "$SELF" "$@"); exec bash"
exec tmux attach -t "$SESSION"
