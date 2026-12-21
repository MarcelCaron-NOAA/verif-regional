
#!/usr/bin/env bash
# EVS CAM precipitation verification, single case.
set -eo pipefail
export TIMEFORMAT='METplus elapsed %3R s (user %3U, system %3S)'

if [[ $# -ne 1 || ! -f "$1" ]]; then
    echo "Usage: run_precip.sh MANIFEST.json" >&2
    exit 2
fi

manifest="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
runner_dir="$(cd "$(dirname "$0")" && pwd)"
run_dir="$(dirname "$manifest")"

if [[ -n "${VR_ENV_SETUP:-}" ]]; then
    source "$VR_ENV_SETUP"
fi

set -u

# Export manifest fields safely, without evaluating JSON as shell code.
env_file="$run_dir/precip_manifest.env"

python3 - "$manifest" "$env_file" <<'PY'
import json
import shlex
import sys
from pathlib import Path

info = json.loads(Path(sys.argv[1]).read_text())

keys = {
    "VR_RUN_DIR": "run_dir",
    "VR_EVS_ROOT": "evs_root",
    "VR_MODEL": "model",
    "VR_MODEL_ID": "forecast_id",
    "VR_INIT_DATE": "init_date",
    "VR_CYCLE": "cycle",
    "VR_VDATE": "vdate",
    "VR_VHOUR": "vhour",
    "VR_FHR": "fhr",
    "VR_ACC": "accumulation",
    "VR_OBS_ACC": "obs_acc",
    "VR_STATISTIC": "statistic",
    "VR_FCST_ROOT": "forecast_stage_root",
    "VR_NEST": "domain",
    "VR_OBS_TYPE": "obs_type",
    "VR_OBS_ROOT": f"{info['obs_type']}_stage_root",
}

with open(sys.argv[2], "w") as out:
    for name, key in keys.items():
        out.write(
            f"export {name}={shlex.quote(str(info[key]))}\n"
        )
    member = info.get("member")
    if member is not None:
        out.write(f"export mem={shlex.quote(str(member))}\n")
PY

source "$env_file"

case "$VR_MODEL" in
    rrfs|hrrr|rrfsmem) ;;
    *) echo "ERROR: Unsupported precipitation profile: $VR_MODEL" >&2; exit 2 ;;
esac

case "$VR_ACC" in
    1|3|24) ;;
    *) echo "ERROR: Unsupported precipitation accumulation: $VR_ACC" >&2; exit 2 ;;
esac

if [[ "$VR_MODEL" == "rrfsmem" ]]; then
    : "${mem:?Missing REFS member in manifest}"
fi

export HOMEevs="$VR_EVS_ROOT"
export PARMevs="$HOMEevs/parm"
export USHevs="$HOMEevs/ush"
export FIXevs="${VR_FIX_ROOT:?FIX root not configured}"

export METPLUS_PATH="${METPLUS_PATH:-${METPLUS_ROOT:-}}"
export MET_ROOT="${MET_ROOT:-}"

for variable in METPLUS_PATH MET_ROOT; do
    if [[ -z "${!variable}" || ! -d "${!variable}" ]]; then
        echo "ERROR: Missing runtime environment: $variable" >&2
        exit 4
    fi
done

command -v run_metplus.py >/dev/null || {
    echo "ERROR: run_metplus.py not on PATH" >&2
    exit 4
}

export NET=evs
export COMPONENT=cam
export RUN=atmos
export VERIF_CASE=precip
export NEST="$VR_NEST"
export VERIF_TYPE="$VR_OBS_TYPE"
obs_config="${VR_OBS_TYPE^^}"
export MODELNAME="$VR_MODEL_ID"

python3 "$(dirname "$0")/record_runtime.py" "$VR_RUN_DIR"
export DATA="$VR_RUN_DIR/work"
export INITDATE="$VR_INIT_DATE"
export IHOUR="$VR_CYCLE"
export VDATE="$VR_VDATE"
export VHOUR="$VR_VHOUR"
export vhr="$VR_VHOUR"
export FHR="$(printf '%02d' "$VR_FHR")"
export ACC="$(printf '%02d' "$VR_ACC")"

case "$VR_MODEL" in
    rrfs|rrfsmem)
        export COMINrrfs="$VR_FCST_ROOT"
        export EVSINrrfs="$VR_RUN_DIR/input/prepared"
        ;;
    hrrr)
        export COMINhrrr="$VR_FCST_ROOT"
        export EVSINhrrr="$VR_RUN_DIR/input/prepared"
        ;;
esac
prepared_root="$VR_RUN_DIR/input/prepared"
case "$VR_OBS_TYPE" in
    ccpa) export EVSINccpa="$VR_OBS_ROOT" ;;
    mrms) export EVSINmrms="$VR_OBS_ROOT" ;;
    *) echo "ERROR: Unsupported precipitation observation: $VR_OBS_TYPE" >&2; exit 2 ;;
esac

export COMOUTsmall="$VR_RUN_DIR/comout"
export MET_PLUS_OUT="$DATA/precip/METplus_output"
export MET_CONFIG_OVERRIDES=""
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"

# Execute only the requested forecast case.
export FHR_START="$FHR"
export FHR_END="$FHR"
export FHR_INCR=1
export job_name="vr_precip_${VR_MODEL_ID}_f${FHR}"

mkdir -p "$DATA" "$COMOUTsmall"
mkdir -p "$MET_PLUS_OUT/$VR_OBS_TYPE/out/confs" \
         "$MET_PLUS_OUT/$VR_OBS_TYPE/out/logs"

cd "$DATA"

machine_conf="$PARMevs/metplus_config/machine.conf"

require_file() {
    if [[ ! -s "$1" ]]; then
        echo "ERROR: Missing or empty output: $1" >&2
        exit 8
    fi
}

# ----------------------------------------------------------
# 1. Forecast accumulation: hourly forecast APCP -> requested accumulation
# ----------------------------------------------------------
export STEP=prep
export MET_PLUS_CONF="$PARMevs/metplus_config/prep/cam/precip"

prep_config="$PARMevs/evs_config/cam/config.evs.prod.prep.cam.atmos.precip.${VR_MODEL}"
source "$prep_config"

# Single-case overrides after loading EVS's scientific settings.
export FHR_START="$FHR" FHR_END="$FHR" FHR_INCR=1

echo "Step 1: EVS forecast PCPCombine"
time run_metplus.py -c "$machine_conf" \
    -c "$MET_PLUS_CONF/PCPCombine_fcstCAM.conf"

prepared_source="$MET_PLUS_OUT/$VR_OBS_TYPE/pcp_combine/${MODELNAME}.t${IHOUR}z.f$(printf '%03d' "$VR_FHR").a${ACC}h.${NEST}.nc"
require_file "$prepared_source"

# EVS GridStat expects the operational prepared-forecast layout.
prepared_dest="${prepared_root}/atmos.${INITDATE}/${MODELNAME}/${MODELNAME}.t${IHOUR}z.f$(printf '%03d' "$VR_FHR").a${ACC}h.${NEST}.nc"

mkdir -p "$(dirname "$prepared_dest")"
ln -s "$prepared_source" "$prepared_dest"

echo "Prepared forecast: $prepared_dest"

# ----------------------------------------------------------
# 2. Prepare requested observation precipitation accumulation
# ----------------------------------------------------------
export STEP=stats

case "$VR_STATISTIC" in
    categorical)
        export BOOL_NBRHD=False
        ;;
    neighborhood)
        export BOOL_NBRHD=True
        ;;
    *)
        echo "ERROR: Unsupported precipitation statistic: $VR_STATISTIC" >&2
        exit 2
        ;;
esac

export NBRHD_WIDTH=1
export MET_PLUS_CONF="$PARMevs/metplus_config/stats/cam/precip"

stats_config="$PARMevs/evs_config/cam/config.evs.prod.stats.cam.atmos.precip.${VR_MODEL}"
source "$stats_config"

# Use the input bucket chosen by the planner.
export OBS_ACC="$(printf '%02d' "$VR_OBS_ACC")"
export FHR_START="$FHR" FHR_END="$FHR" FHR_INCR=1

# Original MRMS feeds are gzip-compressed. Decompress only in this job's
# private staging directory; the source symlinks and files remain untouched.
prepare_precip_obs() {
    if [[ "$VR_OBS_TYPE" == "mrms" ]]; then
        shopt -s nullglob globstar
        for compressed in "$VR_OBS_ROOT"/**/*.gb2.gz; do
            output="${compressed%.gz}"
            if [[ -e "$output" || -L "$output" ]]; then
                echo "ERROR: Refusing to replace $output" >&2
                exit 8
            fi
            gzip -dc -- "$compressed" > "$output.tmp"
            require_file "$output.tmp"
            mv -- "$output.tmp" "$output"
        done
    fi

    echo "Step 2: EVS $obs_config PCPCombine"
    time run_metplus.py -c "$machine_conf" \
        -c "$MET_PLUS_CONF/PCPCombine_obs${obs_config}.conf"

}
export obs_config machine_conf
export -f prepare_precip_obs require_file
prepared_obs="$MET_PLUS_OUT/$VR_OBS_TYPE/pcp_combine/${VR_OBS_TYPE}.${VDATE}/${VR_OBS_TYPE}.t${VHOUR}z.a${ACC}h.${NEST}.nc"
python3 "$runner_dir/prepared_cache.py" "$manifest" precip "$prepared_obs" \
    bash -euo pipefail -c prepare_precip_obs
require_file "$prepared_obs"

echo "Prepared observation: $prepared_obs"

# ----------------------------------------------------------
# 3. EVS GridStat verification
# ----------------------------------------------------------
echo "Step 3: EVS GridStat ($VR_STATISTIC, $GRID)"

IFS=',' read -ra masks <<< "$MASK_POLY_LIST"
for raw_mask in "${masks[@]}"; do
    mask="$(echo "$raw_mask" | xargs)"
    require_file "$mask"
done

read -ra widths <<< "$NBRHD_WIDTHS"

if (( ${#widths[@]} == 0 )); then
    echo "ERROR: No neighborhood widths defined by EVS" >&2
    exit 8
fi

stat_root="$MET_PLUS_OUT/$VR_OBS_TYPE/grid_stat"
base_job_name="$job_name"

shopt -s nullglob globstar

for width in "${widths[@]}"; do
    export NBRHD_WIDTH="$width"

    if [[ "$BOOL_NBRHD" == "True" ]]; then
        export job_name="${base_job_name}_nbrhd${width}"
    fi

    echo "GridStat: $GRID, neighborhood width $NBRHD_WIDTH"

    time run_metplus.py -c "$machine_conf" \
        -c "$MET_PLUS_CONF/GridStat_fcstCAM_obs${obs_config}.conf"

    width_stats=(
        "$stat_root"/**/*_NBRHD"${BOOL_NBRHD}${NBRHD_WIDTH}"_*.stat
    )

    if (( ${#width_stats[@]} != 1 )); then
        echo "ERROR: Expected one STAT file for width $width" >&2
        exit 9
    fi

    require_file "${width_stats[0]}"
done

stat_files=("$stat_root"/**/*.stat)

if (( ${#stat_files[@]} != ${#widths[@]} )); then
    echo "ERROR: Unexpected number of STAT files" >&2
    exit 9
fi

echo "SUCCESS: precipitation workflow completed"
echo "STAT files: ${#stat_files[@]}"
printf '  %s\n' "${stat_files[@]}"
