"""Known equivalent MET metadata conventions, not general unit conversion."""
import re


def precipitation_unit(variable, unit):
    """Water-equivalent APCP depth: 1 mm corresponds to 1 kg m^-2.

    Restrict to accumulated precipitation, never arbitrary mm-valued fields.
    """
    if not re.fullmatch(r'APCP(?:_\d+)?', str(variable), re.I):
        return unit
    spelling = re.sub(r'\s+', '', str(unit).lower()).replace('²', '2').replace('−', '-').replace('**', '^')
    if spelling in ('mm', 'kg/m^2', 'kg/m2', 'kgm^-2', 'kgm-2'):
        return 'kg/m^2'
    return unit


def normalize_precipitation(frame, family):
    """Reconcile explicitly equivalent CCPA accumulation metadata for plotting.

    Native numeric thresholds and statistical payloads are unchanged. The
    duration must agree with the explicit accumulation level on BOTH sides.
    Other observation products, level types and units remain distinct.
    """
    if family != 'precip' or frame.empty:
        return frame
    out = frame.copy()
    changes = 0
    for duration in (1, 3, 6, 24):
        names = ('APCP', f'APCP_{duration:02d}', f'APCP_{duration}')
        mask = (out.FCST_LEV.eq(f'A{duration}') & out.OBS_LEV.eq(f'A{duration}')
                & out.FCST_VAR.str.upper().isin(names) & out.OBS_VAR.str.upper().isin(names)
                & out.OBTYPE.str.upper().isin(('CCPA', f'{duration}HRCCPA')))
        for side in ('FCST', 'OBS'):
            units = out[f'{side}_UNITS'].map(lambda u: precipitation_unit('APCP', u))
            mask &= units.eq('kg/m^2')
        canonical = {'FCST_VAR': f'APCP_{duration:02d}', 'OBS_VAR': f'APCP_{duration:02d}',
                     'FCST_UNITS': 'kg/m^2', 'OBS_UNITS': 'kg/m^2', 'OBTYPE': 'CCPA'}
        changed = mask & (out[list(canonical)] != list(canonical.values())).any(axis=1)
        changes += int(changed.sum())
        for col, value in canonical.items():
            out.loc[mask, col] = value
    if changes:
        print(f'  Normalized equivalent CCPA precipitation metadata for {changes:,} records (native thresholds and scores unchanged)', flush=True)
    return out


def normalize_snowfall(frame, family):
    """EVS RAP and CAM ASNOW metadata, with explicit duration and metre units.

    RAP GridStat_fcstRAP_obsNOHRSC uses ASNOW_A06/A24, Z0, m,
    and 06hrNOHRSC/24hrNOHRSC; CAM uses ASNOW_06/24 and NOHRSC.
    No conversion of counts or thresholds. Do not equate snow depth or SWE
    with accumulated snowfall, or unverified level/unit conventions.
    """
    if family != 'snowfall' or frame.empty:
        return frame
    out = frame.copy()
    changes = 0
    for duration in (6,24):
        names = ('ASNOW', f'ASNOW_{duration:02d}', f'ASNOW_A{duration:02d}',
                 f'ASNOW_A{duration}')
        mask = (out.FCST_LEV.eq('Z0') & out.OBS_LEV.eq(f'A{duration}')
                & out.FCST_VAR.str.upper().isin(names)
                & out.OBS_VAR.str.upper().isin(('ASNOW', f'ASNOW_{duration:02d}'))
                & out.OBTYPE.str.upper().isin(('NOHRSC', f'{duration}HRNOHRSC', f'{duration:02d}HRNOHRSC'))
                & out.FCST_UNITS.eq('m') & out.OBS_UNITS.eq('m'))
        canonical = {'FCST_VAR': f'ASNOW_{duration:02d}', 'OBS_VAR': 'ASNOW', 'OBTYPE': 'NOHRSC'}
        changes += int((mask & (out[list(canonical)] != list(canonical.values())).any(axis=1)).sum())
        for col,value in canonical.items():
            out.loc[mask,col] = value
    if changes:
        print(f'  Normalized equivalent NOHRSC ASNOW metadata for {changes:,} records (native thresholds and scores unchanged)', flush=True)
    return out


def normalize_mslp(frame, spec, kind):
    """Group EVS MSLP comparison products, without converting their values.

    EVS settings.py explicitly maps MSLP to MSLET/MSLMA against PRMSL.
    These are different forecast reduction products, not interchangeable raw
    variables. Normalize only the requested MSLP comparison at the verified
    surface level, observation type and units; keep raw product selections
    distinct. Source files and their metadata are not modified.
    """
    if (spec['family'] != 'grid2obs' or str(spec['variable']).upper() != 'MSLP'
            or kind != 'SL1L2' or frame.empty):
        return frame
    mask = (frame.FCST_VAR.str.upper().isin(('MSLET', 'MSLMA'))
            & frame.OBS_VAR.eq('PRMSL') & frame.FCST_LEV.eq('Z0')
            & frame.OBS_LEV.eq('Z0') & frame.OBTYPE.eq('ADPSFC')
            & frame.FCST_UNITS.eq('hPa') & frame.OBS_UNITS.eq('hPa'))
    if not mask.any():
        return frame
    out = frame.copy()
    # Keep actual product names in retained rows so duplicate-case checks
    # still detect competing products from the same dataset.
    out['SOURCE_FCST_VAR'] = out.FCST_VAR
    products = out.loc[mask, ['DATASET_ID', 'FCST_VAR']].drop_duplicates()
    detail = ', '.join(f'{row.DATASET_ID}: {row.FCST_VAR}' for row in products.itertuples(index=False))
    out.loc[mask, 'FCST_VAR'] = 'MSLP'
    print(f'  MSLP comparison: {detail} against PRMSL (forecast values unchanged)', flush=True)
    return out
