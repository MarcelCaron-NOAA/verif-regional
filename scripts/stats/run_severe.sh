#!/usr/bin/env bash
# Single 24h deterministic/member SSPF case, using EVS METplus configs.
set -eo pipefail
export TIMEFORMAT='METplus elapsed %3R s (user %3U, system %3S)'
if [[ $# -ne 1 || ! -f "$1" ]]; then
    echo 'Usage: run_severe.sh MANIFEST.json' >&2
    exit 2
fi
manifest="$1"
run_dir="$(dirname "$manifest")"
if [[ -n "${VR_ENV_SETUP:-}" ]]; then
    source "$VR_ENV_SETUP"
fi
set -u
python3 "$(dirname "$0")/prepare_observations.py" "$manifest"
python3 - "$manifest" "$run_dir/severe_manifest.env" <<'PY'
import json
import shlex
import sys
from pathlib import Path
info = json.loads(Path(sys.argv[1]).read_text())
keys = {'VR_RUN_DIR': 'run_dir', 'VR_EVS_ROOT': 'evs_root', 'MODELNAME': 'forecast_id',
        'VR_MODEL': 'model', 'INITDATE': 'init_date', 'vhr': 'cycle',
        'VDATE': 'vdate', 'fhr_end': 'fhr', 'ACCUM_BEG': 'accum_begin',
        'ACCUM_END': 'accum_end', 'MODEL_INPUT_DIR': 'forecast_stage_root',
        'EVSINspclsr': 'spc_stage_root', 'EVSINspcotlk': 'spcotlk_root',
        'VR_SOURCE': 'severe_source', 'MODEL_INPUT_TEMPLATE': 'severe_met_template',
        'VR_PREP_CONFIG': 'severe_prep_config'}
entries = {name: info[key] for name, key in keys.items()}
entries['MEMNUM'] = 'ctl' if info['model'] == 'rrfs' else info['member'] or ''
entries['modsys'] = 'hrrr' if info['model'] == 'hrrr' else 'rrfs'
entries['VR_PRODUCTS'] = ' '.join(info['severe_products'])
entries['VR_PREPARED_RELATIVE'] = info['forecast_inputs'][0]['relative'] if info['severe_source'] == 'prepared' else ''
for item in info['spc_inputs']:
    entries['obs_' + item['product'] + '_file'] = item['relative']
Path(sys.argv[2]).write_text(''.join(f'export {k}={shlex.quote(str(v))}\n' for k, v in entries.items()))
PY
source "$run_dir/severe_manifest.env"
err_exit() { echo "ERROR: $*" >&2; exit 2; }
require_file() { [[ -s "$1" ]] || err_exit "Missing or empty file: $1"; }
export HOMEevs="$VR_EVS_ROOT" PARMevs="$VR_EVS_ROOT/parm" USHevs="$VR_EVS_ROOT/ush"
export FIXevs="${VR_FIX_ROOT:?FIX root not configured}"
export METPLUS_PATH="${METPLUS_PATH:-${METPLUS_ROOT:-}}" MET_ROOT="${MET_ROOT:-}"
[[ -d "$METPLUS_PATH" && -d "$MET_ROOT" ]] || err_exit 'Missing MET/METplus runtime'
command -v run_metplus.py >/dev/null || err_exit 'run_metplus.py not on PATH'
export NET=evs COMPONENT=cam RUN=atmos VERIF_CASE=severe
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
# These adapter values are defined in EVS exevs_prep_*_severe.sh.
export VERIF_GRID=G211 VERIF_GRID_DX=81.271 GAUSS_RAD=120 MXUPHL25_THRESH1=75.0
python3 "$(dirname "$0")/record_runtime.py" "$VR_RUN_DIR"
export DATA="$VR_RUN_DIR/work" STEP=prep
mkdir -p "$DATA"
cd "$DATA"
machine_conf="$PARMevs/metplus_config/machine.conf"
if [[ "$VR_SOURCE" == raw ]]; then
    echo 'Step 1: EVS 24h maximum UH, thresholding and SSPF generation'
    time run_metplus.py -c "$machine_conf" -c "$HOMEevs/$VR_PREP_CONFIG"
    mod="$MODELNAME"
    if [[ "$VR_MODEL" != hrrr ]]; then mod="${MODELNAME}.m000${MEMNUM}"; fi
    export EVSINfcst="$DATA/sspf"
    export MODEL_INPUT_TEMPLATE="${modsys}.${INITDATE}/${mod}.t${vhr}z.MXUPHL25_A24.SSPF.${ACCUM_BEG}-${ACCUM_END}.f$(printf '%02d' "$fhr_end").nc"
else
    echo 'Step 1: Using explicitly requested prepared SSPF'
    export EVSINfcst="$MODEL_INPUT_DIR"
    export MODEL_INPUT_TEMPLATE="$VR_PREPARED_RELATIVE"
fi
require_file "$EVSINfcst/$MODEL_INPUT_TEMPLATE"
echo "Prepared SSPF: $EVSINfcst/$MODEL_INPUT_TEMPLATE"
if [[ -z "$VR_PRODUCTS" ]]; then
    echo 'SUCCESS: forecast SSPF prepared without observations'
    exit 0
fi
# The upstream helper takes the 12Z valid date for severe verification.
export STEP=stats ADD_CONUS_REGIONS=False ADD_CONUS_SUBREGIONS=False
export fhrs="$fhr_end"
python3 "$USHevs/cam/evs_cam_stats_check_otlk.py"
require_file "$DATA/mask_list"
export MASK_POLY_LIST="$(cat "$DATA/mask_list")"
IFS=',' read -ra masks <<< "$MASK_POLY_LIST"
for mask in "${masks[@]}"; do require_file "$mask"; done
printf 'Masks: %s\n' "$MASK_POLY_LIST"
read -ra products <<< "$VR_PRODUCTS"
(( ${#products[@]} )) || err_exit 'No severe products'
# Separate work directories avoid config/log name collisions between LSR and PPF.
shopt -s nullglob
work="$DATA"
for product in "${products[@]}"; do
    case "$product" in
        lsr) require_file "$EVSINspclsr/$obs_lsr_file" ;;
        ppf) require_file "$EVSINspclsr/$obs_ppf_file" ;;
        *) err_exit "Unsupported severe product: $product" ;;
    esac
    export DATA="$work/$product"
    mkdir -p "$DATA"
    echo "GridStat: SSPF vs ${product^^} $VERIF_GRID"
    time run_metplus.py -c "$machine_conf" -c "$PARMevs/metplus_config/stats/cam/severe/GridStat_fcstSSPF_obs${product^^}.conf"
    stats=("$DATA/grid_stat/"*.stat)
    (( ${#stats[@]} == 1 )) || err_exit "Expected one STAT file for $product"
    require_file "${stats[0]}"
    awk 'NF && $1 != "VERSION" { found=1 } END { exit !found }' "${stats[0]}" || err_exit "No STAT records for $product"
done
# Keep per-case raw GridStat records; EVS's daily StatAnalysis is a filter/gather.
echo 'SUCCESS: severe workflow completed'
echo "STAT files: ${#products[@]}"
