"""The administrator command line: what each command calls, prints and returns. No database: every action is replaced."""

from contextlib import nullcontext, redirect_stderr, redirect_stdout
import importlib.util
import io
import os
import unittest
from unittest.mock import patch

from ruleledger import admin

ENV = {'RULELEDGER_ADMIN_DATABASE_URL': 'postgresql://unused', 'RULELEDGER_ORGANIZATION_ID': 'a', 'RULELEDGER_ENTRA_TENANT_ID': 'tenant',
       'RULELEDGER_SLACK_BOT_TOKEN': 'x', 'RULELEDGER_MICROSOFT_TENANT_ID': 'tenant', 'RULELEDGER_MICROSOFT_APP_ID': 'app',
       'RULELEDGER_MICROSOFT_APP_SECRET': 's3cret-value', 'RULELEDGER_TEAMS_TENANT_ID': 'tenant', 'RULELEDGER_TEAMS_BOT_APP_ID': 'app',
       'RULELEDGER_TEAMS_APP_SECRET': 's3cret-value', 'RULELEDGER_GOOGLE_DOMAIN': 'example.com', 'RULELEDGER_GOOGLE_ADMIN_SUBJECT': 'it@example.com'}
P = 'ruleledger.persistence.'
WHERE = ['--workspace', 'ap', '--by', 'boss']
ACTIVATED = dict(connection_id='c1', members=12, group_name='AP Team', channel_kind='standard')
PURGE = ['--by', 'a', '--approved-by', 'b', '--reason', 'asked']

# command line, what it calls, that call's result, what it prints
COMMANDS = [
    (['suspend-person', '--principal', 'ravi', '--by', 'boss', '--reason', 'lost'], P + 'suspension.suspend_person', dict(bindings=2, memberships=1),
     'Suspended: 2 identity links and 1 memberships turned off.'),
    (['lift-suspension', '--principal', 'ravi', '--by', 'boss', '--reason', 'found'], P + 'suspension.lift_suspension', dict(restored=True),
     'Lifted; previous access restored.'),
    (['lift-suspension', '--principal', 'ravi', '--by', 'boss', '--reason', 'found'], P + 'suspension.lift_suspension', dict(restored=False),
     'Lifted, but Entra has deactivated this person, so they stay inactive.'),
    (['grant-admin', '--principal', 'ravi', '--by', 'op'], 'ruleledger.admin.grant_admin', None, 'Granted.'),
    (['revoke-admin', '--principal', 'ravi', '--by', 'op'], 'ruleledger.admin.grant_admin', None, 'Revoked.'),
    (['ops-status'], P + 'ops_metrics.snapshot', {'queued': 3}, '{\n  "queued": 3\n}'),
    (['link-slack', *WHERE, '--team', 'T1', '--user', 'U1', '--principal', 'ravi'], 'ruleledger.admin.link_slack', None, 'Linked the Slack account.'),
    (['unlink-slack', *WHERE, '--team', 'T1', '--user', 'U1'], 'ruleledger.admin.link_slack', None, 'Unlinked the Slack account.'),
    (['link-google', *WHERE, '--account', '1', '--principal', 'ravi'], 'ruleledger.admin.link_google', None, 'Linked.'),
    (['unlink-google', *WHERE, '--account', '1'], 'ruleledger.admin.link_google', None, 'Unlinked.'),
    (['link-teams', *WHERE, '--tenant', 't', '--object-id', 'o', '--principal', 'ravi'], 'ruleledger.admin.link_teams', None, 'Linked the Teams account to ravi.'),
    (['unlink-teams', *WHERE, '--tenant', 't', '--object-id', 'o'], 'ruleledger.admin.unlink_teams', None, 'Unlinked the Teams account.'),
    (['activate-slack', '--workspace', 'ap', '--request', 'r'], P + 'slack_activation.activate_slack', ACTIVATED, 'Activated: connection c1, 12 channel members.'),
    (['activate-teams-channel', '--workspace', 'ap', '--request', 'r'], P + 'teams_activation.activate_teams_channel', ACTIVATED,
     'Activated: connection c1, standard channel, 12 members in your organization can see what it brings in.'),
    (['activate-group-connection', *WHERE, '--request', 'r', '--readers-group', 'g', '--statement', 'why'], P + 'group_activation.activate_group_connection', ACTIVATED,
     'Activated: connection c1; the 12 members of AP Team can see what it brings in.'),
    (['activate-google-connection', *WHERE, '--request', 'r', '--readers-group', 'g@example.com', '--statement', 'why'],
     P + 'google_activation.activate_google_connection', ACTIVATED, 'Activated: connection c1; the 12 members of AP Team can see what it brings in.'),
    (['purge-source', '--source', 's', *PURGE, '--yes'], P + 'erasure.purge_source', {'rows': 1}, '{\n  "rows": 1\n}'),
    (['erase-person', '--principal', 'ravi', *PURGE, '--yes'], P + 'erasure.erase_person', {'rows': 1}, '{\n  "rows": 1\n}'),
    (['set-retention', '--by', 'a', '--answer-days', '365', '--notification-days', '90', '--rejected-upload-days', '30'], P + 'erasure.set_retention', None, 'Retention set.'),
    (['apply-retention'], P + 'erasure.apply_retention', {'answers': 0}, '{"answers": 0}'),
]


@unittest.skipUnless(importlib.util.find_spec('psycopg'), 'database driver not installed')
class AdminCommandTests(unittest.TestCase):
    def run_command(self, argv, env=ENV):
        out, err = io.StringIO(), io.StringIO()
        clean = {k: v for k, v in os.environ.items() if not k.startswith('RULELEDGER_')}
        with patch.dict(os.environ, {**clean, **env}, clear=True), patch('psycopg.connect', lambda *a, **k: nullcontext(self.conn)), \
                patch('ruleledger.ingestion.microsoft_transport.EntraApplicationToken'), patch('ruleledger.ingestion.slack.SlackClient'), \
                patch('ruleledger.admin.google_key_info', return_value={}), redirect_stdout(out), redirect_stderr(err):
            code = admin.main(argv)
        return code, out.getvalue().strip(), err.getvalue().strip()

    def setUp(self):
        self.conn = object()

    def test_each_command_calls_one_action_and_says_what_happened(self):
        for argv, target, result, printed in COMMANDS:
            with self.subTest(' '.join(argv[:1])), patch(target, return_value=result) as action:
                self.assertEqual(self.run_command(argv), (0, printed, ''))
                action.assert_called_once()
                self.assertIs(action.call_args.args[0], self.conn)
                self.assertIn('a', (*action.call_args.args, action.call_args.kwargs.get('organization_id')))

    def test_a_refusal_is_one_line_on_stderr_and_exit_code_1(self):
        from ruleledger.persistence.erasure import ErasureRejected
        from ruleledger.persistence.suspension import SuspensionRejected
        prefix = {'activate-slack': 'Slack activation failed: ', 'activate-teams-channel': 'Teams channel activation failed: ',
                  'activate-group-connection': 'Activation failed: ', 'activate-google-connection': 'Activation failed: '}
        for argv, target, _result, _printed in COMMANDS:
            name = argv[0]
            if name in ('ops-status',):
                continue
            error = (ErasureRejected if 'erasure' in target else SuspensionRejected if 'suspension' in target else admin.AdminRejected)('Not allowed')
            with self.subTest(name), patch(target, side_effect=error):
                self.assertEqual(self.run_command(argv), (1, '', prefix.get(name, '') + 'Not allowed'))

    def test_erasing_needs_an_explicit_yes(self):
        for argv, target in ((['purge-source', '--source', 's', *PURGE], 'purge_source'), (['erase-person', '--principal', 'p', *PURGE], 'erase_person')):
            with self.subTest(argv[0]), patch(P + 'erasure.' + target) as action:
                self.assertEqual(self.run_command(argv), (2, '', 'This cannot be undone. Re-run with --yes to proceed.'))
                action.assert_not_called()

    def test_settings_are_required_before_connecting(self):
        with self.assertRaises(SystemExit) as stopped:
            self.run_command(['ops-status'], env={})
        self.assertEqual(stopped.exception.code, 2)

    def test_checking_an_audit_file_needs_no_database(self):
        code, out, err = self.run_command(['verify-audit', '/nonexistent/audit.jsonl'], env={})
        self.assertEqual((code, out), (1, ''))
        self.assertTrue(err)


if __name__ == '__main__':
    unittest.main()
