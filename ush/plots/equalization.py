"""Intersect forecast case keys, not matched pairs, within each x group."""
import pandas as pd

CASE = ['INIT','VALID','LEAD_HOURS','OBS_VALID_BEG','OBS_VALID_END','FCST_VALID_BEG',
        'FCST_THRESH','OBS_THRESH','FCST_LEV','OBS_LEV']


def equalize(df, datasets, enabled=True, require_all_x=False):
    if df.empty:
        raise ValueError('No rows available after filtering')
    missing = set(datasets) - set(df.DATASET_ID)
    if missing:
        raise ValueError(f'No selected records for datasets {sorted(missing)}; inspect selections')
    # Reject competing records for the same forecast and facet. Exact duplicate
    # input rows are removed with a diagnostic rather than counted twice.
    subset = [c for c in df.columns if c != 'SOURCE_FILE']
    duplicates = df.duplicated(subset=subset)
    if duplicates.any():
        print(f'  Removed {int(duplicates.sum())} identical duplicate records')
        df = df.loc[~duplicates]
    key = ['DATASET_ID','X'] + CASE
    if df.duplicated(key).any():
        raise ValueError('Conflicting records for a forecast case: select a unique DESC/source or refine filters')
    if not enabled or len(datasets) == 1:
        return df
    # After duplicate handling each case has at most one row per dataset.
    # Count its presence once across the whole frame, rather than building
    # a new MultiIndex for every x coordinate and every dataset.
    df = df.loc[df.X.notna()]
    group = df.groupby('X', sort=False)
    population = group.DATASET_ID.transform('nunique')
    case_size = df.groupby(['X'] + CASE, sort=False, dropna=False).DATASET_ID.transform('size')
    matched = case_size.eq(population)
    if require_all_x:
        matched &= population.eq(len(datasets))
    # Preserve the previous diagnostics, including partial coverage and the
    # first failing x. Only construct groups if diagnostics are necessary.
    summary = pd.DataFrame({'X':df.X, 'population':population, 'matched':matched}).groupby('X',sort=True).agg(
        population=('population','first'), matched=('matched','any'))
    for x, item in summary.loc[(summary.population != len(datasets)) | ~summary.matched].iterrows():
        if require_all_x and item.population != len(datasets):
            print(f'  Dropping {x}: not present in every dataset (EVS common-x convention)')
            continue
        if not item.matched:
            sizes = ', '.join(f'{k}={v}' for k,v in df.loc[df.X.eq(x)].groupby('DATASET_ID').size().items())
            raise ValueError(f'Equalization failed at {x}: {sizes}; common cases=0. Refine filters or explicitly set processing.equalization.enabled: false')
        print(f'  {x}: only {int(item.population)}/{len(datasets)} datasets; missing curves will have gaps')
    if not matched.any():
        raise ValueError('Equalization left no common x values; inspect data coverage or explicitly disable equalization')
    # Match the original x/dataset ordering, including source order within
    # each group (important for seeded case bootstrap resampling).
    return (df.loc[matched].sort_values('DATASET_ID',kind='mergesort')
            .sort_values('X',kind='mergesort').reset_index(drop=True))
