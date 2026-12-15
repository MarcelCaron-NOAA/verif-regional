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
    before = len(df)
    df = df.drop_duplicates(subset=subset)
    if len(df) < before:
        print(f'  Removed {before-len(df)} identical duplicate records')
    key = ['DATASET_ID','X'] + CASE
    if df.duplicated(key).any():
        raise ValueError('Conflicting records for a forecast case: select a unique DESC/source or refine filters')
    if not enabled or len(datasets) == 1:
        return df
    pieces = []
    for x, group in df.groupby('X', sort=True):
        groups = {name:g for name,g in group.groupby('DATASET_ID')}
        if require_all_x and set(groups) != set(datasets):
            print(f'  Dropping {x}: not present in every dataset (EVS common-x convention)')
            continue
        indexes = {name:pd.MultiIndex.from_frame(g[CASE]) for name,g in groups.items()}
        common = None
        for idx in indexes.values():
            common = idx if common is None else common.intersection(idx)
        if common.empty:
            sizes = ', '.join(f'{k}={len(v)}' for k,v in indexes.items())
            raise ValueError(f'Equalization failed at {x}: {sizes}; common cases=0. Refine filters or explicitly set processing.equalization.enabled: false')
        if len(groups) < len(datasets):
            print(f'  {x}: only {len(groups)}/{len(datasets)} datasets; missing curves will have gaps')
        for name,g in groups.items():
            pieces.append(g.loc[indexes[name].isin(common)])
    if not pieces:
        raise ValueError('Equalization left no common x values; inspect data coverage or explicitly disable equalization')
    return pd.concat(pieces, ignore_index=True)
