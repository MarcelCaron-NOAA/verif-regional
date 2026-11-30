
"""Plan input dependencies for EVS CAM precipitation verification."""

import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess

from ush.model_profiles import get_staging_template, validate_member

# EVS-supported CONUS CCPA combinations implemented by this runner.
ACCUMULATIONS = (1, 3, 24)
STATISTICS = ("categorical", "neighborhood")
PROFILES = ("rrfs", "hrrr", "rrfsmem")
SUPPORTED = {
    (profile, "conus", "ccpa", accumulation, statistic)
    for profile in PROFILES
    for accumulation in ACCUMULATIONS
    for statistic in STATISTICS
}


def required_evs_files(profile):
    return (
        f"parm/evs_config/cam/config.evs.prod.prep.cam.atmos.precip.{profile}",
        f"parm/evs_config/cam/config.evs.prod.stats.cam.atmos.precip.{profile}",
        "parm/metplus_config/prep/cam/precip/PCPCombine_fcstCAM.conf",
        "parm/metplus_config/stats/cam/precip/PCPCombine_obsCCPA.conf",
        "parm/metplus_config/stats/cam/precip/GridStat_fcstCAM_obsCCPA.conf",
        "parm/metplus_config/machine.conf",
    )


def expanded_path(value):
    return Path(
        os.path.expanduser(os.path.expandvars(str(value)))
    ).resolve()


def nonempty_file(path):
    return path.is_file() and path.stat().st_size > 0


def precip_request(cfg):
    verification = cfg.get("verification", {})

    if not isinstance(verification, dict) or set(verification) != {"precip"}:
        raise ValueError(
            "Expected verification.precip as the verification request"
        )

    precip = verification["precip"]

    if not isinstance(precip, dict) or set(precip) != {"ccpa"}:
        raise ValueError(
            "Currently precipitation supports only precip.ccpa"
        )

    options = precip["ccpa"]

    if not isinstance(options, dict) or set(options) != {
        "accumulations", "statistics"
    }:
        raise ValueError(
            "precip.ccpa requires accumulations and statistics"
        )

    accumulations = options["accumulations"]
    statistics = options["statistics"]

    if (
        not isinstance(accumulations, list)
        or not accumulations
        or any(type(a) is not int for a in accumulations)
        or any(a not in ACCUMULATIONS for a in accumulations)
        or len(accumulations) != len(set(accumulations))
    ):
        raise ValueError(
            "precip.ccpa.accumulations must contain "
            "distinct supported accumulation periods: [1, 3, 24]"
        )

    if (
        not isinstance(statistics, list)
        or not statistics
        or any(
            s not in STATISTICS
            for s in statistics
        )
        or len(statistics) != len(set(statistics))
    ):
        raise ValueError(
            "precip.ccpa.statistics must contain distinct "
            "values from [categorical, neighborhood]"
        )

    return [
        (accumulation, statistic)
        for accumulation in accumulations
        for statistic in statistics
    ]


def ccpa_relative(valid, accumulation):
    """Resolve operational CCPA six-hour storage directories."""
    if valid.hour == 0:
        directory_hour = 0
        directory_date = valid
    else:
        directory_hour = ((valid.hour - 1) // 6 + 1) * 6
        directory_date = valid

        if directory_hour == 24:
            directory_hour = 0
            directory_date = valid + dt.timedelta(days=1)

    return (
        f"ccpa.{directory_date:%Y%m%d}/"
        f"{directory_hour:02d}/"
        f"ccpa.t{valid:%H}z."
        f"{accumulation:02d}h.hrap.conus.gb2"
    )



def resolve_ccpa(root, valid, accumulation, source="auto"):
    """Choose the first complete set of EVS-compatible CCPA buckets."""
    hierarchy = {1: (1,), 3: (3, 1), 24: (24, 3, 1)}
    if accumulation not in hierarchy:
        raise ValueError(f"Unsupported CCPA accumulation: {accumulation}")

    if source == "auto":
        candidates = hierarchy[accumulation]
    elif source == "direct":
        candidates = (accumulation,)
    elif source == "hourly":
        candidates = (1,)
    elif source == "3hourly" and accumulation in (3, 24):
        candidates = (3,)
    else:
        raise ValueError(
            "CCPA source must be auto, direct, hourly, or 3hourly "
            "(3hourly requires a 3- or 24-hour accumulation)"
        )

    for bucket in candidates:
        files = []
        for offset in range(accumulation - bucket, -1, -bucket):
            end = valid - dt.timedelta(hours=offset)
            files.append((root / ccpa_relative(end, bucket), end))
        if all(nonempty_file(path) for path, _ in files):
            return bucket, files

    # Return the last candidate so the existing preflight reports missing files.
    return bucket, files


def build_precip_task(
    cfg, init_date, cycle, fhr, evs_root, accumulation, statistic,
):
    experiment = cfg["experiment"]
    model_cfg = cfg["model"]

    profile = model_cfg["verification_profile"]
    model_id = model_cfg["id"]
    domain = experiment["domain"]

    if (
        profile, domain, "ccpa", accumulation, statistic
    ) not in SUPPORTED:
        raise ValueError(
            "Unsupported precipitation verification combination: "
            f"{profile}/{domain}/ccpa/{accumulation}/{statistic}"
        )

    member = validate_member(profile, model_cfg.get("member"))

    if not isinstance(model_id, str) or not re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_]*", model_id
    ):
        raise ValueError("Invalid model.id")

    if not re.fullmatch(
        r"[A-Za-z0-9_-]+", experiment["name"]
    ):
        raise ValueError("Invalid experiment.name")

    init = dt.datetime.strptime(
        f"{init_date}{int(cycle):02d}", "%Y%m%d%H"
    )
    fhr = int(fhr)
    valid = init + dt.timedelta(hours=fhr)

    if fhr < accumulation:
        raise ValueError("Forecast lead is shorter than accumulation")

    if accumulation == 3 and valid.hour % 3 != 0:
        raise ValueError(
            "3-hour CCPA verification requires a 3-hourly valid time"
        )

    if accumulation == 24 and valid.hour != 12:
        raise ValueError(
            "24-hour CCPA verification requires a 12Z valid time"
        )

    input_cfg = cfg["input"]
    input_root = expanded_path(input_cfg["root"])

    templates = input_cfg.get("templates", {})
    if not isinstance(templates, dict):
        raise ValueError("input.templates must be a mapping")

    if "template" in input_cfg and "templates" in input_cfg:
        raise ValueError(
            "Use input.template or input.templates, not both"
        )

    staging_template = get_staging_template(profile)
    template = input_cfg.get(
        "template",
        templates.get("surface", staging_template),
    )

    forecast_inputs = []

    for lead in range(
        fhr - accumulation + 1,
        fhr + 1,
    ):
        fields = {
            "init_date": init.strftime("%Y%m%d"),
            "cycle": init.strftime("%H"),
            "fhr": lead,
            "member": member,
            "valid_date": (
                init + dt.timedelta(hours=lead)
            ).strftime("%Y%m%d"),
            "valid_hour": (
                init + dt.timedelta(hours=lead)
            ).strftime("%H"),
        }

        source = input_root / template.format(**fields)

        staged_relative = staging_template.format(**fields)

        forecast_inputs.append({
            "lead": lead,
            "source": str(source),
            "relative": staged_relative,
        })

    observations = cfg.get("observations", {})

    if "ccpa_root" not in observations:
        raise ValueError(
            "Set observations.ccpa_root to the installed CCPA "
            "version root, e.g. /lfs/h1/ops/prod/com/ccpa/v4.2"
        )

    ccpa_root = expanded_path(observations["ccpa_root"])

    obs_acc, obs_files = resolve_ccpa(
        ccpa_root, 
        valid, 
        accumulation,
        source=observations.get("ccpa_source", "auto"),
    )

    ccpa_inputs = []

    for source, obs_valid in obs_files:
        filename = source.name

        ccpa_inputs.append({
            "source": str(source),
            # Staged layout expected by EVS's CCPA PCPCombine.
            "relative": (
                f"atmos.{obs_valid:%Y%m%d}/ccpa/{filename}"
            ),
        })

    output_root = expanded_path(cfg["output"]["root"])

    case_name = (
        f"{experiment['name']}_{init:%Y%m%d%H}_"
        f"f{fhr:03d}_precip_ccpa_"
        f"{accumulation:02d}h_{statistic}"
    )
    evs_root = expanded_path(evs_root)

    return {
        "verification_case": "precip",
        "experiment": experiment["name"],
        "model": profile,
        "forecast_id": model_id,
        "member": member,
        "domain": domain,
        "init_date": init.strftime("%Y%m%d"),
        "cycle": init.strftime("%H"),
        "fhr": fhr,
        "vdate": valid.strftime("%Y%m%d"),
        "vhour": valid.strftime("%H"),
        "accumulation": accumulation,
        "statistic": statistic,
        "obs_type": "ccpa",
        "obs_acc": obs_acc,
        "forecast_inputs": forecast_inputs,
        "ccpa_inputs": ccpa_inputs,
        "run_dir": str(output_root / case_name),
        "evs_root": str(evs_root),
        "required_evs_files": list(required_evs_files(profile)),
    }


def show_precip_plan(task):
    print(f"Case:    {task['experiment']}")
    print(
        f"Model:   {task['forecast_id']} "
        f"(EVS profile: {task['model']})"
    )
    print(
        "Verify:  CONUS CCPA APCP "
        f"{task['accumulation']}-hour {task['statistic']}"
    )
    print(
        f"Init:    {task['init_date']} {task['cycle']}Z "
        f"F{task['fhr']:03d}"
    )
    print(f"Valid:   {task['vdate']} {task['vhour']}Z")

    problems = []

    print("Forecast inputs:")
    for item in task["forecast_inputs"]:
        path = Path(item["source"])
        print(f"  F{item['lead']:03d}: {path}")
        if not nonempty_file(path):
            problems.append(f"Forecast missing/empty: {path}")

    print(
        f"CCPA inputs ({task['obs_acc']:02d}-hour buckets):"
    )
    for item in task["ccpa_inputs"]:
        path = Path(item["source"])
        print(f"  {path}")
        if not nonempty_file(path):
            problems.append(f"CCPA missing/empty: {path}")

    print(f"Output:  {task['run_dir']}")
    grid = {
        "categorical": "G212",
        "neighborhood": "G240",
    }[task["statistic"]]

    print(
        f"Grid:    {grid} "
        f"(EVS {task['statistic']} configuration)"
    )
    print("Runtime: Not checked during planning")

    for relative in task["required_evs_files"]:
        path = Path(task["evs_root"]) / relative
        if not path.is_file():
            problems.append(f"Missing EVS dependency: {path}")

    if problems:
        print("\nPreflight issues:")
        for problem in problems:
            print(f"  - {problem}")
    else:
        print("\nPreflight: Passed. No blocking input issues found.")

    return problems


def stage_precip_task(task):
    """Stage inputs and create a reproducible precipitation manifest."""
    run = Path(task["run_dir"])
    fcst_root = run / "input" / "forecast"
    obs_root = run / "input" / "ccpa"

    for folder in ("input", "jobs", "logs", "work"):
        (run / folder).mkdir(parents=True, exist_ok=True)

    def link_input(source, destination):
        source = Path(source)
        if not nonempty_file(source):
            raise FileNotFoundError(f"Missing input: {source}")

        destination.parent.mkdir(parents=True, exist_ok=True)

        if destination.is_symlink():
            if destination.resolve() == source.resolve():
                return
            raise RuntimeError(
                f"Refusing to replace symlink: {destination}"
            )
        if destination.exists():
            raise RuntimeError(
                f"Refusing to replace file: {destination}"
            )

        destination.symlink_to(source)

    for item in task["forecast_inputs"]:
        link_input(
            item["source"],
            fcst_root / item["relative"],
        )

    for item in task["ccpa_inputs"]:
        link_input(
            item["source"],
            obs_root / item["relative"],
        )

    manifest = {
        key: value
        for key, value in task.items()
        if key != "machine"
    }

    manifest["forecast_stage_root"] = str(fcst_root)
    manifest["ccpa_stage_root"] = str(obs_root)

    manifest["evs_fingerprints"] = {
        path: hashlib.sha256(
            (Path(task["evs_root"]) / path).read_bytes()
        ).hexdigest()
        for path in task["required_evs_files"]
    }

    try:
        manifest["evs_git_sha"] = subprocess.check_output(
            ["git", "-C", task["evs_root"], "rev-parse", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        manifest["evs_git_sha"] = None

    target = run / "manifest.json"
    target.write_text(json.dumps(manifest, indent=2) + "\n")

    print(
        f"Staged {len(task['forecast_inputs']) + len(task['ccpa_inputs'])} "
        f"input symlinks and wrote: {target}"
    )
    return target

