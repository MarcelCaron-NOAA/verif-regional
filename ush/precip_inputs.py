
"""Input dependency helpers for precipitation verification."""

from datetime import timedelta
from pathlib import Path


def forecast_accumulation_inputs(
    root, template, init, fhr, accumulation,
    bucket_hours=1
):
    """Resolve the forecast files required for an accumulation.

    The scientific accumulation is performed by EVS PCPCombine.
    This function only identifies required input files.
    """
    if accumulation <= 0 or bucket_hours <= 0:
        raise ValueError("Accumulation intervals must be positive")

    if accumulation % bucket_hours:
        raise ValueError(
            "Requested accumulation is not divisible "
            "by the forecast bucket interval"
        )

    if fhr < accumulation:
        raise ValueError(
            "Forecast lead is shorter than the accumulation"
        )

    root = Path(root)
    required = []

    for lead in range(
        fhr - accumulation + bucket_hours,
        fhr + 1,
        bucket_hours,
    ):
        relative = template.format(
            init_date=init.strftime("%Y%m%d"),
            cycle=init.strftime("%H"),
            fhr=lead,
            valid_date=(init + timedelta(hours=lead)).strftime("%Y%m%d"),
            valid_hour=(init + timedelta(hours=lead)).strftime("%H"),
        )
        required.append(root / relative)

    return required


def require_inputs(paths):
    """Fail explicitly if any accumulation input is missing."""
    missing = [
        path for path in paths
        if not path.is_file() or path.stat().st_size == 0
    ]

    if missing:
        raise FileNotFoundError(
            "Missing required precipitation inputs:\n  "
            + "\n  ".join(str(path) for path in missing)
        )

