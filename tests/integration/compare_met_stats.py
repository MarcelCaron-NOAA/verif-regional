#!/usr/bin/env python3
"""Compare aggregate MET STAT cases, ignoring record order and file grouping."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import os


# Aggregate rows have one value vector per complete STAT header. Individual
# matched-pair records (MPR), for example, require an extra station/pair key.
AGGREGATE = {'SL1L2', 'SAL1L2', 'VL1L2', 'VAL1L2', 'VCNT', 'CNT', 'CTC',
             'CTS', 'NBRCTC', 'NBRCTS', 'NBRCNT', 'MCTC', 'MCTS', 'PCT',
             'PSTD', 'PJC', 'PRC', 'ECNT', 'RPS', 'ISC', 'GRAD'}


def files(paths):
    """Resolve current published STAT links, not every historical attempt."""
    found, seen = set(), set()
    for source in paths:
        path = Path(source)
        if path.is_file() and path.suffix == '.stat':
            found.add(path.resolve())
        elif path.is_dir():
            if (path / 'jobs/request.json').is_file():
                path = path / 'stats'
                if not path.is_dir():
                    raise ValueError(f'No published stats directory: {path}')
            for folder, dirs, names in os.walk(path, followlinks=True):
                folder = Path(folder)
                resolved = folder.resolve()
                if resolved in seen:
                    dirs[:] = []
                    continue
                seen.add(resolved)
                dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d != 'jobs')
                found.update((folder / n).resolve() for n in names
                             if n.endswith('.stat') and (folder / n).is_file())
        else:
            raise ValueError(f'Not a STAT file or directory: {path}')
    if not found:
        raise ValueError('No STAT files found')
    return sorted(found)


def records(paths, ignore=(), selected=None):
    """Read the actual common header, leaving thresholds and counts exact.

    STAT data columns can vary by line type and MET version; the entire
    payload is compared as tokens without guessing the numeric positions.
    """
    rows = defaultdict(Counter)
    for path in paths:
        prefix = None
        with path.open() as stream:
            for number, line in enumerate(stream, 1):
                tokens = line.split()
                if not tokens or tokens[0].startswith('#'):
                    continue
                if tokens[0] == 'VERSION':
                    if 'LINE_TYPE' not in tokens:
                        raise ValueError(f'{path}:{number}: STAT header missing LINE_TYPE')
                    prefix = tokens[:tokens.index('LINE_TYPE') + 1]
                    if len(set(prefix)) != len(prefix) or not {'MODEL', 'FCST_VALID_END', 'FCST_LEAD'} <= set(prefix):
                        raise ValueError(f'{path}:{number}: invalid STAT header')
                    continue
                if prefix is None or len(tokens) <= len(prefix):
                    raise ValueError(f'{path}:{number}: missing STAT header or incomplete record')
                kind = tokens[len(prefix) - 1]
                if kind not in AGGREGATE:
                    # EVS reference files can include unsupported line types
                    # alongside the generated aggregate rows.
                    if selected is not None:
                        continue
                    raise ValueError(f'{path}:{number}: unsupported line type {kind}; compare aggregate STAT records')
                key = tuple((name, value) for name, value in zip(prefix, tokens)
                            if name not in ignore)
                if selected is None or key in selected:
                    rows[key][tuple(tokens[len(prefix):])] += 1
    return rows


def compare(reference, generated, subset=False):
    ref, gen = set(reference), set(generated)
    missing = sorted(ref - gen) if not subset else []
    extra = sorted(gen - ref)
    changed = sorted(key for key in ref & gen
                     if set(reference[key]) != set(generated[key]))
    duplicate_ref = sorted(key for key, values in reference.items()
                           if sum(values.values()) > 1 and (not subset or key in gen))
    duplicate_gen = sorted(key for key, values in generated.items()
                           if sum(values.values()) > 1)
    return dict(missing=missing, extra=extra, changed=changed,
                duplicate_reference=duplicate_ref, duplicate_generated=duplicate_gen)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path)
    parser.add_argument('generated', nargs='+', type=Path)
    parser.add_argument('--subset', action='store_true',
                        help='Require every generated case to match a reference; allow unrequested reference cases')
    parser.add_argument('--ignore-model', action='store_true', help='Compare the same forecasts under distinct MODEL labels')
    parser.add_argument('--ignore-desc', action='store_true', help='Ignore DESC only when known to be a naming difference')
    args = parser.parse_args(argv)
    ignore = tuple(name for name, flag in [('MODEL', args.ignore_model), ('DESC', args.ignore_desc)] if flag)
    try:
        generated_files = files(args.generated)
        reference_files = files([args.reference])
        generated = records(generated_files, ignore)
        if not generated:
            raise ValueError('Generated STAT files contained no records')
        reference = records(reference_files, ignore, set(generated) if args.subset else None)
        result = compare(reference, generated, args.subset)
    except (OSError, ValueError) as exc:
        parser.exit(2, f'ERROR: {exc}\n')
    print('Mode: ' + ('generated subset of reference' if args.subset else 'strict case equality'))
    if ignore:
        print('Ignored header fields: ' + ', '.join(ignore))
    print(f'Reference: {len(reference_files)} files, {len(reference)} case keys, {sum(sum(v.values()) for v in reference.values())} records (considered)')
    print(f'Generated: {len(generated_files)} files, {len(generated)} case keys, {sum(sum(v.values()) for v in generated.values())} records')
    for name, keys in result.items():
        print(f'{name.replace("_", " ").capitalize()}: {len(keys)}')
        for key in keys[:3]:
            print('  ' + ' '.join(f'{k}={v}' for k, v in key))
            if name == 'changed':
                print('    reference:', ' | '.join(' '.join(v) for v in reference[key]))
                print('    generated:', ' | '.join(' '.join(v) for v in generated[key]))
    if any(result.values()):
        print('FAIL: STAT records differ')
        return 1
    print('PASS: STAT records match exactly')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
