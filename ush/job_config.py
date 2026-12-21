"""Shared machine/request resource and scratch configuration."""
from pathlib import Path
import re

from ush.configuration import keys, integer, path, merge

RESOURCE_KEYS = {'account', 'queue', 'memory', 'walltime', 'cpus', 'threads'}
DEFAULTS = dict(queue='dev', memory='100gb', walltime='02:00:00', cpus=1, threads=1)


def resource_settings(machine, request=None, transfer=False):
    legacy = {k: machine[k] for k in RESOURCE_KEYS if k in machine}
    site = machine.get('resources', {})
    keys(site, RESOURCE_KEYS, 'machine.resources')
    overrides = request or {}
    keys(overrides, RESOURCE_KEYS, 'resources')
    values = merge(merge(DEFAULTS, legacy), site)
    if transfer:
        # HPSS transfer jobs have their own queue, time and CPU defaults.
        profile = machine.get('transfer', {})
        keys(profile, RESOURCE_KEYS | {'logs'}, 'machine.transfer')
        values = dict(account=values.get('account'), queue='dev_transfer',
                      walltime='01:00:00', cpus=1, threads=1)
        values.update({k:v for k,v in profile.items() if k in RESOURCE_KEYS})
    else:
        values.update(overrides)
    if machine.get('scheduler', 'pbs') != 'pbs':
        raise ValueError('Only PBS job submission is currently supported')
    for name in ('account', 'queue'):
        if not isinstance(values.get(name), str) or not re.fullmatch(r'[A-Za-z0-9_-]+', values[name]) or values[name].startswith('YOUR'):
            raise ValueError(f'Set a valid PBS resources.{name}')
    if 'memory' in values:
        match = re.fullmatch(r'([1-9][0-9]*)(kb|mb|gb|tb)', str(values['memory']), re.I)
        if not match:
            raise ValueError('resources.memory must be a positive size, e.g. 8gb')
        values['memory'] = values['memory'].lower()
    time = re.fullmatch(r'(\d+):([0-5]\d):([0-5]\d)', str(values['walltime']))
    if not time or not any(int(x) for x in time.groups()):
        raise ValueError('resources.walltime must be positive HH:MM:SS')
    values['walltime'] = f'{int(time[1]):02d}:{time[2]}:{time[3]}'
    for k in ('cpus', 'threads'):
        values[k] = integer(values[k])
    if not 1 <= values['threads'] <= values['cpus']:
        raise ValueError('resources must satisfy 1 <= threads <= cpus')
    return values


def select_resource(r):
    return f"select=1:ncpus={r['cpus']}:ompthreads={r['threads']}" + (
        f":mem={r['memory']}" if 'memory' in r else '')


def pbs_directives(r, name, log):
    if any(c.isspace() for c in str(log)):
        raise ValueError('PBS log path must not contain whitespace')
    return ['#!/usr/bin/env bash', f'#PBS -N {name}', f'#PBS -A {r["account"]}',
            f'#PBS -q {r["queue"]}', f'#PBS -l {select_resource(r)}',
            f'#PBS -l walltime={r["walltime"]}', '#PBS -j oe', f'#PBS -o {log}']


def scratch_settings(machine, request, machine_path, output_root):
    site = machine.get('scratch', {})
    override = request or {}
    for label, obj in [('machine.scratch', site), ('scratch', override)]:
        keys(obj, {'root', 'keep_on_success'}, label)
    values = merge(dict(root=str(Path(output_root) / '.scratch'), keep_on_success=False), site)
    if site.get('root'):
        values['root'] = path(site['root'], Path(machine_path).parent)
    values.update(override)
    values['root'] = path(values['root'], Path.cwd())
    if type(values['keep_on_success']) is not bool:
        raise ValueError('scratch.keep_on_success must be true or false')
    return values


def normalize_request(cfg, parent):
    if 'resources' in cfg:
        keys(cfg['resources'], RESOURCE_KEYS, 'resources')
    if 'scratch' in cfg:
        keys(cfg['scratch'], {'root','keep_on_success'}, 'scratch')
        if 'root' in cfg['scratch']:
            cfg['scratch']['root'] = path(cfg['scratch']['root'], parent)
        if 'keep_on_success' in cfg['scratch'] and type(cfg['scratch']['keep_on_success']) is not bool:
            raise ValueError('scratch.keep_on_success must be true or false')


def describe_resources(r):
    return ', '.join(f'{key}={r[key]}' for key in ('account','queue','memory','walltime','cpus','threads') if key in r)
