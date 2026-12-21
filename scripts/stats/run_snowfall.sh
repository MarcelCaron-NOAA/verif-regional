#!/usr/bin/env bash
# EVS CAM snowfall verification, one case and statistic, multiple variables.
set -eo pipefail
export TIMEFORMAT='METplus elapsed %3R s (user %3U, system %3S)'
if [[ $# -ne 1 || ! -f "$1" ]]; then
    echo "Usage: run_snowfall.sh MANIFEST.json" >&2
    exit 2
fi
manifest="$1"
run_dir="$(dirname "$manifest")"
if [[ -n "${VR_ENV_SETUP:-}" ]]; then
    source "$VR_ENV_SETUP"
fi
set -u

python3 - "$manifest" "$run_dir/snowfall_manifest.env" <<'PY'
import json
import shlex
import sys
from pathlib import Path
info = json.loads(Path(sys.argv[1]).read_text())
keys = {
    'VR_RUN_DIR': 'run_dir', 'VR_EVS_ROOT': 'evs_root',
    'VR_MODEL': 'model', 'MODELNAME': 'forecast_id',
    'INITDATE': 'init_date', 'IHOUR': 'cycle', 'VDATE': 'vdate',
    'VHOUR': 'vhour', 'VR_FHR': 'fhr', 'VR_ACC': 'accumulation',
    'VR_STATISTIC': 'statistic', 'VR_FCST_ROOT': 'forecast_stage_root',
    'DCOMINnohrsc': 'nohrsc_stage_root', 'NEST': 'domain',
}
entries = {name: info[key] for name, key in keys.items()}
entries['VR_VARIABLES'] = ' '.join(info['variables'])
if info.get('member') is not None:
    entries['mem'] = info['member']
Path(sys.argv[2]).write_text(''.join(
    f'export {key}={shlex.quote(str(value))}\n' for key, value in entries.items()
))
PY
source "$run_dir/snowfall_manifest.env"

err_exit() { echo "ERROR: $*" >&2; exit 2; }
require_file() { [[ -s "$1" ]] || err_exit "Missing or empty file: $1"; }

export HOMEevs="$VR_EVS_ROOT" PARMevs="$VR_EVS_ROOT/parm" USHevs="$VR_EVS_ROOT/ush"
export FIXevs="${VR_FIX_ROOT:?FIX root not configured}"
export METPLUS_PATH="${METPLUS_PATH:-${METPLUS_ROOT:-}}" MET_ROOT="${MET_ROOT:-}"
[[ -d "$METPLUS_PATH" && -d "$MET_ROOT" ]] || err_exit 'Missing MET/METplus runtime'
command -v run_metplus.py >/dev/null || err_exit 'run_metplus.py not on PATH'
export NET=evs COMPONENT=cam STEP=stats RUN=atmos VERIF_CASE=snowfall VERIF_TYPE=nohrsc
export vhr="$VHOUR" FHR="$(printf '%02d' "$VR_FHR")" ACC="$(printf '%02d' "$VR_ACC")"
python3 "$(dirname "$0")/record_runtime.py" "$VR_RUN_DIR"
export DATA="$VR_RUN_DIR/work" COMOUTsmall="$VR_RUN_DIR/comout"
export MET_PLUS_CONF="$PARMevs/metplus_config/stats/cam/snowfall"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
case "$VR_MODEL" in
    rrfs|rrfsmem) export COMINrrfs="$VR_FCST_ROOT" ;;
    hrrr) export COMINhrrr="$VR_FCST_ROOT" ;;
    *) err_exit "Unsupported snowfall model: $VR_MODEL" ;;
esac
case "$VR_STATISTIC" in
    categorical) export BOOL_NBRHD=False ;;
    neighborhood) export BOOL_NBRHD=True ;;
    *) err_exit "Unsupported snowfall statistic: $VR_STATISTIC" ;;
esac
export NBRHD_WIDTH=1
mkdir -p "$DATA" "$COMOUTsmall"
cd "$DATA"
source "$PARMevs/evs_config/cam/config.evs.prod.stats.cam.atmos.snowfall.$VR_MODEL"
export FHR_START="$FHR" FHR_END="$FHR" FHR_INCR=1
machine_conf="$PARMevs/metplus_config/machine.conf"
mkdir -p "$MET_PLUS_OUT/nohrsc/out/confs" "$MET_PLUS_OUT/nohrsc/out/logs"
require_file "$COMINobs/$VDATE/wgrbbul/nohrsc_snowfall/sfav2_CONUS_${VR_ACC}h_${VDATE}${VHOUR}_grid184.grb2"
IFS=',' read -ra masks <<< "$MASK_POLY_LIST"
for raw_mask in "${masks[@]}"; do
    require_file "$(echo "$raw_mask" | xargs)"
done
read -ra widths <<< "$NBRHD_WIDTHS"
read -ra variables <<< "$VR_VARIABLES"
(( ${#widths[@]} && ${#variables[@]} )) || err_exit 'Empty width or variable list'
shopt -s nullglob globstar
stat_root="$MET_PLUS_OUT/nohrsc/grid_stat"
base_command="$MODEL_PCP_COMBINE_COMMAND"

for variable in "${variables[@]}"; do
    export VAR_NAME="$variable"
    var_env="$VR_RUN_DIR/variables_${VAR_NAME}.env"
    # Scientific variable options come directly from the EVS catalog.
    python3 - "$USHevs/cam" "$var_env" "$VAR_NAME" "$VR_MODEL" <<'PY'
import shlex
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from cam_stats_snowfall_var_defs import generate_stats_jobs_dict
spec = generate_stats_jobs_dict[sys.argv[3]]['nohrsc'][sys.argv[4]]
entries = {f'{side.upper()}_VAR_{attr.upper()}': spec[f'var1_{side}_{attr}'].replace(r'\"', '"')
           for side in ('fcst', 'obs') for attr in ('name', 'levels', 'thresholds', 'options')}
Path(sys.argv[2]).write_text(''.join(
    f'export {key}={shlex.quote(value)}\n' for key, value in entries.items()
))
PY
    source "$var_env"
    # These are the orchestration adapters used by EVS's snowfall job generator.
    export MODEL_PCP_COMBINE_COMMAND="${base_command//\{FCST_VAR_NAME\}/$FCST_VAR_NAME}"
    case "$FCST_VAR_NAME" in
        WEASD) export USE_ZERO_ACCUM="$USE_ZERO_ACCUM_WEASD" ;;
        SNOD) export USE_ZERO_ACCUM="$USE_ZERO_ACCUM_SNOD" ;;
        ASNOW) export USE_ZERO_ACCUM="$USE_ZERO_ACCUM_ASNOW" ;;
        *) err_exit "Unsupported snowfall forecast field: $FCST_VAR_NAME" ;;
    esac
    export MODEL_PCP_COMBINE_grib2_pdt=""
    export MODEL_PCP_COMBINE_grib2_pdt_idx1="" MODEL_PCP_COMBINE_grib2_pdt_val1=""
    export MODEL_PCP_COMBINE_grib2_pdt_idx2="" MODEL_PCP_COMBINE_grib2_pdt_val2=""
    export MODEL_PCP_COMBINE_grib2_pdt_idx3="" MODEL_PCP_COMBINE_grib2_pdt_val3=""
    if [[ "$VR_MODEL" == hrrr && "$FCST_VAR_NAME" == WEASD ]]; then
        export MODEL_PCP_COMBINE_grib2_pdt=' GRIB2_pdt = 0;'
        export MODEL_PCP_COMBINE_grib2_pdt_idx1=' GRIB2_ipdtmpl_index = [ 8 ];'
        export MODEL_PCP_COMBINE_grib2_pdt_idx2="$MODEL_PCP_COMBINE_grib2_pdt_idx1"
        export MODEL_PCP_COMBINE_grib2_pdt_idx3="$MODEL_PCP_COMBINE_grib2_pdt_idx1"
        export MODEL_PCP_COMBINE_grib2_pdt_val1=' GRIB2_ipdtmpl_val = [ {lead?fmt=%H} ];'
        export MODEL_PCP_COMBINE_grib2_pdt_val2=' GRIB2_ipdtmpl_val = [ {lead?fmt=%H?shift=-6H} ];'
        export MODEL_PCP_COMBINE_grib2_pdt_val3=' GRIB2_ipdtmpl_val = [ {lead?fmt=%H?shift=-24H} ];'
    fi
    # EVS expands these shell references when writing and sourcing its job
    # cards. Resolve them explicitly here rather than evaluating a command.
    for key in MODEL_PCP_COMBINE_grib2_pdt \
        MODEL_PCP_COMBINE_grib2_pdt_idx1 MODEL_PCP_COMBINE_grib2_pdt_val1 \
        MODEL_PCP_COMBINE_grib2_pdt_idx2 MODEL_PCP_COMBINE_grib2_pdt_val2 \
        MODEL_PCP_COMBINE_grib2_pdt_idx3 MODEL_PCP_COMBINE_grib2_pdt_val3; do
        needle="\${$key}"
        MODEL_PCP_COMBINE_COMMAND="${MODEL_PCP_COMBINE_COMMAND//"$needle"/"${!key}"}"
    done

    # EVS's generated job scripts remove one layer of quote escaping.
    # Reproduce that behavior when invoking METplus directly.
    if [[ "$VR_MODEL" == hrrr ]]; then
        MODEL_PCP_COMBINE_COMMAND="${MODEL_PCP_COMBINE_COMMAND//\\\"/\"}"
    fi

    export job_name="vr_snow_${VAR_NAME}_prep"
    echo "PCPCombine: $VAR_NAME ${ACC}h"
    time run_metplus.py -c "$machine_conf" -c "$MET_PLUS_CONF/PCPCombine_fcstCAM.conf"
    prepared="$MET_PLUS_OUT/nohrsc/pcp_combine/${MODELNAME}.${FCST_VAR_NAME}.init${INITDATE}.t${IHOUR}z.f$(printf '%03d' "$VR_FHR").a${ACC}h.${NEST}.nc"
    require_file "$prepared"
    for width in "${widths[@]}"; do
        export NBRHD_WIDTH="$width" job_name="vr_snow_${VAR_NAME}_w${width}"
        echo "GridStat: $VAR_NAME $GRID neighborhood width $width"
        time run_metplus.py -c "$machine_conf" -c "$MET_PLUS_CONF/GridStat_fcstCAM_obsNOHRSC.conf"
        files=("$stat_root"/**/*"_${FCST_VAR_NAME}_${ACC}_${ACC}H_NOHRSC_NBRHD${BOOL_NBRHD}${width}_"*.stat)
        (( ${#files[@]} == 1 )) || err_exit "Expected one STAT file for $VAR_NAME width $width"
        require_file "${files[0]}"
        # MET may write a header-only file: require actual records.
        awk 'NF && $1 != "VERSION" {n++} END {exit !n}' "${files[0]}" || err_exit "No STAT records: ${files[0]}"
    done
done
files=("$stat_root"/**/*.stat)
(( ${#files[@]} == ${#variables[@]} * ${#widths[@]} )) || err_exit 'Unexpected STAT file count'
echo 'SUCCESS: snowfall workflow completed'
echo "STAT files: ${#files[@]}"
