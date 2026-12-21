"""Discover and parse MET STAT data, retaining source identity and provenance."""
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
import glob
import json
import os
import re
import shutil
import pandas as pd
from .configuration import merge, integer_choices

# Variable-length formats supported explicitly; fixed column positions are read
# from MET's installed versioned tables, never duplicated here.
SUPPORTED = {'SL1L2', 'SAL1L2', 'VL1L2', 'VAL1L2', 'VCNT', 'CTC', 'NBRCTC', 'NBRCNT', 'PSTD', 'PCT', 'CNT', 'CTS', 'MCTC'}


def schema_directory(override=None):
    if override:
        if not any(Path(override).glob('met_header_columns_V*.txt')):
            raise ValueError(f'No MET schema tables in configured directory {override}')
        return Path(override).resolve()
    candidates = [os.getenv('MET_TABLES'), os.getenv('MET_TABLE_DIR')]
    for key in ('MET_ROOT', 'met_ROOT', 'MET_BASE'):
        if os.getenv(key):
            root = Path(os.environ[key])
            candidates.extend([root, root / 'table_files', root / 'share/met/table_files'])
    exe = shutil.which('stat_analysis')
    if exe:
        candidates.append(Path(exe).resolve().parent.parent / 'share/met/table_files')
    for candidate in candidates:
        if candidate and any(Path(candidate).glob('met_header_columns_V*.txt')):
            return Path(candidate).resolve()
    raise ValueError('MET schema tables not found. Load MET or set runtime.schema_dir to its table_files directory.')


@lru_cache(maxsize=32)
def schemas(directory, version):
    match = re.match(r'^V?(\d+\.\d+)(?:\.\d+)?(?:[-_].*)?$', version, re.I)
    if not match:
        raise ValueError(f'Unrecognized MET version {version}')
    file = Path(directory) / f'met_header_columns_V{match[1]}.txt'
    if not file.is_file():
        raise ValueError(f'Missing schema for MET {version}: {file}')
    layouts = {}
    for line in file.read_text().splitlines():
        parts = line.split(':', 3)
        if len(parts) == 4 and parts[1].strip() == 'STAT':
            layouts[parts[2].strip()] = parts[3].split()
    prefixes = {tuple(cols[:cols.index('LINE_TYPE') + 1]) for cols in layouts.values() if 'LINE_TYPE' in cols}
    if len(prefixes) != 1:
        raise ValueError(f'Could not establish STAT header in {file}')
    return next(iter(prefixes)), layouts


def columns_for(layout, tokens, kind):
    if kind == 'MCTC':
        pos = layout.index('(N_CAT)')
        n = int(tokens[pos])
        if not 2 <= n <= 100 or layout[pos+1:pos+2] != ['F[0-9]*_O[0-9]*']:
            raise ValueError('Invalid or unsupported MCTC category layout')
        return layout[:pos] + ['N_CAT'] + [f'F{i}_O{j}' for i in range(n) for j in range(n)] + layout[pos+2:]
    if kind not in ('PCT', 'PSTD'):
        return layout
    # The MET table describes repeated columns with regex placeholders.
    # PCT has n thresholds, n-1 pairs of bin counts. PSTD has n thresholds.
    npos = layout.index('(N_THRESH)')
    n = int(tokens[npos])
    if n < 2:
        raise ValueError(f'Invalid {kind} N_THRESH={n}')
    if kind == 'PCT':
        if layout[npos+1:] != ['THRESH_[0-9]*', 'OY_[0-9]*', 'ON_[0-9]*']:
            raise ValueError('Unknown PCT repeated-column layout')
        columns = layout[:npos] + ['N_THRESH']
        for i in range(1, n):
            columns += [f'THRESH_{i}', f'OY_{i}', f'ON_{i}']
        return columns + [f'THRESH_{n}']
    if layout[-1] != 'THRESH_[0-9]*':
        raise ValueError('Unknown PSTD repeated-column layout')
    return layout[:npos] + ['N_THRESH'] + layout[npos+1:-1] + [f'THRESH_{i}' for i in range(1, n+1)]


def _template(template, model, family, valid):
    def replace(match):
        name = match[1]
        if name.lower().startswith('valid?fmt='):
            return valid.strftime(name.split('=', 1)[1]) if valid is not None else '*'
        values = {'model': model, 'family': family, 'run_case': family, 'valid_date': valid.strftime('%Y%m%d') if valid is not None else '*'}
        # Keep template expansion compatible with WCOSS2 Python 3.8.
        key = re.sub(r'_(?:upper|lower)$', '', name.lower())
        if key not in values:
            raise ValueError(f'Unsupported file template token: {name}')
        value = values[key]
        return value.upper() if name.lower().endswith('_upper') else value.lower() if name.lower().endswith('_lower') else value
    return re.sub(r'\{([^{}]+)\}', replace, template)


def discover(cfg, dataset_id, family):
    d = cfg['datasets'][dataset_id]
    root = Path(d.get('root') or '.')
    if d.get('files'):
        files = [Path(p) for pattern in d['files'] for p in glob.glob(pattern, recursive=True)]
    elif d['source'] == 'verif_regional':
        # Published manifests are the commit records. Never search attempt
        # workspaces, failed attempts or abandoned publication generations.
        files = []
        requests = set()
        current = sorted({p for pattern in ('jobs/*/*/manifest.json','*/jobs/*/*/manifest.json')
                          for p in root.glob(pattern)})
        for manifest in current:
            m = json.loads(manifest.read_text())
            if 'published_stats' not in m:
                continue
            if m.get('verification_case','grid2obs') != family:
                continue
            if d.get('experiment') and m.get('experiment') != d['experiment']:
                continue
            if str(m.get('forecast_id',m.get('model',''))).lower() != d['model'].lower():
                continue
            experiment = manifest.parents[3]
            stat_files = []
            for relative in m['published_stats']:
                candidate = (experiment/relative).resolve()
                if experiment.resolve() not in candidate.parents:
                    raise ValueError(f'Invalid published STAT path: {relative}')
                if not candidate.is_file() or not candidate.stat().st_size:
                    raise ValueError(f'Published STAT file is missing or empty: {candidate}')
                stat_files.append(candidate)
            if stat_files:
                requests.add(m.get('experiment'))
                files.extend(stat_files)
        # Compatibility for old layouts that predate completion tracking.
        # Such legacy output cannot be proven complete; report this explicitly.
        legacy = sorted({p for pattern in ('manifest.json','*/manifest.json','*/*/manifest.json','*/*/*/manifest.json')
                         for p in root.glob(pattern) if (p.parent/'work').is_dir()})
        warned = False
        managed_names=set(requests)
        for manifest in legacy:
            m = json.loads(manifest.read_text())
            if m.get('job_dir') or m.get('verification_case','grid2obs') != family:
                continue
            if d.get('experiment') and m.get('experiment') != d['experiment']:
                continue
            if str(m.get('forecast_id',m.get('model',''))).lower()!=d['model'].lower():
                continue
            stat_files = [p for p in (manifest.parent/'work').rglob('*.stat') if p.is_file() and p.stat().st_size]
            if stat_files:
                if m.get('experiment') in managed_names:
                    raise ValueError(f'{dataset_id}: both legacy and managed files for {m.get("experiment")}; select a request-specific root or migrate legacy data separately')
                if not warned:
                    print(f'WARNING: {dataset_id}: legacy verification output has no completion marker; verify those jobs completed before plotting.')
                    warned = True
                requests.add(m.get('experiment'))
                files.extend(stat_files)
        if len(requests)>1:
            raise ValueError(f'{dataset_id}: multiple verification requests under {root}: {sorted(requests)}. Select a request-specific root or verification_request.')
    else:
        # Archive filenames are valid-date keyed, but a request may select
        # initialization dates. Derive the file window from each plot's
        # effective selections (including plot-level overrides).
        files = []
        windows = set()
        from .configuration import plot_models
        from ush.configuration import forecast_leads, time_pairs
        plots = [item for item in cfg['plots'] if item['family'] == family and dataset_id in plot_models(cfg,item)]
        for item in plots or [{}]:
            selection = merge(cfg.get('selection', {}), item)
            dates = selection.get('dates', cfg['dates'])
            start = datetime.strptime(str(dates['start']).replace('-', ''), '%Y%m%d')
            end = datetime.strptime(str(dates['end']).replace('-', ''), '%Y%m%d')
            if dates['by'] == 'init':
                leads = forecast_leads(selection.get('forecast_hours'))
                pairs = time_pairs(selection)
                hours = integer_choices(selection.get('init_hours')) or list(range(24))
                override = d.get('valid_search_days')
                if override is not None and int(override) < 0:
                    raise ValueError(f'{dataset_id}: valid_search_days must be nonnegative')
                if not leads and override is None:
                    # No forecast limit was requested. Search the available
                    # archive rather than imposing a hidden model horizon.
                    windows.add((None, None))
                    continue
                if any(x < 0 for x in leads) or any(not 0 <= x <= 23 for x in hours):
                    raise ValueError('Forecast hours must be nonnegative and initialization hours must be 0–23')
                days = max((i+l)//24 for i,v,l in pairs) if pairs else 0
                end += timedelta(days=max(days, int(override or 0)))
            windows.add((start, end))
        if (None, None) in windows:
            pattern = _template(d['template'], d['file_model'], family, None)
            print(f'  {dataset_id}/{family}: no forecast-hour limit; searching available archive files')
            files.extend(Path(p) for p in glob.glob(str(root / pattern), recursive=True))
        else:
            valid_dates = {start + timedelta(days=i) for start, end in windows
                           for i in range((end-start).days+1)}
            for day in sorted(valid_dates):
                pattern = _template(d['template'], d['file_model'], family, day)
                files.extend(Path(p) for p in glob.glob(str(root / pattern), recursive=True))
    files = sorted({p.resolve() for p in files if p.is_file() and p.stat().st_size})
    if not files:
        raise ValueError(f'{dataset_id}/{family}: no nonempty STAT files discovered under {root}')
    return files


def read_stat(files, dataset_id, model, directory, line_types=SUPPORTED, desc=None,
              predicate=None, shift=0, progress=False, inventory=None):
    """Stream only requested records; decode payloads after header pruning.

    Inventory mode collects distinct headers and counts without decoding payloads.
    """
    chunks = []
    scanned = kept = 0
    kinds = frozenset(predicate.rules) if predicate is not None and hasattr(predicate,'rules') else frozenset(line_types)
    wanted_vars = getattr(predicate, 'forecast_vars', None)
    directory = str(directory)
    model_lower = model.lower()
    # Bind once per MET version, including mixed-version archives. Positions
    # come from the installed MET table, not a hard-coded header layout.
    layouts_by_version = {}
    share_string = lru_cache(maxsize=16384)(lambda value: value)
    inventory_fields = ('LINE_TYPE','FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','FCST_UNITS','OBS_UNITS',
                        'OBTYPE','VX_MASK','INTERP_MTHD','INTERP_PNTS','FCST_THRESH','OBS_THRESH','COV_THRESH')
    version = None
    limit = 0
    for number,file in enumerate(files,1):
        rows = defaultdict(list)
        source = str(file)
        with Path(file).open() as stream:
            for lineno, line in enumerate(stream, 1):
                scanned += 1
                try:
                    # For a known schema, split only through FCST_VAR first.
                    # Almost all operational rows can be rejected there. An
                    # unknown version, comments and headings take the slow path.
                    head = line.split(None, limit + 1) if version is not None else []
                    if not head or head[0] != version or len(head) <= limit + 1:
                        if not any(k in line for k in kinds):
                            continue
                        first = line.split(None, 1)
                        if not first or first[0] == 'VERSION' or first[0].startswith('#'):
                            continue
                        version = first[0]
                        if version not in layouts_by_version:
                            prefix, layouts = schemas(directory, version)
                            layouts_by_version[version] = (prefix, layouts, prefix.index('MODEL'),
                                prefix.index('DESC'), prefix.index('FCST_VAR'),
                                tuple(prefix.index(c) if c in prefix else None for c in inventory_fields))
                        prefix, layouts, model_pos, desc_pos, var_pos, inv_pos = layouts_by_version[version]
                        limit = max(model_pos, desc_pos if desc is not None else 0,
                                    var_pos if wanted_vars is not None else 0)
                        head = line.split(None, limit + 1)
                        if len(head) <= limit:
                            raise ValueError('Incomplete STAT header')
                    if head[model_pos].lower() != model_lower:
                        continue
                    if desc is not None and head[desc_pos] != desc:
                        continue
                    if wanted_vars is not None and head[var_pos].upper() not in wanted_vars:
                        continue
                    # Reuse the first split. Only split the remaining header,
                    # leaving a potentially large MCTC/PCT payload untouched.
                    header = head[:limit+1] + (head[limit+1].split(None,len(prefix)-limit-1)
                                               if len(head)>limit+1 else [])
                    if len(header) < len(prefix) and not any(k in line for k in kinds):
                        continue
                    kind = header[len(prefix)-1]
                    if kind not in kinds or kind not in line_types:
                        continue
                    if predicate is not None and not predicate(prefix,header,kind):
                        continue
                    kept += 1
                    if inventory is not None:
                        key=tuple(header[i] if i is not None else 'NA' for i in inv_pos)
                        inventory[key] += 1
                        continue
                    tokens = header[:len(prefix)] + (header[-1].split() if len(header)>len(prefix) else [])
                    cols = columns_for(layouts[kind], tokens, kind)
                    if len(cols) != len(tokens):
                        raise ValueError(f'{kind}: expected {len(cols)} columns, got {len(tokens)}')
                    row = dict(zip(cols, tokens))
                    for name in prefix:
                        row[name] = share_string(row[name])
                    for name in cols[len(prefix):]:
                        row[name] = float(row[name]) if row[name] != 'NA' else float('nan')
                    row.setdefault('FCST_UNITS','NA')
                    row.setdefault('OBS_UNITS','NA')
                    row.update(DATASET_ID=dataset_id, SOURCE_FILE=source, INIT_SHIFT_HOURS=shift)
                    rows[kind].append(row)
                except (ValueError, IndexError, KeyError) as exc:
                    raise ValueError(f'{file}:{lineno}: {exc}') from exc
        if rows:
            chunks.extend(pd.DataFrame(part) for part in rows.values())
        if progress and (number==1 or number%10==0 or number==len(files)):
            print(f'  {dataset_id}: {number}/{len(files)} files; {scanned:,} lines scanned, {kept:,} records retained',flush=True)
    if inventory is not None:
        return None
    if not chunks:
        raise ValueError(f'{dataset_id}: no requested records with MODEL={model}; use plot inspect to check available metadata and thresholds')
    return pd.concat(chunks, ignore_index=True)


def load_family(cfg, family, directory, specs=None):
    from .plot_specs import requests
    from .pruning import HeaderFilter
    specs=[s for s in (requests(cfg) if specs is None else specs) if s['family']==family]
    data, provenance = [], {}
    from .configuration import plot_models
    for ident, d in cfg['datasets'].items():
        own = [s for s in specs if ident in plot_models(cfg,s)]
        if not own: continue
        files = discover(cfg, ident, family)
        print(f'Loading {ident}/{family}: {len(files)} files (pruning to requested fields)',flush=True)
        def file_inventory():
            result=[]
            for path in files:
                st=path.stat()
                result.append({'path':str(path),'size':st.st_size,'mtime_ns':st.st_mtime_ns})
            return result
        before=file_inventory()
        predicate=HeaderFilter(cfg,own,d)
        frame=read_stat(files, ident, d['model'], directory, desc=d.get('desc'),
                        predicate=predicate, shift=d.get('init_shift_hours',0), progress=True)
        # Explicit dataset aliases can reconcile equivalent metadata from external
        # archives; never infer scientific equivalence from similar names.
        for column, aliases in d.get('record_aliases',{}).items():
            if column not in ('FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','VX_MASK','OBTYPE') or not isinstance(aliases,dict):
                raise ValueError(f'{ident}: unsupported record_aliases field {column}')
            frame['ORIGINAL_'+column]=frame[column]
            frame[column]=frame[column].replace(aliases)
        data.append(frame)
        if file_inventory()!=before:
            raise ValueError(f'{ident}/{family}: STAT input changed while reading; retry with stable files')
        provenance[ident]=before
    return pd.concat(data, ignore_index=True), provenance


def inspect_family(cfg, family, directory, all_files=False, available=False):
    from .plot_specs import requests
    from .pruning import HeaderFilter
    from .formatting.labels import conversion, threshold_labels
    from .selection import parse_threshold
    specs=[s for s in requests(cfg) if s['family']==family]
    fields=('LINE_TYPE','FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','FCST_UNITS','OBS_UNITS',
            'OBTYPE','VX_MASK','INTERP_MTHD','INTERP_PNTS','FCST_THRESH','OBS_THRESH','COV_THRESH')
    from .configuration import plot_models
    for ident,d in cfg['datasets'].items():
        own=[s for s in specs if ident in plot_models(cfg,s)]
        if not own: continue
        files=discover(cfg,ident,family)
        inventory=defaultdict(int)
        total=len(files)
        if not all_files and total>3:
            files=[files[i] for i in (0,total//2,total-1)]
        print(f'Inspecting {ident}/{family}: {len(files)}/{total} files; '+('all record filters ignored for inventory' if available else 'threshold filters ignored'),flush=True)
        if len(files)<total:
            print('  Sampled first, middle and last archive files. Use --all-files for exhaustive coverage.',flush=True)

        read_stat(files,ident,d['model'],directory,desc=d.get('desc'),
                  predicate=None if available else HeaderFilter(cfg,own,d,inspect=True),inventory=inventory,progress=True)
        if not inventory: print('  No matching headers in sampled files. Try plot inspect REQUEST.yaml --available to list fields and interpolation without record filters, or --all-files for full coverage.'); continue
        if available:
            # Collapse thresholds and masks into metadata combinations; the normal
            # inspect command reports individual threshold values for a request.
            groups=defaultdict(lambda: {'regions':set(),'thresholds':set(),'count':0})
            for key,count in inventory.items():
                m=dict(zip(fields,key))
                grouping=tuple(m[k] for k in ('LINE_TYPE','FCST_VAR','OBS_VAR','FCST_LEV','OBS_LEV','FCST_UNITS','OBS_UNITS','OBTYPE','INTERP_MTHD','INTERP_PNTS','COV_THRESH'))
                item=groups[grouping]; item['regions'].add(m['VX_MASK']); item['thresholds'].add(m['FCST_THRESH']); item['count']+=count
            for key,item in sorted(groups.items()):
                kind,fvar,ovar,flev,olev,fu,ou,ob,method,points,cov=key
                print(f'  {kind} {fvar}/{ovar} {flev}/{olev} ({fu}/{ou}) {ob} {method} points={points} cov={cov}: {len(item["regions"])} regions, {len(item["thresholds"])} forecast threshold(s), {item["count"]:,} records')
            continue
        for key,count in sorted(inventory.items()):
            m=dict(zip(fields,key)); a,b,unit=conversion(m,cfg['appearance'])
            sym,n=parse_threshold(m['FCST_THRESH'])
            display=f' (display: {threshold_labels([n],dict(m,THRESHOLD_OP=sym),cfg["appearance"])[0]} {unit})' if sym is not None and (a!=1 or b!=0) else ''
            print(f'  {m["LINE_TYPE"]} {m["FCST_VAR"]}/{m["OBS_VAR"]} {m["FCST_LEV"]}/{m["OBS_LEV"]} '
                  f'{m["VX_MASK"]} {m["OBTYPE"]} {m["INTERP_MTHD"]} points={m["INTERP_PNTS"]} cov={m["COV_THRESH"]}: '
                  f'forecast threshold {m["FCST_THRESH"]} {m["FCST_UNITS"]}{display}; '
                  f'obs threshold {m["OBS_THRESH"]} {m["OBS_UNITS"]}; {count:,} records')
        if any(key[0]=='MCTC' for key in inventory):
            print('  PTYPE category selections: 1 rain, 2 snow, 3 freezing rain, 4 ice pellets')
