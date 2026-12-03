"""Build the Ruleledger Teams app package (manifest.json + icons, zipped) for upload to Teams admin.

    python integrations/teams/build_package.py --app-id <bot Entra app ID> --web-url https://ruleledger.contoso.com \
        --privacy-url https://contoso.com/privacy --terms-url https://contoso.com/terms --version 1.0.0 --out dist/

The bot's Entra app ID is used for the Teams app, the bot and the activity-feed notifications
(`webApplicationInfo`), so one single-tenant app registration serves all three.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import UUID
import zipfile

HERE = Path(__file__).resolve().parent
ACTIVITY_TYPE = 'ruleChanged'  # must equal TeamsActivitySender.ACTIVITY_TYPE (checked by tests)


def _https(url: str, name: str) -> str:
    p = urlsplit(url)
    if p.scheme != 'https' or not p.hostname or p.query or p.fragment or p.username or p.port:
        raise ValueError(f'{name} must be an https URL without query, port or credentials')
    return url.rstrip('/')


def manifest(*, app_id: str, web_url: str, privacy_url: str, terms_url: str, version: str) -> dict:
    app_id = str(UUID(app_id))
    if not re.fullmatch(r'\d{1,4}\.\d{1,4}\.\d{1,4}', version):
        raise ValueError('version must look like 1.0.0')
    web = _https(web_url, 'web URL')
    values = {'APP_ID': app_id, 'WEB_URL': web, 'WEB_HOST': urlsplit(web).hostname, 'PRIVACY_URL': _https(privacy_url, 'privacy URL'),
              'TERMS_URL': _https(terms_url, 'terms URL'), 'VERSION': version, 'ACTIVITY_TYPE': ACTIVITY_TYPE}
    text = (HERE / 'manifest.template.json').read_text()
    for key, value in values.items():
        text = text.replace('{{' + key + '}}', value)
    if '{{' in text:
        raise ValueError('Unfilled manifest placeholder')
    return json.loads(text)


def build(out_dir: Path, **values) -> Path:
    data = manifest(**values)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"ruleledger-teams-{data['version']}.zip"
    with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('manifest.json', json.dumps(data, indent=2, ensure_ascii=False))
        for icon in ('color.png', 'outline.png'):
            z.write(HERE / icon, icon)  # files at the root of the zip, as Teams requires
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description='Build the Ruleledger Teams app package')
    for name in ('app-id', 'web-url', 'privacy-url', 'terms-url'):
        parser.add_argument('--' + name, required=True)
    parser.add_argument('--version', default='1.0.0')
    parser.add_argument('--out', default='dist')
    args = parser.parse_args(argv)
    path = build(Path(args.out), app_id=args.app_id, web_url=args.web_url, privacy_url=args.privacy_url, terms_url=args.terms_url, version=args.version)
    print(path)


if __name__ == '__main__':
    main()
