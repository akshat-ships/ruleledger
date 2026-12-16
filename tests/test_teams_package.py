"""The Teams app package: valid manifest, icons Teams accepts, and the activity type the sender uses."""

import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('teams_package', ROOT / 'integrations/teams/build_package.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)
APP = '11111111-2222-3333-4444-555555555555'
VALUES = dict(app_id=APP, web_url='https://ruleledger.contoso.example/', privacy_url='https://contoso.example/privacy',
              terms_url='https://contoso.example/terms', version='1.0.0')


def png_size(data: bytes):
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    width, height = struct.unpack('>II', data[16:24])
    return width, height, data[25]  # colour type 6 = RGBA


class PackageTests(unittest.TestCase):
    def test_package_has_a_complete_manifest_and_valid_icons(self):
        with tempfile.TemporaryDirectory() as out:
            path = package.build(Path(out), **VALUES)
            with zipfile.ZipFile(path) as z:
                self.assertEqual(sorted(z.namelist()), ['color.png', 'manifest.json', 'outline.png'])
                manifest = json.loads(z.read('manifest.json'))
                self.assertEqual(png_size(z.read('color.png')), (192, 192, 6))
                self.assertEqual(png_size(z.read('outline.png')), (32, 32, 6))
        self.assertNotIn('{{', json.dumps(manifest))
        self.assertEqual((manifest['id'], manifest['bots'][0]['botId'], manifest['webApplicationInfo']['id']), (APP, APP, APP))
        self.assertEqual(manifest['bots'][0]['scopes'], ['personal', 'team', 'groupChat'])  # private Q&A; channel signals; meetings (ADR-118)
        self.assertEqual(manifest['bots'][0]['commandLists'][0]['scopes'], ['personal'])
        self.assertEqual(manifest['authorization']['permissions']['resourceSpecific'],
                         [{'name': 'ChannelMessage.Read.Group', 'type': 'Application'},  # read only: the bot never posts in channels unasked
                          {'name': 'ChannelMember.Read.Group', 'type': 'Application'},  # channel members are its audience (ADR-097)
                          {'name': 'OnlineMeeting.ReadBasic.Chat', 'type': 'Application'},  # which meeting it was added to
                          {'name': 'OnlineMeetingTranscript.Read.Chat', 'type': 'Application'}])  # that meeting's transcript only
        self.assertTrue(manifest['webApplicationInfo']['resource'])
        self.assertEqual(manifest['validDomains'], ['ruleledger.contoso.example'])
        self.assertEqual(manifest['developer']['websiteUrl'], 'https://ruleledger.contoso.example')
        self.assertLessEqual(len(manifest['description']['short']), 80)
        self.assertLessEqual(len(manifest['name']['short']), 30)
        (command,) = manifest['composeExtensions'][0]['commands']  # "Send to Ruleledger" on any message (ADR-117)
        self.assertEqual((manifest['composeExtensions'][0]['botId'], command['type'], command['context'], command['fetchTask']),
                         (APP, 'action', ['message'], False))
        self.assertLessEqual(len(command['title']), 32)
        self.assertLessEqual(len(command['description']), 128)

    @unittest.skipUnless(importlib.util.find_spec('fastapi'), 'API dependencies not installed')
    def test_the_message_action_id_matches_the_endpoint(self):
        from ruleledger.api.teams import SEND_COMMAND
        command = package.manifest(**VALUES)['composeExtensions'][0]['commands'][0]
        self.assertEqual(command['id'], SEND_COMMAND)

    def test_activity_type_matches_the_notification_sender(self):
        from ruleledger.persistence.delivery import TeamsActivitySender
        activity = package.manifest(**VALUES)['activities']['activityTypes'][0]
        self.assertEqual(activity['type'], TeamsActivitySender.ACTIVITY_TYPE)
        self.assertEqual(activity['templateText'], '{topic}')  # the sender passes exactly one parameter, "topic"

    def test_inputs_are_validated(self):
        for bad in (dict(app_id='not-a-guid'), dict(web_url='http://x.example'), dict(privacy_url='https://x.example/?a=1'),
                    dict(version='v1'), dict(terms_url='https://user@x.example/terms')):
            with self.subTest(bad), self.assertRaises(ValueError):
                package.manifest(**{**VALUES, **bad})


if __name__ == '__main__':
    unittest.main()
