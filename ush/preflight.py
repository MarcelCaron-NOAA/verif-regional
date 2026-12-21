"""Presentation shared by verification and plotting preflight commands."""


def section(title):
    print('\n' + '-' * 72 + '\n' + title + '\n' + '-' * 72)


def summary(errors, warnings, blockers):
    section('Preflight summary')
    print(f'Errors: {len(errors)}   Warnings: {len(warnings)}   Blockers: {len(blockers)}')
    for label, messages in [('ERROR', errors), ('WARNING', warnings), ('BLOCKED', blockers)]:
        for message in messages:
            print(f'  {label}: {message}')
