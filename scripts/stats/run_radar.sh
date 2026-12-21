#!/usr/bin/env bash
# Single-case deterministic radar adapter to EVS GridStat.
set -eo pipefail
export TIMEFORMAT='METplus elapsed %3R s (user %3U, system %3S)'
if [[ $# -ne 1 || ! -f "$1" ]]; then
    echo 'Usage: run_radar.sh MANIFEST.json' >&2
    exit 2
fi
manifest="$1"
run_dir="$(dirname "$manifest")"
if [[ -n "${VR_ENV_SETUP:-}" ]]; then
    source "$VR_ENV_SETUP"
fi
set -u
python3 "$(dirname "$0")/prepare_observations.py" "$manifest"
python3 - "$manifest" "$run_dir/radar_manifest.env" <<'PY'
import json
import shlex
import sys
from pathlib import Path
info = json.loads(Path(sys.argv[1]).read_text())
keys = {'VR_RUN_DIR': 'run_dir', 'VR_EVS_ROOT': 'evs_root', 'MODEL': 'forecast_id',
        'VR_DOMAIN': 'domain', 'VDATE': 'vdate', 'vhr': 'vhour', 'fhrs': 'fhr',
        'MODEL_INPUT_DIR': 'forecast_stage_root', 'EVSINmrms': 'mrms_stage_root'}
entries = {name: info[key] for name, key in keys.items()}
entries['MODEL_INPUT_TEMPLATE'] = info['forecast_inputs'][0]['relative']
entries['VR_VARIABLES'] = ' '.join(info['variables'])
entries['EVSINspcotlk'] = info.get('spcotlk_root') or ''
for item in info['mrms_inputs']:
    entries['VR_OBS_' + item['variable']] = item['relative']
Path(sys.argv[2]).write_text(''.join(f'export {k}={shlex.quote(str(v))}\n' for k, v in entries.items()))
PY
source "$run_dir/radar_manifest.env"
err_exit() { echo "ERROR: $*" >&2; exit 2; }
require_file() { [[ -s "$1" ]] || err_exit "Missing or empty file: $1"; }
export HOMEevs="$VR_EVS_ROOT" PARMevs="$VR_EVS_ROOT/parm" USHevs="$VR_EVS_ROOT/ush"
export FIXevs="${VR_FIX_ROOT:?FIX root not configured}"
export METPLUS_PATH="${METPLUS_PATH:-${METPLUS_ROOT:-}}" MET_ROOT="${MET_ROOT:-}"
[[ -d "$METPLUS_PATH" && -d "$MET_ROOT" ]] || err_exit 'Missing MET/METplus runtime'
command -v run_metplus.py >/dev/null || err_exit 'run_metplus.py not on PATH'
export NET=evs COMPONENT=cam STEP=stats RUN=atmos VERIF_CASE=radar
python3 "$(dirname "$0")/record_runtime.py" "$VR_RUN_DIR"
export DATA="$VR_RUN_DIR/work" OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
mkdir -p "$DATA"
cd "$DATA"
# Values from EVS's radar adapter (not independent science settings).
case "$VR_DOMAIN" in
    conus)
        export DOMAIN=conus VERIF_GRID=G227 NBR_WIDTH=17
        export ADD_CONUS_REGIONS=True ADD_CONUS_SUBREGIONS=False
        [[ -d "$EVSINspcotlk" ]] || err_exit "Missing SPC outlook root: $EVSINspcotlk"
        python3 "$USHevs/cam/evs_cam_stats_check_otlk.py"
        require_file "$DATA/mask_list"
        export MASK_POLY_LIST="$(cat "$DATA/mask_list")"
        ;;
    ak)
        export DOMAIN=alaska VERIF_GRID=G091 NBR_WIDTH=27
        export MASK_POLY_LIST="$FIXevs/masks/Alaska_${VERIF_GRID}.nc"
        printf '%s\n' "$MASK_POLY_LIST" > "$DATA/mask_list"
        ;;
    *) err_exit "Unsupported radar domain: $VR_DOMAIN" ;;
esac
IFS=',' read -ra masks <<< "$MASK_POLY_LIST"
for mask in "${masks[@]}"; do require_file "$mask"; done
printf 'Radar grid: %s; neighborhood widths: 1, %s\n' "$VERIF_GRID" "$NBR_WIDTH"
printf 'Masks: %s\n' "$MASK_POLY_LIST"
require_file "$MODEL_INPUT_DIR/$MODEL_INPUT_TEMPLATE"
read -ra variables <<< "$VR_VARIABLES"
(( ${#variables[@]} )) || err_exit 'No radar variables'
shopt -s nullglob
for i in "${!variables[@]}"; do
    variable="${variables[i]}"
    export JOBNUM="$i" RADAR_FIELD="$variable"
    case "$variable" in
        REFC) export OBS_VAR=MergedReflectivityQCComposite ;;
        RETOP) export OBS_VAR=EchoTop18 ;;
        *) err_exit "Unsupported radar variable: $variable" ;;
    esac
    obs_key="VR_OBS_$variable"
    export OBS_INPUT_TEMPLATE="${!obs_key}"
    require_file "$EVSINmrms/$OBS_INPUT_TEMPLATE"
    mkdir -p "$DATA/workdirs/job$JOBNUM"/{logs,tmp,grid_stat}
    echo "GridStat: $variable $VERIF_GRID"
    time run_metplus.py -c "$PARMevs/metplus_config/machine.conf" \
        -c "$PARMevs/metplus_config/stats/cam/radar/GridStat_fcstCAM_obsMRMS_${variable}.conf"
    stats=("$DATA/workdirs/job$JOBNUM/grid_stat/"*.stat)
    (( ${#stats[@]} == 1 )) || err_exit "Expected one STAT file for $variable"
    require_file "${stats[0]}"
    awk 'NF && $1 != "VERSION" { found=1 } END { exit !found }' "${stats[0]}" || err_exit "No STAT records for $variable"
done
echo 'SUCCESS: radar workflow completed'
echo "STAT files: ${#variables[@]}"
