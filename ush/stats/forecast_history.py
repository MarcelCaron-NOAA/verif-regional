"""Explicit operational forecast retrieval; never substitute for an experiment."""
import os
from pathlib import Path
import re

from ush.model_profiles import regional_template, validate_member
from ush.stats.history import cache_root
from ush.stats.precip_tasks import nonempty_file
from ush.task_planner import requested_cases


def enabled(cfg):
    opts = cfg.get('archive', {})
    if not isinstance(opts, dict):
        raise ValueError('archive must be a mapping')
    value = opts.get('forecasts', False)
    if type(value) is not bool:
        raise ValueError('archive.forecasts must be true or false')
    return value


def forecast_defaults(cfg, machine):
    """Only opt-in requests with an operational identity and root can fall back."""
    if not enabled(cfg):
        return
    cache = cache_root(cfg)
    model = cfg.get('model', cfg.get('forecast', {}))
    profile = model.get('verification_profile', cfg['experiment'].get('model'))
    if profile not in ('rrfs', 'rrfsmem', 'hrrr', 'rap'):
        raise ValueError('Historical forecast retrieval supports RRFS, REFS members, HRRR and RAP')
    member = validate_member(profile, model.get('member'))
    allowed = {profile}
    if profile == 'rrfsmem':
        allowed.add(f'rrfsmem{member}')
    if model.get('id', profile) not in allowed:
        raise ValueError('archive.forecasts is for operational model IDs, not custom experiments')
    inp = cfg.setdefault('input', {})
    if 'template' in inp or 'templates' in inp or inp.get('severe_source') == 'prepared':
        raise ValueError('archive.forecasts requires canonical raw operational files, not custom templates or prepared forecasts')
    root = machine.get('paths', {}).get('forecast_roots', {}).get(profile)
    root = Path(os.path.expandvars(root)).expanduser().resolve() if root else None
    value = inp.get('root', 'auto')
    if value == 'archive':
        inp['root'] = str(cache / 'forecasts')
    elif value == 'auto':
        inp['root'] = str(root or cache / 'forecasts')
    else:
        supplied = Path(os.path.expandvars(value)).expanduser().resolve()
        if supplied not in (root, cache / 'forecasts'):
            raise ValueError('archive.forecasts cannot replace experimental inputs. Use input.root: auto or archive, or the configured operational forecast root.')
        inp['root'] = str(supplied)


def forecast_location(relative):
    """Exact archive tier, storage date, tar name and member for canonical inputs."""
    rel = relative[len('forecasts/'):] if relative.startswith('forecasts/') else relative
    # HRRR and RAP store members flat; RRFS and REFS archive their COM tree.
    hrrr = re.fullmatch(r'hrrr\.(\d{8})/(conus|alaska)/(hrrr\.t(\d{2})z\.wrf(?:prs|sfc)f\d{2}(\.ak)?\.grib2)', rel)
    if hrrr:
        day, domain, member, hour, ak = hrrr.groups()
        if bool(ak) != (domain == 'alaska'):
            raise ValueError(f'HRRR forecast domain mismatch: {rel}')
        start = int(hour) // 6 * 6
        return 'standard', day, f'com_hrrr_VERSION_hrrr.{day}_{domain}{start:02d}-{start+5:02d}.wrf.tar', './' + member
    rap = re.fullmatch(r'rap\.(\d{8})/(rap\.t(\d{2})z\.(awip32|awp130)f\d{2}\.grib2)', rel)
    if rap:
        day, member, hour, product = rap.groups()
        start = int(hour) // 6 * 6
        return '2year', day, f'com_rap_VERSION_rap.{day}{start:02d}-{start+5:02d}.{product}.tar', './' + member
    rrfs = re.fullmatch(
        r'(rrfs|rrfsens)\.(\d{8})/(\d{2})/(?:(m\d{3})/)?rrfs\.t(\d{2})z\.(?:(m\d{3})\.)?(2dfld|prslev)\.(3km|2p5km)\.f\d{3}\.(conus|ak|hi|pr|na)\.grib2', rel)
    if rrfs:
        family, day, cycle, member, hour, filename_member, product, resolution, domain = rrfs.groups()
        if (cycle != hour or member != filename_member or
                bool(member) != (family == 'rrfsens') or
                resolution != ('2p5km' if domain in ('hi', 'pr') else '3km')):
            raise ValueError(f'RRFS forecast cycle, member or resolution mismatch: {rel}')
        if day < '20261103':
            raise ValueError(f'{day}: no supported operational RRFS/REFS forecast archive before 2026-11-03; use the experimental forecast path')
        h = int(cycle)
        if member and h % 6:
            raise ValueError('REFS archive rules currently support the synoptic cycles only')
        if member or not h % 6:
            group = cycle
        else:
            start = h // 6 * 6
            group = f'{start+1:02d}-{start+5:02d}'
        suffix = f'.{member}' if member else ''
        return '5year', day, f'com_rrfs_VERSION_rrfs.{day}{group}{suffix}.{product}.{domain}.tar', './' + rel
    raise ValueError(f'Unsupported archived forecast layout: {rel}')


def forecast_requirement(item, cfg):
    root = cache_root(cfg)
    if nonempty_file(Path(item['source'])):
        return []
    relative = 'forecasts/' + item.get('evs_relative', item.get('relative', ''))
    # Check the canonical layout before any HPSS calls, unless using a local file.
    forecast_location(relative)
    candidate = root / relative
    item['source'] = str(candidate)
    if nonempty_file(candidate):
        return []
    return [dict(product='forecast', relative=relative)]


def forecast_requirements(task, cfg):
    if not enabled(cfg):
        return []
    requests = []
    items = task['forecast_inputs']
    for item in items.values() if isinstance(items, dict) else items:
        requests.extend(forecast_requirement(item, cfg))
    if isinstance(items, dict):
        task['source'] = items[str(task['var_set_num'])]['source']
    return requests


def native_requirements(cfg, machine):
    """Fetch explicitly identified native forecast products without a stats request."""
    if not enabled(cfg):
        raise ValueError('Forecast-only fetch requires archive.forecasts: true')
    forecast_defaults(cfg, machine)
    model = cfg.get('model', cfg.get('forecast', {}))
    profile = model.get('verification_profile', cfg['experiment'].get('model'))
    member = validate_member(profile, model.get('member'))
    domain = cfg['experiment']['domain']
    products = cfg['input'].get('products')
    supported = {'awip32', 'awp130'} if profile == 'rap' else {'surface', 'pressure'}
    if (not isinstance(products, list) or not products or
            any(not isinstance(p, str) or p not in supported for p in products) or
            len(products) != len(set(products))):
        raise ValueError(f'Forecast-only fetch requires input.products chosen from {sorted(supported)}')
    if profile == 'rap' and domain != 'conus':
        raise ValueError('RAP native awip32/awp130 archive requests use domain: conus (native grids unchanged)')
    reqs = []
    for day, cycle, lead in requested_cases(cfg):
        for product in products:
            if profile == 'rap':
                rel = f'rap.{day}/rap.t{cycle:02d}z.{product}f{lead:02d}.grib2'
            else:
                # North America is allowed here only; never relabel it as a regional grid.
                template = regional_template(profile, 'conus' if domain == 'na' and profile == 'rrfs' else domain,
                                             pressure=product == 'pressure')
                if domain == 'na':
                    if profile != 'rrfs':
                        raise ValueError('Native NA retrieval is supported for RRFS control only')
                    template = template.replace('.conus.grib2', '.na.grib2')
                rel = template.format(init_date=day, cycle=f'{cycle:02d}', fhr=lead, member=member)
            item = dict(source=str(Path(cfg['input']['root']) / rel), relative=rel)
            reqs.extend(forecast_requirement(item, cfg))
    return reqs
