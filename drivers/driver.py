#!/usr/bin/env python3
"""Regional forecast verification driver: plan, stage and submit MET/METplus
verification using EVS scientific configurations. For independent plotting,
run driver.py plot --help.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

try:
    import yaml
except ImportError:
    sys.exit("PyYAML is required for the YAML experiment configuration (install in the EVS Python environment).")


REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from ush.stats.evs_catalog import discover, check_field
from ush.model_profiles import get_product_key, get_staging_template, get_var_set_num, validate_member
from ush.stats.evs_catalog import check_gridded_fields
from ush.stats.history import cache_defaults, cache_root, metar_path, requirements
from ush.stats.hpss import fetch
from ush.stats.forecast_history import forecast_defaults, forecast_requirements, native_requirements
from ush.stats.observation_prep import apply_defaults, resolve_task
from ush.stats.evs_dependencies import (evs_revision, environment_issues, missing_dependencies,
                                        provenance, wcoss2_dependencies)
from ush.stats.precip_tasks import precip_request, build_precip_task, show_precip_plan, stage_precip_task
from ush.stats.snowfall_tasks import snowfall_request, build_snowfall_task, show_snowfall_plan, stage_snowfall_task
from ush.stats.radar_tasks import radar_request, build_radar_task, show_radar_plan, stage_radar_task
from ush.stats.severe_tasks import severe_request, build_severe_task, show_severe_plan, stage_severe_task
from ush.task_planner import check_forecast_paths, requested_cases
from ush import job_control as jc
from ush.job_config import resource_settings, scratch_settings, describe_resources, pbs_directives
from ush.configuration import read_yaml
from ush.stats.configuration import resolve as resolve_verification, apply_machine
from scripts.stats.prepared_cache import prepared_root

GRID2OBS_CONFIG_DIR = 'parm/metplus_config/stats/cam/grid2obs'


def grid2obs_requests(cfg):
    """Return ordered (observation type, variables) requests.

    Accept both:
      grid2obs:
        metar: [TMP2m]
        raob: [TMP, HGT]

    and the original:
      grid2obs:
        observations: [metar]
        variables: [TMP2m]
    """
    verification = cfg.get("verification")

    if (
        not isinstance(verification, dict)
        or set(verification) != {"grid2obs"}
    ):
        raise ValueError(
            "Currently only verification.grid2obs is supported"
        )

    grid = verification["grid2obs"]
    if not isinstance(grid, dict) or not grid:
        raise ValueError(
            "verification.grid2obs must be a nonempty mapping"
        )

    legacy = (
        "observations" in grid or "variables" in grid
    )

    if legacy:
        if set(grid) != {"observations", "variables"}:
            raise ValueError(
                "Do not mix the old observations/variables "
                "syntax with the new observation mapping"
            )

        obs_types = grid["observations"]
        if not isinstance(obs_types, list) or len(obs_types) != 1:
            raise ValueError(
                "Legacy grid2obs requires exactly one "
                "observation type"
            )

        requests = [(obs_types[0], grid["variables"])]
    else:
        requests = list(grid.items())

    for obs_type, variables in requests:
        if obs_type not in ("metar", "raob"):
            raise ValueError(
                f"Unsupported grid2obs observation type: {obs_type}"
            )

        if (
            not isinstance(variables, list)
            or not variables
            or any(
                not isinstance(v, str) or not v
                for v in variables
            )
            or len(variables) != len(set(variables))
        ):
            raise ValueError(
                f"grid2obs.{obs_type} requires a nonempty "
                "list of distinct variable names"
            )

    return requests


def expand(path: str, relative_to: Path | None = None) -> Path:
    resolved = Path(os.path.expanduser(os.path.expandvars(str(path))))
    if not resolved.is_absolute() and relative_to:
        resolved = relative_to / resolved
    return resolved.resolve(strict=False)


def time_case(expt: dict, obs_type="metar") -> tuple[dt.datetime, dt.datetime, int]:
    if expt.get("model") not in ("rrfs", "hrrr", "rrfsmem"):
        raise ValueError("Unsupported EVS model profile")

    if expt.get("domain") != "conus":
        raise ValueError("Only CONUS is currently supported")
    cycle = int(expt['cycle'])
    if not 0 <= cycle <= 23:
        raise ValueError('cycle must be between 0 and 23')
    fhr = int(expt['forecast_hour'])
    if not 0 <= fhr <= 84:
        raise ValueError('forecast_hour must be between 0 and 84')
    init = dt.datetime.strptime(str(expt['init_date']), '%Y%m%d').replace(hour=cycle)
    valid = init + dt.timedelta(hours=fhr)
    if obs_type == "raob":
        valid_hours = (0, 6, 12, 18)
    else:
        valid_hours = (0, 3, 6, 9, 12, 15, 18, 21)
    if valid.hour not in valid_hours:
        raise ValueError(
            f"{obs_type.upper()} verification requires valid hours "
            f"{', '.join(f'{h:02d}Z' for h in valid_hours)}"
        )
    return init, valid, fhr


def source_paths(config: dict, initial: dt.datetime, valid: dt.datetime, 
                 fhr: int, profile="rrfs", member=None, obs_type="metar",
                 var_set_num=0, template_override=None):
    inp = config['input']
    root = expand(inp['root'])
    fields = dict(init_date=initial.strftime('%Y%m%d'), cycle=initial.strftime('%H'),
                  fhr=fhr, valid_date=valid.strftime('%Y%m%d'),
                  valid_hour=valid.strftime('%H'), member=member)
    staging_template = get_staging_template(
        profile, obs_type, var_set_num
    )
    template = (
        template_override
        if template_override is not None
        else inp.get('template', staging_template)
    )
    try:
        rel_src = template.format(**fields)
        rel_evs = staging_template.format(**fields)
    except (ValueError, KeyError) as exc:
        raise ValueError(f'Invalid input template: {exc}') from exc
    source = expand(rel_src, root)
    if source == root:
        raise ValueError('Input template must name a forecast file')
    return source, Path(rel_evs)



def obs_relative_path(valid, obs_type):
    if obs_type == "metar":
        return (
            f"rrfs.{valid:%Y%m%d}/"
            f"rrfs.t{valid:%H}z.prepbufr.tm00"
        )
    if obs_type == "raob":
        return (
            f"gdas.{valid:%Y%m%d}/{valid:%H}/atmos/"
            f"gdas.t{valid:%H}z.prepbufr"
        )
    raise ValueError(f"Unsupported observations: {obs_type}")


def resolve_obs_root(
    value: str, 
    valid: dt.datetime,
    auto_root: str | None = None,
    obs_type="metar",
    relative=None,
):
    rel = relative or obs_relative_path(valid, obs_type)
    if value.strip().lower() != 'auto':
        base = expand(value)
        return base, base / rel, []
    env_ver = os.getenv('obsproc_ver', '')
    if not auto_root:
        raise ValueError(
            "observations.root is 'auto', but the machine profile "
            "does not define paths.obsproc_root"
        )
    base_root = expand(auto_root)
    candidates = []
    if env_ver:
        candidates.append(base_root / env_ver / rel)
    candidates.extend(Path(p) for p in glob.glob(str(base_root / 'v*' / rel)))
    # Resolve unique available paths without silently choosing an arbitrary version.
    found = sorted({p for p in candidates if p.is_file() and p.stat().st_size})
    if len(found) == 1:
        return (
            found[0].parents[len(Path(rel).parts) - 1], 
            found[0], 
            [],
        )
    if len(found) > 1:
        return None, None, [f"Multiple obsproc versions found: {', '.join(map(str, found))}. Set observations.root explicitly."]
    return None, None, [f"Cannot auto-find obsproc file under {base_root}. Set observations.root explicitly."]


def spec(config_path: Path, evs_option: str | None = None, 
         fhr_override: int | None = None, init_date_override: str | None = None,
         cycle_override: int | None = None, obs_type_override=None, context=None):
    # Resolve the request/machine/catalog once per command, not once per
    # cycle, lead and observation. Never persist this cache across invocations.
    if context is None:
        context = {}
    if 'cfg' not in context:
        context['cfg'] = read_yaml(config_path)
    cfg = context['cfg']
    
    
    requests = grid2obs_requests(cfg)

    if obs_type_override is None:
        if len(requests) != 1:
            raise ValueError(
                "Configuration requests multiple observation "
                "types; select one with obs_type_override"
            )
        obs_type, variables = requests[0]
    else:
        request_map = dict(requests)

        if obs_type_override not in request_map:
            raise ValueError(
                f"Observation type not requested: "
                f"{obs_type_override}"
            )

        obs_type = obs_type_override
        variables = request_map[obs_type]

    # Preserve the existing internal interface.
    obs_types = [obs_type]

    observation_mapping = (
        "observations"
        not in cfg["verification"]["grid2obs"]
    )

    e = dict(cfg['experiment'])
    
    if 'model' in cfg and 'forecast' in cfg:
        raise ValueError(
            "Use model: or forecast:, not both. "
            "The preferred syntax is model:"
        )

    model_cfg = cfg.get('model', cfg.get('forecast', {}))

    if not isinstance(model_cfg, dict):
        raise ValueError("model must be a YAML mapping")

    profile = model_cfg.get(
        'verification_profile', e.get('model')
    )
    model_id = model_cfg.get('id', profile)

    if not isinstance(profile, str) or not profile:
        raise ValueError(
            "Set model.verification_profile (e.g. rrfs)"
        )

    if (
        'model' in e
        and 'verification_profile' in model_cfg
        and e['model'] != profile
    ):
        raise ValueError(
            "experiment.model conflicts with "
            "model.verification_profile. "
            "Remove experiment.model from the YAML."
        )

    if (
        not isinstance(model_id, str)
        or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', model_id)
    ):
        raise ValueError(
            "model.id must start with a letter and contain "
            "only letters, numbers, and underscores"
        )

    # Internal compatibility with existing EVS execution logic.
    e['model'] = profile
    forecast_id = model_id

    member = validate_member(profile, model_cfg.get("member"))

    
    var_sets = {
        variable: get_var_set_num(
            profile, obs_types[0], variable
        )
        for variable in variables
    }

    required_sets = sorted(set(var_sets.values()))
    var_set_num = required_sets[0]

    if init_date_override is not None:
        e['init_date'] = init_date_override
    if cycle_override is not None:
        e['cycle'] = cycle_override
    if fhr_override is not None:
        e['forecast_hour'] = fhr_override
    init, valid, fhr = time_case(e, obs_types[0])
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', e['name']):
        raise ValueError('experiment.name must contain only letters, numbers, hyphen, underscore')
    
    if 'machine' not in context:
        machine_cfg = expand(cfg['machine']['profile'], config_path.parent)
        machine = read_yaml(machine_cfg)
        forecast_defaults(cfg, machine)
        context.update(machine=machine, machine_cfg=machine_cfg)
    machine_cfg, machine = context['machine_cfg'], context['machine']

    # Resolve each required EVS product independently.
    inp = cfg["input"]
    templates = inp.get("templates", {})

    if not isinstance(templates, dict):
        raise ValueError("input.templates must be a YAML mapping")

    unknown_products = set(templates) - {"pressure", "surface"}
    if unknown_products:
        raise ValueError(
            f"Unknown input template products: {sorted(unknown_products)}"
        )

    if "template" in inp and "templates" in inp:
        raise ValueError(
            "Use input.template or input.templates, not both"
        )

    if len(required_sets) > 1 and "template" in inp:
        raise ValueError(
            "Mixed-product verification cannot use one input.template. "
            "Use input.templates with pressure/surface entries, or "
            "remove input.template to use EVS filename conventions."
        )

    forecast_inputs = {}

    for set_num in required_sets:
        product = get_product_key(obs_types[0], set_num)
        override = templates.get(product)

        if override is not None and (
            not isinstance(override, str) or not override.strip()
        ):
            raise ValueError(
                f"input.templates.{product} must be a nonempty string"
            )

        product_source, product_relative = source_paths(
            cfg, init, valid, fhr,
            profile=profile,
            member=member,
            obs_type=obs_types[0],
            var_set_num=set_num,
            template_override=override,
        )

        forecast_inputs[str(set_num)] = {
            "product": product,
            "source": str(product_source),
            "evs_relative": str(product_relative),
        }

    # Preserve existing single-product fields for compatibility.
    primary = forecast_inputs[str(var_set_num)]
    source = primary["source"]
    evs_relative = primary["evs_relative"]

    obs_cfg = cfg.get('observations', {})
    obs_source_relative = (metar_path(valid, obs_cfg.get('metar_source', 'auto' if cache_root(cfg) else 'rrfs'))
                           if obs_type == 'metar' else obs_relative_path(valid, obs_type))
    obs_value = obs_cfg.get('root', 'auto')
    if obs_value == 'auto' and not machine.get('paths', {}).get('obsproc_root') and cache_root(cfg):
        obs_value = str(cache_root(cfg) / 'obsproc')
    obs_root, obs_file, obs_warnings = resolve_obs_root(
        obs_value,
        valid,
        (machine.get('paths') or {}).get('obsproc_root'),
        obs_type=obs_types[0], relative=obs_source_relative,
    )
    output_root = expand(cfg['output']['root'])
    
    case_name = (
        f"{e['name']}_{init:%Y%m%d%H}_f{fhr:03d}"
    )

    if observation_mapping:
        case_name += f"_{obs_type}"

    run_dir = output_root / case_name
    evs_root = expand(evs_option or os.getenv('VERIF_REGIONAL_EVS_ROOT') or str(REPO / 'evs'))
    obs_suffix = obs_type.upper()
    required_evs_files = [
        'ush/cam/cam_util.py',
        'ush/cam/string_template_substitution.py',
        'ush/cam/cam_stats_grid2obs_var_defs.py',
        'parm/metplus_config/machine.conf',
        f'parm/evs_config/cam/config.evs.prod.stats.cam.atmos.grid2obs.{profile}',
        f'{GRID2OBS_CONFIG_DIR}/PB2NC_obs{obs_suffix}.conf',
    ]
    catalogs = context.setdefault('catalogs', {})
    catalog_key = (evs_root, e['model'], obs_types[0])
    if catalog_key not in catalogs:
        catalogs[catalog_key] = discover(*catalog_key)
    catalog = catalogs[catalog_key]

    unknown = [v for v in variables if v not in catalog]
    if unknown:
        raise ValueError(
            f"Variables not defined by EVS for "
            f"{e['model']}/{obs_types[0]}: {unknown}"
        )

    blocked = [
        (v, catalog[v]['reason'])
        for v in variables
        if catalog[v]['status'] == 'needs-adapter'
    ]

    if blocked:
        details = "; ".join(
            f"{name}: {reason}" for name, reason in blocked
        )
        raise ValueError(
            f"Requested variables need additional wrapper support: "
            f"{details}"
        )
    experiment_env = cfg.get('environment') or {}
    machine_env = machine.get('environment') or {}
    exp_setup = experiment_env.get('setup_script') or ''
    exp_fix = experiment_env.get('fix_root') or ''
    env_setup = exp_setup or machine_env.get('setup_script') or ''
    fix_root = exp_fix or machine_env.get('fix_root') or ''
    env_setup_base = (
        config_path.parent if exp_setup else machine_cfg.parent
    )
    fix_root_base = (
        config_path.parent if exp_fix else machine_cfg.parent
    )
    # The runner selects one- or two-variable configs per variable, and
    # special METAR derivation configs only when requested.
    point = f'{GRID2OBS_CONFIG_DIR}/PointStat_fcstCAM_obs{obs_suffix}'
    for variable in variables:
        if obs_type == 'metar' or not catalog[variable]['definition'].get('var2_fcst_name'):
            required_evs_files.append(point + '.conf')
        if variable == 'CEILING':
            required_evs_files.extend([f'{GRID2OBS_CONFIG_DIR}/PCPCombine_fcstCAM_CEILING.conf',
                                       point + '_CEILING.conf'])
        elif variable == 'PTYPE':
            required_evs_files.extend([f'{GRID2OBS_CONFIG_DIR}/RegridDataPlane_fcstCAM_PTYPE.conf',
                                       point + '_PTYPE.conf',
                                       'ush/cam/cam_stats_grid2obs_create_merged_ptype.py'])
        elif catalog[variable]['definition'].get('var2_fcst_name'):
            required_evs_files.append(point + '_VAR2.conf')
    required_evs_files.extend(wcoss2_dependencies(env_setup))
    required_evs_files = list(dict.fromkeys(required_evs_files))
    files_cache = context.setdefault('files', {})
    files_key = (evs_root, tuple(required_evs_files))
    if files_key not in files_cache:
        files_cache[files_key] = missing_dependencies(dict(evs_root=evs_root,
                                                          required_evs_files=required_evs_files))
    missing_evs = files_cache[files_key]
    return dict(
        experiment=e['name'], init_date=init.strftime('%Y%m%d'), cycle=init.strftime('%H'),
        fhr=fhr, vdate=valid.strftime('%Y%m%d'), vhour=valid.strftime('%H'),
        model=e['model'], forecast_id=forecast_id, member=member, 
        domain=e['domain'], obs_type=obs_types[0], variable=variables[0],
        variables=list(variables), variable_info={v: catalog[v] for v in variables},
        var_set_num=var_set_num, variable_sets=var_sets, forecast_inputs=forecast_inputs, 
        source=str(source), evs_relative=str(evs_relative),
        obs_root=str(obs_root) if obs_root else None,
        obs_file=str(obs_file) if obs_file else None,
        obs_source_relative=obs_source_relative,
        obs_relative=obs_source_relative,
        observation_mapping=observation_mapping,
        obs_warnings=obs_warnings, evs_root=str(evs_root), missing_evs=missing_evs,
        required_evs_files=required_evs_files, run_dir=str(run_dir),
        env_setup=str(expand(env_setup, env_setup_base)) if env_setup else '',
        fix_root=str(expand(fix_root, fix_root_base)) if fix_root else '',
        machine=machine, machine_config=str(machine_cfg),
        prepared_cache=prepared_root(cfg),
    )


def issues(s: dict) -> list[str]:
    errors = []
    for product in s["forecast_inputs"].values():
        path = Path(product["source"])
        if not path.is_file() or not path.stat().st_size:
            errors.append(
                f"{product['product']} forecast missing/empty: "
                f"{product['source']}"
            )
    if not s['obs_file'] or not Path(s['obs_file']).is_file() or not Path(s['obs_file']).stat().st_size:
        errors.extend(s['obs_warnings'] or ['Obsproc file missing: '+str(s['obs_file'])])
    if s['missing_evs']:
        errors.append(f"EVS files missing under {s['evs_root']}: {', '.join(s['missing_evs'])}")
    
    errors.extend(environment_issues(s))
    return errors


def field_check(source: str, variable: str, s: dict, inventory=None):
    return check_field(source, s['variable_info'][variable], inventory)


def variable_source(s, variable):
    set_num = str(s["variable_sets"][variable])
    return s["forecast_inputs"][set_num]["source"]


def show_plan(s: dict, check_field: bool = False):
    print(f"Case:     {s['experiment']}")
    print(
        f"Model:    {s['forecast_id']} "
        f"(EVS profile: {s['model']})"
    )
    print(
        f"Verify:   {s['domain'].upper()} "
        f"{s['obs_type'].upper()} "
        f"{', '.join(s['variables'])}"
    )
    print(f"Init:     {s['init_date']} {s['cycle']}Z  F{s['fhr']:03d}")
    print(f"Valid:    {s['vdate']} {s['vhour']}Z")
    print(f"Obs:      {s['obs_file'] or '(unresolved)'}")
    if s.get("prepared_cache"):
        print(f"Prepared observations: reuse from {s['prepared_cache']}")
    for set_num in sorted(s["forecast_inputs"], key=int):
        product = s["forecast_inputs"][set_num]
        label = product["product"]

        print(f"Source ({label}):  {product['source']}")
        print(
            f"Staging ({label}): "
            f"(attempt scratch)/input/{product['evs_relative']}"
        )
    print(f"EVS:      {s['evs_root']}")
    print(f"Machine:  {s['machine'].get('name', 'unknown')}")
    print(f"Env:      {s['env_setup']}")
    print(f"Fix:      {s['fix_root']}")
    print(f"Output:   {s['run_dir']}")
    subset = "ADPUPA" if s["obs_type"] == "raob" else "ADPSFC"
    print(
        f"Steps:    stage symlinks > preprocess {subset} "
        "> EVS PB2NC > EVS PointStat"
    )
    problems = issues(s)
    inventory = {}
    s["preflight_warnings"] = []

    for variable in s['variables']:
        info = s['variable_info'][variable]

        print(f"{variable}: {info['status']}")

        if check_field:
            result = field_check(variable_source(s, variable), variable, s, inventory)
            print(f"  GRIB2: {result}")

            if result.startswith(('MISSING:', 'FAILED:')):
                problems.append(f"{variable} GRIB2 field check: {result}")
            elif result.startswith('not checked'):
                s["preflight_warnings"].append(f"{variable} GRIB2: {result}")
    if problems:
        print('\nNeeds attention:')
        for problem in problems:
            print('  - '+problem)
    else:
        print('\nPreflight: Passed.  No blocking issues found.')
    return problems


def symlink_checked(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        if target.resolve() == source.resolve():
            return
        raise RuntimeError(f'Refusing to replace existing symlink: {target}')
    if target.exists():
        raise RuntimeError(f'Refusing to replace existing file: {target}')
    target.symlink_to(source)


def stage(s: dict):
    problems = issues(s)
    if problems:
        raise RuntimeError('Cannot stage until required inputs exist:\n  - '+'\n  - '.join(problems))
    
    # Check every requested forecast field using one inventory per source.
    inventory = {}
    for variable in s['variables']:
        field_status = field_check(variable_source(s, variable), variable, s, inventory)

        if field_status.startswith(('MISSING:', 'FAILED:')):
            raise RuntimeError(
                f'Forecast field check failed: {field_status}'
            )

        if field_status.startswith('not checked'):
            print(
                    f'NOTE: {variable} GRIB2 inventory check was skipped: '
                f'{field_status}'
            )
        else:
            print(
                f'Forecast {variable} GRIB2 field: {field_status}'
            )
    run = Path(s['run_dir'])
    for folder in ['input', 'jobs', 'logs', 'work']:
        (run / folder).mkdir(parents=True, exist_ok=True)
    
    staged_by_set = {}

    for set_num, product in s["forecast_inputs"].items():
        staged = run / "input" / product["evs_relative"]

        symlink_checked(
            Path(product["source"]),
            staged,
        )
        staged_by_set[set_num] = str(staged)

    staged_fcst = Path(staged_by_set[str(s["var_set_num"])])

    staged_obs = run / "input" / "obsproc" / s["obs_relative"]
    symlink_checked(Path(s["obs_file"]), staged_obs)

    manifest = {
        k: v for k, v in s.items()
        if k not in ('machine', 'missing_evs', 'obs_warnings', 'variable_info')
    }
    manifest['forecast_staged'] = str(staged_fcst)
    manifest['obs_staged'] = str(staged_obs)
    manifest['forecast_stage_root'] = str(run / 'input')
    manifest['forecast_staged_by_set'] = staged_by_set
    manifest['obs_stage_root'] = str(run / 'input' / 'obsproc')
    manifest.update(provenance(s))
    target = run / 'manifest.json'
    target.write_text(json.dumps(manifest, indent=2)+'\n')
    print(
        f"Staged {len(staged_by_set) + 1} symlinks "
        f"and wrote: {target}"
    )
    return target


def job_name(s: dict):
    """Compact PBS display name; full identity is in the job manifest."""
    model = s['forecast_id']
    tag = model.rsplit('_', 1)[-1][:3].lower()
    if re.fullmatch(r'rrfsmem[1-9]', model):
        tag = 'm0' + model[-1]
    identity = json.dumps([s['experiment'], model, s['case'], s['domain']])
    token = hashlib.sha256(identity.encode()).hexdigest()[:4]
    return f"vr_{tag}f{s['fhr']:03d}_{token}"


def write_job(s, manifest_path, info, folder):
    runner = {
        "precip": "run_precip.sh", "snowfall": "run_snowfall.sh",
        "radar": "run_radar.sh", "severe": "run_severe.sh",
    }.get(s.get("verification_case"), "run_grid2obs.sh")
    name = job_name(s)
    source = Path(info['source_snapshot']['root'])
    info['command'] = ['bash', str(source/'scripts/stats'/runner), str(manifest_path)]
    job = folder/'run.pbs'
    record = folder/'attempt.json'
    jc.atomic_json(record, info)
    r = s['resources']
    lines = pbs_directives(r, name, folder/'run.log') + [
        'set -euo pipefail',
        f'export OMP_NUM_THREADS={r["threads"]}',
        f'export VR_EVS_ROOT={shlex.quote(s["evs_root"])}',
        f'export VR_ENV_SETUP={shlex.quote(s["env_setup"])}',
        f'export VR_FIX_ROOT={shlex.quote(s["fix_root"])}',
        f'export VR_MACHINE={shlex.quote(str(s["machine"]["name"]))}',
        f'{shlex.quote(sys.executable)} {shlex.quote(str(source/"scripts/run_attempt.py"))} {shlex.quote(str(record))}',
        '',
    ]
    job.write_text('\n'.join(lines))
    job.chmod(0o750)
    print(f'Created PBS job: {job}')
    return job


def managed_layout(task, cfg):
    """Keep the EVS staging layout inside scratch; expose published task output."""
    legacy = Path(task['run_dir'])
    name, model = cfg['experiment']['name'], task['forecast_id']
    case = legacy.name[len(name)+1:] if legacy.name.startswith(name+'_') else legacy.name
    out = Path(cfg['output']['root'])/name
    task.update(output_dir=str(out), case=case, job_dir=str(out/'jobs'/model/case),
                legacy_dirs=[str(legacy),str(out/model/case)],
                run_dir=str(out/'stats'/model/case))
    return task


def stage_attempt(task, stage_fn, value, config, bundle, write=True):
    jobs = Path(task['job_dir'])
    folder = jobs/'attempts'/value['attempt']
    work = Path(value['scratch'])
    from ush.reproducibility import setup_path, setup_record, staged_inputs
    child = dict(task, run_dir=str(work))
    child['env_setup'] = setup_path(task['env_setup'], REPO, bundle)
    if task.get('outlooks'):
        child['spcotlk_root'] = str(work/'input/outlooks')
    info = dict(kind='stats', jobs=str(jobs), output=task['output_dir'],
                case=task['case'], model=task['forecast_id'], attempt=value['attempt'],
                scratch=str(work), keep_on_success=task['scratch']['keep_on_success'],
                source_snapshot=bundle)
    try:
        info['machine_setup']=setup_record(child['env_setup'])
        manifest = stage_fn(child)
        staged = jc.read_json(manifest)
        staged.update(source_snapshot=bundle, machine_setup=info['machine_setup'],
                      staged_inputs=staged_inputs(work))
        jc.atomic_json(manifest, staged)
        jc.atomic_json(folder/'manifest.json', staged)
        jc.atomic_json(folder/'attempt.json', info)
        jc.atomic_yaml(folder/'configuration.yaml', config)
        if write:
            return write_job(child, manifest, info, folder)
    except BaseException as error:
        jc.record(jobs,value,state='failed',error=str(error))
        raise


def plan_tasks(cfg, canonical, config_path, args, machine, machine_path):
    """Build all model tasks and input requirements, without staging or submitting."""
    needs, prepared = [], []
    apply_machine(cfg,machine)
    forecast_defaults(cfg,machine)
    apply_defaults(cfg, cache_defaults(cfg, machine.get("paths", {})))
    family=next(iter(cfg["verification"]))
    if family=="grid2obs":
        context={'cfg':cfg,'machine':machine,'machine_cfg':machine_path}
        requests=grid2obs_requests(cfg)
        for init_date,cycle,hour in requested_cases(cfg):
            for obs_type,_ in requests:
                task=spec(config_path,args.evs_root,fhr_override=hour,
                          init_date_override=init_date,cycle_override=cycle,
                          obs_type_override=obs_type,context=context)
                managed_layout(task,cfg)
                needs.extend(requirements(task,cfg))
                needs.extend(forecast_requirements(task,cfg))
                prepared.append((task,show_plan,stage))
    else:
        request_fn,build,show,stage_fn={
            'precip':(precip_request,build_precip_task,show_precip_plan,stage_precip_task),
            'snowfall':(snowfall_request,build_snowfall_task,show_snowfall_plan,stage_snowfall_task),
            'radar':(radar_request,build_radar_task,show_radar_plan,stage_radar_task),
            'severe':(severe_request,build_severe_task,show_severe_plan,stage_severe_task),
        }[family]
        requests=request_fn(cfg)
        evs_root=expand(args.evs_root or os.getenv('VERIF_REGIONAL_EVS_ROOT') or str(REPO/'evs'))
        exp_env=cfg.get('environment',{})
        site_env=machine.get('environment',{})
        def environment_path(key):
            value=exp_env.get(key) or site_env.get(key)
            return str(expand(value,config_path.parent if exp_env.get(key) else machine_path.parent)) if value else ''
        for day,cycle,hour in requested_cases(cfg):
            for request in requests:
                task=build(cfg,day,cycle,hour,evs_root,*request)
                task.update(machine=machine,machine_config=str(machine_path),
                            env_setup=environment_path('setup_script'),fix_root=environment_path('fix_root'),
                            variables=task.get('variables',['APCP']),observation_mapping=False,
                            prepared_cache=prepared_root(cfg))
                resolve_task(task,cfg.get('observations',{}))
                task['required_evs_files'].extend(wcoss2_dependencies(task['env_setup']))
                managed_layout(task,cfg)
                needs.extend(requirements(task,cfg))
                needs.extend(forecast_requirements(task,cfg))
                prepared.append((task,show,stage_fn))
    return prepared,needs


def execute_requests(args, config_path, raw):
    """Preflight the entire request; prepare all jobs before issuing qsub."""
    configs=resolve_verification(config_path,raw,args.command)
    if args.command=='status':
        cfg=configs[0][0]
        out=Path(cfg['output']['root'])/cfg['experiment']['name']
        jobs=out/'jobs'
        inventory=jobs/'tasks.json'
        if not inventory.is_file():
            print(f'{out.name}: no tracked verification tasks (use stats plan or submit)')
            return 0
        from collections import Counter
        counts=Counter()
        for relative in jc.read_json(inventory):
            task_jobs=jobs/relative
            if (task_jobs/'status.json').is_file():
                with jc.lock(task_jobs):
                    current=jc.refresh(task_jobs)
                    value=jc.status_record(task_jobs)
            else:
                current,value='not_submitted',{}
            counts[current]+=1
            print(f'{relative}: {current}'+(f' (PBS {value["job_id"]})' if value.get('job_id') else ''))
        print('Task status: '+', '.join(f'{k}={v}' for k,v in sorted(counts.items())))
        return 0
    all_tasks,all_needs=[],[]
    machine_path=expand(configs[0][0]['machine']['profile'],config_path.parent)
    machine=read_yaml(machine_path)
    for cfg,canonical in configs:
        if 'verification' not in cfg:
            all_needs.extend(native_requirements(cfg,machine))
            continue
        tasks,needs=plan_tasks(cfg,canonical,config_path,args,machine,machine_path)
        all_tasks.extend(tasks)
        all_needs.extend(needs)
    if all_tasks:
        check_forecast_paths(task for task,_,_ in all_tasks)
        paths=[task['run_dir'] for task,_,_ in all_tasks]
        if len(paths)!=len(set(paths)):
            raise ValueError('Multiple verification tasks would write to the same directory')
    if args.command=='fetch':
        return fetch(args,configs[0][0],machine,all_needs)
    if not all_tasks: raise ValueError('No verification tasks selected')
    resources = resource_settings(machine, raw.get('resources'))
    scratch = scratch_settings(machine, configs[0][0].get('scratch'), machine_path, configs[0][0]['output']['root'])
    out = Path(all_tasks[0][0]['output_dir'])
    effective = dict(raw, resources=resources, scratch=scratch,
                     machine={'profile':str(machine_path)}, output={'root':str(out.parent)})
    effective['resolved_models']={cfg.get('model',cfg.get('forecast',{})).get('id',cfg['experiment'].get('model','model')): cfg for cfg,_ in configs}
    identity = [jc.science(cfg) for cfg,_ in configs]
    identity = json.loads(json.dumps(identity, default=str))
    first=all_tasks[0][0]
    evs=Path(first['evs_root'])
    identity.append({'evs_root':str(evs),'evs_revision':evs_revision(evs),
                     'env_setup':first.get('env_setup'),'fix_root':first.get('fix_root')})
    for task,_,_ in all_tasks:
        task.update(resources=resources, scratch=scratch)
        if any(Path(p).exists() for p in task['legacy_dirs']):
            raise ValueError(f'Prior legacy verification output exists for {task["case"]}. Use a new experiment name.')
    jc.experiment(out,'stats',identity)
    from ush.preflight import section, summary
    print(f'Verification request: {out.name}\nOutput: {out}')
    section('Verification settings')
    print(f'  Resources: {describe_resources(resources)}\n  Scratch: {scratch["root"]} (keep on success: {scratch["keep_on_success"]})')
    section('Verification tasks and inputs')
    if args.command=='plan' and all_needs:
        print('Archive inputs may be needed. Use stats fetch CONFIG.yaml --preview for an offline preview.')
    errors, warnings, blockers = [], [], []
    ready=[]
    inventories={}
    from collections import Counter
    counts=Counter()
    for task,show,stage_fn in all_tasks:
        jobs=Path(task['job_dir'])
        if args.command!='plan' and (jobs/'status.json').is_file():
            with jc.lock(jobs):
                current=jc.refresh(jobs)
        else:
            current=jc.state(jobs)
        counts[current]+=1
        label=f'{task["forecast_id"]}/{task["case"]}'
        force=args.force
        if not jc.eligible(current,force):
            print(f'{label}: {current}; '+('review status before resubmitting' if current in ('unknown','submitting') else 'skipping'))
            if current in ('unknown','submitting'):
                blockers.append(f'{label}: submission state uncertain; check stats status.')
            continue
        print(f"\n{'='*50}\n{label}: {current}"+(' (retry)' if current in ('failed','interrupted') else '')+f"\n{'='*50}")
        grid=show is show_plan
        if grid:
            problems=show(task,check_field=args.check_fields)
        else:
            if args.check_fields: task['field_issues']=check_gridded_fields(task,inventories)
            problems=show(task)
        errors.extend(f'{label}: {problem}' for problem in problems)
        warnings.extend(task.get('preflight_warnings', []))
        if not problems:
            ready.append((task,stage_fn))
    # Shared summary with plot plan; repeated inventory limitations are shown once.
    summary(errors, list(dict.fromkeys(warnings)), blockers)
    print('Task status: '+', '.join(f'{k}={v}' for k,v in sorted(counts.items())))
    if args.command=='plan':
        print(f'{len(ready)} tasks ready for submission or staging.')
        return int(bool(errors or blockers))
    if errors:
        raise RuntimeError('Verification preflight failed; no new jobs submitted')
    if blockers:
        print('Uncertain tasks will not be submitted; other eligible tasks may proceed.')
    if args.command=='submit' and len(ready)>args.max_submit:
        raise ValueError(f'{len(ready)} tasks require submission, exceeding --max-submit={args.max_submit}')
    if not ready:
        print('No new jobs needed.')
        return 0
    jc.experiment(out,'stats',identity,effective)
    jc.atomic_json(out/'jobs/tasks.json',[str(Path(t['job_dir']).relative_to(out/'jobs')) for t,_,_ in all_tasks])
    from ush.reproducibility import snapshot
    bundle=snapshot(REPO,out/'jobs')
    staged=[]
    # Stage all selected tasks first, as before; no PBS calls on input/staging failure.
    for task,stage_fn in ready:
        jobs=Path(task['job_dir'])
        with jc.lock(jobs):
            value,current=jc.reserve(jobs,scratch['root'],Path(out.name)/task['forecast_id']/task['case'],force=args.force)
            if value is None:
                print(f'{task["case"]}: {current}; skipping')
                continue
            job=stage_attempt(task,stage_fn,value,effective,bundle,write=args.command!='stage')
            staged.append((jobs,value['attempt'],job))
    if args.command=='submit':
        for jobs,attempt,job in staged:
            with jc.lock(jobs):
                jc.submit(jobs,attempt,job)
    label={'stage':'staged','write-job':'job_written','submit':'submitted'}[args.command]
    print(f'Summary: {len(staged)} {label}, {len(all_tasks)-len(staged)} skipped')
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == 'plot':
        from scripts.plots.run import main as plot_main
        return plot_main(argv[1:])
    explicit=bool(argv and argv[0]=='stats')
    if explicit: argv=argv[1:]
    if not explicit and (not argv or argv==['--help'] or argv==['-h']):
        print('Regional verification and plotting\n  driver.py stats --help   verification, archive retrieval and job status\n  driver.py plot --help    plotting, inspection and job status\nLegacy verification commands without stats remain supported.')
        return 0
    parser = argparse.ArgumentParser(prog='driver.py stats',description=__doc__, epilog="fetch submits an archive transfer if needed; use fetch --preview to only list missing inputs. For independent plotting: driver.py plot --help")
    parser.add_argument(
        'command',
        choices=['plan', 'stage', 'write-job', 'submit', 'status', 'list-variables', 'list-settings', 'fetch']
    )
    parser.add_argument('config', type=Path, nargs='?')
    parser.add_argument('--model', default='rrfs')
    parser.add_argument('--obs', default='metar')
    parser.add_argument('--evs-root', help='Use existing EVS tree (e.g. extracted zip) instead of ./evs')
    parser.add_argument(
        '--check-fields', 
        action='store_true', 
        help='Check supported forecast GRIB2 fields using wgrib2')
    parser.add_argument(
        "--max-submit", 
        type=int,
        default=12,
        help="Maximum PBS jobs to submit in one invocation (default: 12)",
    )
    parser.add_argument('--force',action='store_true',help='Recompute previously completed tasks (plan, write-job, submit)')
    transfer = parser.add_mutually_exclusive_group()
    transfer.add_argument('--preview', action='store_true', help='fetch: show missing inputs without submitting or contacting HPSS')
    transfer.add_argument('--pbs', action='store_true', help=argparse.SUPPRESS)  # legacy explicit submission
    transfer.add_argument('--execute', action='store_true', help='fetch: run on a transfer node')
    args = parser.parse_args(argv)
    if args.force and args.command not in ('plan','write-job','submit'):
        parser.error('--force applies to plan, write-job and submit')
    if args.max_submit<1: parser.error('--max-submit must be positive')
    if args.command != 'fetch' and (args.preview or args.pbs or args.execute):
        parser.error('--preview, --pbs and --execute apply only to fetch')
    try:
        if args.command == 'list-settings':
            print('Verification request:\n  name                     request/output name\n  models                   list of operational IDs, or mapping of custom names\n    verification_profile   rrfs, rrfsmem, hrrr (custom IDs need a profile)\n    member                 member number for rrfsmem\n    input                  per-model forecast root/template(s)\n    overrides              dates and selection\n  dates                    by: init or valid; start/end or days\n  selection                domain (default conus), init_hours, valid_hours,\n                           forecast_hours (list, range or by-hour schedule)\n  verification             one family: grid2obs, precip, snowfall, radar, severe\n  input                    common forecast root, template or templates\n  observations             prepbufr, ccpa, mrms, nohrsc, spc; optional EVS prep/cache\n  output.root              output directory\n  machine.profile          machine configuration YAML\n  resources                account, queue, memory, walltime, cpus, threads\n  scratch                  root, keep_on_success\n  archive                  root; forecasts: true only for operational data\nSee parm/examples/configuration/ and scripts/stats/configuration.md.\nFor plotting: driver.py plot list settings')
            return 0
        if args.command == 'list-variables':
            evs_root = expand(
                args.evs_root
                or os.getenv('VERIF_REGIONAL_EVS_ROOT')
                or str(REPO / 'evs')
            )

            catalog = discover(
                evs_root, args.model, args.obs
            )

            print(f"EVS: {evs_root}")
            print(f"Model: {args.model}  Observations: {args.obs}")
            print()
            print(
                f"{'Variable':<20} {'Status':<18} Notes"
            )
            print("-" * 75)

            for name, info in catalog.items():
                print(
                    f"{name:<20} "
                    f"{info['status']:<18} "
                    f"{info['reason']}"
                )

            print(f"\n{len(catalog)} EVS-defined variables")
            return 0

        if args.config is None:
            parser.error(
                f"Configuration YAML required for {args.command}"
            )
        config_path = args.config.resolve()
        return execute_requests(args,config_path,read_yaml(config_path))

    except (
        ValueError,
        KeyError,
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
        TypeError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

if __name__ == '__main__':
    sys.exit(main())

