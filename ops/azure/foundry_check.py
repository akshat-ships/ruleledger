"""Confirm, from Azure itself, that every Foundry deployment the workers may call keeps processing in the US (ADR-127).

    PYTHONPATH=backend/src python ops/azure/foundry_check.py --policy ~/private/foundry-policy.json --resource-group <rg>

Run with your own Azure CLI sign-in (`az login`); it reads the resource and its deployments and changes nothing.
`ops/aws/staging_secrets.py` runs the same check and writes no secret unless it passes. The Foundry data plane cannot
report a deployment's type, so this is where "US Data Zone only" is verified rather than only declared.
"""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

DATA_ZONE = 'DataZoneStandard'


class CheckFailed(ValueError):
    pass


def _region(value):
    return value.replace(' ', '').lower() if isinstance(value, str) else ''


def check(policy, account, deployments):
    """Every approved model is a succeeded Data Zone Standard deployment named after its model, on a resource in the
    policy's US region. Returns one line per deployment for the operator's record."""
    from ruleledger.ai.foundry_runtime import US_REGIONS
    if not isinstance(account, dict) or _region(account.get('location')) != policy.location or policy.location not in US_REGIONS:
        raise CheckFailed(f'The Foundry resource is not in {policy.location}')
    found = {d.get('name'): d for d in deployments if isinstance(d, dict)} if isinstance(deployments, list) else {}
    lines = []
    for name in sorted(policy.approved_models):
        deployment = found.get(name)
        if deployment is None:
            raise CheckFailed(f'No deployment named {name}')
        sku = (deployment.get('sku') or {}).get('name')
        properties = deployment.get('properties') or {}
        model = properties.get('model') or {}
        if sku != DATA_ZONE:
            raise CheckFailed(f'{name} is a {sku} deployment; only {DATA_ZONE} keeps processing in the US')
        if model.get('name') != name:
            raise CheckFailed(f'{name} runs {model.get("name")}; the deployment must be named after its model')
        if properties.get('provisioningState') != 'Succeeded':
            raise CheckFailed(f'{name} is not ready ({properties.get("provisioningState")})')
        lines.append(f'{name}: {model.get("format", "?")} {model.get("name")} version {model.get("version", "?")}, {sku}')
    return lines


def _az(*args):
    az = shutil.which('az')
    if az is None:
        raise CheckFailed('The Azure CLI (az) is not installed; see https://learn.microsoft.com/cli/azure/install-azure-cli')
    result = subprocess.run([az, *args, '-o', 'json'], capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0:
        raise CheckFailed(f'az {" ".join(args[:3])} failed; run `az login` and check the resource group')
    return json.loads(result.stdout)


def fetch(resource, resource_group):
    account = _az('cognitiveservices', 'account', 'show', '--name', resource, '--resource-group', resource_group)
    deployments = _az('cognitiveservices', 'account', 'deployment', 'list', '--name', resource, '--resource-group', resource_group)
    return account, deployments


def verify(policy, resource_group):
    account, deployments = fetch(policy.resource, resource_group)
    return check(policy, account, deployments)


def load(path, organization_id='check'):
    from ruleledger.ai.foundry_runtime import FoundryPolicy
    config = json.loads(Path(path).expanduser().read_text())
    config['organization_id'] = organization_id
    return FoundryPolicy(config)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--policy', required=True, type=Path)
    parser.add_argument('--resource-group', required=True)
    args = parser.parse_args(argv)
    try:
        policy = load(args.policy)
        for line in verify(policy, args.resource_group):
            print(line)
    except (CheckFailed, ValueError, RuntimeError) as exc:
        print(f'Not ready: {exc}', file=sys.stderr)
        return 1
    print(f'OK: {policy.processing}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
