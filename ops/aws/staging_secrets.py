"""Create or update the staging lanes' runtime secrets, from your own machine (ADR-111).

    PYTHONPATH=backend/src python ops/aws/staging_secrets.py --config ~/private/staging-config.json \
        --out ~/private/staging.tfvars.json

Run with your own AWS credentials (never GitHub's). It generates every database password and the web session
secret, asks for the web app's Entra client secret without echoing it, fetches the region's RDS certificate bundle,
and, when people are read from Microsoft (features.directory), the directory app's client secret the same way; with
the Teams bot on (features.teams), the bot app's client secret too. It
looks up the database host, validates the tenant and worker policies with the application's own rules, and writes
one Secrets Manager secret per lane (`ruleledger-staging/<lane>`). It prints and writes no secret value: the output
file holds secret ARNs, model IDs and settings, which go into the GitHub variable STAGING_TFVARS_JSON.

The workers use one model provider: Bedrock (`bedrock_policies`, one policy file per lane) or Microsoft Foundry
(`foundry`: one policy file for both lanes and the resource group, ADR-127). For Foundry it first confirms with the
Azure CLI that every deployment is US Data Zone Standard, then asks for the resource's API key without echoing it.

Re-running replaces every password. That is safe: each window's migration task re-provisions the roles before any
service starts. Signed-in browser sessions end.
"""

import argparse
import getpass
import json
import os
from pathlib import Path
import secrets
import sys
import urllib.request

OPTIONAL_ROLES = {'release': 'rl_release', 'administration': 'rl_administration', 'screening': 'rl_screening'}
CONFIG_KEYS = {'account_id', 'region', 'availability_zones', 'organization_id', 'hostname', 'billing_alert_email',
               'gross_monthly_budget_usd', 'net_monthly_budget_usd', 'certificate_arn', 'dns_zone_id', 'entra', 'tenant',
               'features'}
PROVIDERS = {'bedrock_policies': 'bedrock', 'foundry': 'foundry'}


class ConfigRejected(ValueError):
    pass


def _token():
    return secrets.token_urlsafe(32)


def role_passwords(features):
    """Core roles always; release and administration with uploads/administration; screening with screening; the SCIM role
    (which writes people) when people are read from Microsoft."""
    wanted = {'rl_api_read', 'rl_api_answer', 'rl_governance', 'rl_ingestion', 'rl_answer'}
    wanted |= {OPTIONAL_ROLES[name] for name in ('release', 'administration', 'screening') if features.get(name)}
    if features.get('directory'):
        wanted.add('rl_scim')
    return {role: _token() for role in sorted(wanted)}


def provider(config):
    """Exactly one model provider for both worker lanes; no fallback between them."""
    chosen = [key for key in PROVIDERS if key in config]
    if set(config) - set(PROVIDERS) != CONFIG_KEYS or len(chosen) != 1:
        raise ConfigRejected(f'The config needs exactly: {", ".join(sorted(CONFIG_KEYS))}, and one of bedrock_policies or foundry')
    if chosen == ['foundry'] and (not isinstance(config['foundry'], dict) or set(config['foundry']) != {'policy', 'resource_group'}):
        raise ConfigRejected('foundry needs exactly: policy (the policy file) and resource_group')
    return PROVIDERS[chosen[0]]


def foundry_policy(path, config):
    from ruleledger.ai.foundry_runtime import FoundryPolicy
    policy = json.loads(Path(path).expanduser().read_text())
    policy['organization_id'] = config['organization_id']
    FoundryPolicy(policy)  # US Data Zone only, priced routes, independent verifier, price review date
    return policy


def worker_policy(path, config, lane):
    from ruleledger.ai.bedrock_runtime import BedrockPolicy
    policy = json.loads(Path(path).expanduser().read_text())
    policy.update(organization_id=config['organization_id'], account_id=config['account_id'], region=config['region'],
                  task_role_name=f'ruleledger-staging-{lane}-task')
    BedrockPolicy(policy)  # the worker's own rules, including model geography and price review date
    return policy


TEAMS_SERVICE_HOSTS = ['smba.trafficmanager.net']  # Bot Connector, every region including India (/in/)


def teams_lanes(config, *, origin, workspace_id, bot_secret):
    """The Teams bot's settings for the API (inbound activities) and the answer worker (replies, meeting transcripts),
    ADR-119. The bot is a single-tenant Entra app in the organization's own tenant."""
    from uuid import UUID
    features, entra = config['features'], config['entra']
    try:
        app_id = str(UUID(entra['teams_bot_app_id']))
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ConfigRejected('The Teams bot (features.teams) needs entra.teams_bot_app_id, the bot\'s app registration') from None
    if not isinstance(bot_secret, str) or not bot_secret.strip():
        raise ConfigRejected('The Teams bot needs its app registration\'s client secret')
    detail = features.get('teams_answer_detail', 'link')
    if detail not in ('full', 'link'):
        raise ConfigRejected('features.teams_answer_detail is "full" (answer in Teams) or "link" (a link into Ruleledger)')
    bot = {'bot_app_id': app_id, 'tenant_id': entra['tenant_id'], 'bot_secret': bot_secret, 'service_hosts': TEAMS_SERVICE_HOSTS}
    return ({**bot, 'workspace_id': workspace_id},
            {**bot, 'app_url': origin, 'answer_detail': detail, 'meetings': bool(features.get('teams_meetings'))})


def build(config, *, database_host, rds_ca_pem, web_client_secret, policies, passwords=None, session_secret=None, directory_client_secret=None,
          teams_bot_secret=None, foundry_api_key=None):
    """Every lane's secret payload, and the non-secret Terraform variables that point at them.

    `policies` maps each worker lane to its policy: a Bedrock policy per lane, or the one Foundry policy for both."""
    from ruleledger import role_provisioning, tenant_setup
    from ruleledger.api.entra_auth import entra_issuer
    models = provider(config)
    if models == 'foundry' and (not isinstance(foundry_api_key, str) or not foundry_api_key.strip()):
        raise ConfigRejected("Foundry needs the resource's API key")
    features, entra = config['features'], config['entra']
    if features.get('release') and not features.get('screening'):
        raise ConfigRejected('Uploads (release) need screening: without it no upload leaves quarantine')
    if features.get('directory') and not (features.get('administration') and directory_client_secret):
        raise ConfigRejected('Reading people from Microsoft (directory) needs administration and the directory app\'s client secret')
    passwords = passwords or role_passwords(features)
    role_provisioning.validate(passwords)
    tenant = tenant_setup.validate({**config['tenant'], 'entra_tenant_id': entra['tenant_id'],
                                    'extraction_model_id': policies['ingestion']['routes']['extract']['model_id']})
    base = {'organization_id': config['organization_id'], 'database_host': database_host, 'rds_ca_pem': rds_ca_pem}
    origin = f"https://{config['hostname']}"
    api_passwords = {'read': passwords['rl_api_read'], 'answer': passwords['rl_api_answer'], 'governance': passwords['rl_governance']}
    api_passwords.update({name: passwords[role] for name, role in OPTIONAL_ROLES.items() if name != 'screening' and role in passwords})
    if 'rl_scim' in passwords:
        api_passwords['scim'] = passwords['rl_scim']
    lanes = {
        'api': {**base, 'passwords': api_passwords, 'issuer': entra_issuer(entra['tenant_id']), 'audience': entra['api_client_id'],
                'entra_tenant_id': entra['tenant_id'], 'entra_scope': 'access_as_user', 'public_url': origin,
                **({'directory_client_id': entra.get('directory_client_id', entra['api_client_id']), 'directory_client_secret': directory_client_secret,
                    'directory_sync_minutes': 60} if features.get('directory') else {})},
        'ingestion': {**base, 'passwords': {'ingestion': passwords['rl_ingestion']}, **_models(models, policies['ingestion'], foundry_api_key)},
        'answer': {**base, 'passwords': {'answer': passwords['rl_answer']}, **_models(models, policies['answer'], foundry_api_key)},
        'migration': {**base, 'passwords': {}, 'role_passwords': passwords, 'tenant': tenant},
        'web': {'NEXTAUTH_SECRET': session_secret or _token(), 'NEXTAUTH_URL': origin, 'AZURE_AD_TENANT_ID': entra['tenant_id'],
                'AZURE_AD_CLIENT_ID': entra['web_client_id'], 'AZURE_AD_CLIENT_SECRET': web_client_secret,
                'RULELEDGER_API_SCOPE': f"api://{entra['api_client_id']}/access_as_user", 'RULELEDGER_WORKSPACE_ID': tenant['workspace_id']},
    }
    if features.get('teams'):
        lanes['api']['teams'], lanes['answer']['teams'] = teams_lanes(config, origin=origin, workspace_id=tenant['workspace_id'],
                                                                      bot_secret=teams_bot_secret)
    if 'rl_screening' in passwords:
        lanes['screening'] = {**base, 'passwords': {'screening': passwords['rl_screening']}}
    tfvars = {key: config[key] for key in ('account_id', 'region', 'availability_zones', 'organization_id', 'billing_alert_email',
                                           'gross_monthly_budget_usd', 'net_monthly_budget_usd')}
    tfvars.update(api_certificate_arn=config['certificate_arn'], dns_zone_id=config['dns_zone_id'], public_hostname=config['hostname'],
                  enable_database=True, deployment_approved=True,
                  runtime_readiness_approved=True, enable_upload_screening=bool(features.get('screening')),
                  enable_teams=bool(features.get('teams')), model_provider=models,
                  # Bedrock model IDs become the task roles' IAM grants; Foundry needs none (its key is in the secret).
                  worker_model_ids=({lane: sorted(policies[lane]['approved_models']) for lane in ('ingestion', 'answer')}
                                    if models == 'bedrock' else {}))
    return lanes, tfvars


def _models(models, policy, api_key):
    return {'bedrock_policy': policy} if models == 'bedrock' else {'foundry_policy': policy, 'foundry_api_key': api_key}


def _put(client, name, payload):
    value = json.dumps(payload)
    try:
        client.put_secret_value(SecretId=name, SecretString=value)
    except client.exceptions.ResourceNotFoundException:
        return client.create_secret(Name=name, SecretString=value, Tags=[{'Key': 'Product', 'Value': 'Ruleledger'}])['ARN']
    return client.describe_secret(SecretId=name)['ARN']


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path, help='non-secret Terraform variables for STAGING_TFVARS_JSON')
    args = parser.parse_args(argv)
    import boto3
    config = json.loads(args.config.expanduser().read_text())
    session = boto3.Session(region_name=config['region'])
    if session.client('sts').get_caller_identity()['Account'] != config['account_id']:
        print('Your AWS credentials are for a different account than the config', file=sys.stderr)
        return 1
    try:
        instance = session.client('rds').describe_db_instances(DBInstanceIdentifier='ruleledger-staging')['DBInstances'][0]
        host = instance['Endpoint']['Address']
    except Exception:
        print('No staging database yet: run the "Open staging window" workflow once with foundation_only=true', file=sys.stderr)
        return 1
    region = config['region']
    with urllib.request.urlopen(f'https://truststore.pki.rds.amazonaws.com/{region}/{region}-bundle.pem', timeout=20) as response:
        ca = response.read().decode()
    if not ca.startswith('-----BEGIN CERTIFICATE-----'):
        print('Unexpected RDS certificate bundle', file=sys.stderr)
        return 1
    try:
        models = provider(config)
        foundry_key = None
        if models == 'bedrock':
            policies = {lane: worker_policy(config['bedrock_policies'][lane], config, lane) for lane in ('ingestion', 'answer')}
        else:
            policies = dict.fromkeys(('ingestion', 'answer'), foundry_policy(config['foundry']['policy'], config))
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'azure'))
            import foundry_check
            from ruleledger.ai.foundry_runtime import FoundryPolicy
            for line in foundry_check.verify(FoundryPolicy(policies['ingestion']), config['foundry']['resource_group']):
                print(line)
    except (ConfigRejected, ValueError, RuntimeError) as exc:
        print(f'Not ready: {exc}', file=sys.stderr)
        return 1
    if models == 'foundry':
        foundry_key = getpass.getpass("Foundry resource's API key (Keys and Endpoint; not shown): ")
    client_secret = getpass.getpass("Web app registration's client secret (not shown): ")
    directory_secret = None
    if config['features'].get('directory'):
        directory_secret = getpass.getpass("Directory app's client secret, for reading people from Microsoft (not shown): ")
    teams_secret = None
    if config['features'].get('teams'):
        teams_secret = getpass.getpass("Teams bot app's client secret (not shown): ")
    lanes, tfvars = build(config, database_host=host, rds_ca_pem=ca, web_client_secret=client_secret, policies=policies,
                          directory_client_secret=directory_secret, teams_bot_secret=teams_secret, foundry_api_key=foundry_key)
    client = session.client('secretsmanager')
    tfvars['runtime_secret_arns'] = {lane: _put(client, f'ruleledger-staging/{lane}', payload) for lane, payload in lanes.items()}
    args.out.expanduser().write_text(json.dumps(tfvars, indent=2) + '\n')
    os.chmod(args.out.expanduser(), 0o600)
    print(f"Wrote {len(lanes)} secrets ({', '.join(sorted(lanes))}); Terraform variables in {args.out}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
