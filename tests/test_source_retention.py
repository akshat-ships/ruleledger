"""M55: per-source retention removes what came in and never became part of a rule, and keeps everything a rule relies on."""

from datetime import UTC, datetime, timedelta
import os
import unittest

try:
    import test_connector_attachments as base
except ImportError:  # pragma: no cover
    from tests import test_connector_attachments as base

email, PDF, CSV = base.email, base.PDF, base.CSV


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class SourceRetentionTests(base.ConnectorAttachmentTests):
    def setUp(self):
        super().setUp()
        self.now = datetime.now(UTC)

    def rule(self, days, kind='connection', target=None):
        self.db.execute("""INSERT INTO source_retention_rules (organization_id,kind,target_id,unused_days,set_by) VALUES ('a',%s,%s,%s,'owner')
            ON CONFLICT (organization_id,kind,target_id) DO UPDATE SET unused_days=EXCLUDED.unused_days""", (kind, target or self.connection_id, days))

    def age(self, days):
        self.db.execute("UPDATE source_revisions SET received_at=now()-make_interval(days=>%s) WHERE source_id LIKE 'connector:%%'", (days,))

    def apply(self):
        from ruleledger.persistence.erasure import apply_retention
        return apply_retention(self.db, organization_id='a', now=self.now)

    def purged(self, revisions=False):
        rows = self.db.execute("""SELECT r.source_id,p.purged_at IS NOT NULL FROM source_revisions r
            JOIN revision_payloads p ON (p.organization_id,p.source_id,p.revision_id)=(r.organization_id,r.source_id,r.id)
            WHERE r.source_id LIKE 'connector:%%'""").fetchall()
        return sorted(r[1] for r in rows) if revisions else dict(rows)

    def sources(self):
        email_source = self.db.execute('SELECT source_id FROM connector_resources').fetchone()[0]
        pdf, csv = [r[0] for r in self.db.execute('SELECT source_id FROM connector_attachments ORDER BY position')]
        return email_source, pdf, csv

    def cite(self, source):
        """A proposed rule change uses this source as evidence."""
        self.db.execute("INSERT INTO claims VALUES ('a','admissions','tolerance','{}') ON CONFLICT DO NOTHING")
        revision = self.db.execute('SELECT id FROM source_revisions WHERE source_id=%s', (source,)).fetchone()[0]
        self.db.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,submitted_by,submitted_at)
            VALUES ('a','admissions','cand-x','tolerance','Tolerance is 3%%.',now(),'owner',now())""")
        self.db.execute("INSERT INTO candidate_evidence VALUES ('a','admissions','cand-x',%s,%s,'page:1')", (source, revision))

    def test_only_what_nothing_relies_on_is_removed_and_a_tombstone_remains(self):
        message = email(('AP SOP v3.pdf', 'application/pdf', PDF), ('rates.csv', 'text/csv', CSV))
        self.sync(self.mail(message))
        mail, pdf, csv = self.sources()
        self.cite(pdf)  # the SOP became a proposed change; the email and the spreadsheet didn't
        self.rule(90)
        self.age(30)
        self.assertEqual(self.apply()['unused_source_items'], 0)  # too new
        self.age(120)
        self.assertEqual(self.apply()['unused_source_items'], 2)
        self.assertEqual(self.purged(), {mail: True, pdf: False, csv: True})
        tombstones = self.db.execute("""SELECT source_id,requested_by,approved_by,reason FROM source_purges ORDER BY source_id""").fetchall()
        self.assertEqual(sorted(t[0] for t in tombstones), sorted([mail, csv]))
        self.assertTrue(all(t[1:] == ('owner', f'retention:connection:{self.connection_id}', 'Retention: not part of any rule after 90 days')
                            for t in tombstones))
        # Its readers lose it; the parsed text is gone too.
        self.assertEqual(self.db.execute('SELECT count(*) FROM revision_access_grants WHERE source_id=%s AND revoked_at IS NULL', (mail,)).fetchone()[0], 0)
        self.assertEqual(self.apply()['unused_source_items'], 0)  # once

    def test_the_connector_seeing_a_removed_email_again_keeps_it_removed(self):
        message = email(('rates.csv', 'text/csv', CSV))
        self.sync(self.mail(message))
        self.rule(30)
        self.age(60)
        self.assertEqual(self.apply()['unused_source_items'], 2)
        self.sync(self.mail(message))  # still in the folder: no error, nothing comes back
        self.assertEqual(self.purged(revisions=True), [True, True])
        # An edit is new content, kept until it too is old and unused.
        self.sync(self.mail(email(('rates.csv', 'text/csv', CSV + b'Kestrel,2%\n')), revision='r2'))
        self.assertEqual(self.purged(revisions=True), [False, False, True, True])

    def test_waiting_possible_rules_keep_their_source_and_keep_everything_is_the_default(self):
        self.sync(self.mail(email(('rates.csv', 'text/csv', CSV))))
        mail, _ = [r[0] for r in self.db.execute('SELECT source_id FROM connector_resources')] + [None]
        self.age(400)
        self.assertEqual(self.apply()['unused_source_items'], 0)  # no rule set: everything is kept
        revision = self.db.execute('SELECT id FROM source_revisions WHERE source_id=%s', (mail,)).fetchone()[0]
        self.db.execute("""INSERT INTO canonical_blocks (organization_id,source_id,revision_id,ordinal,kind,locator,content,section_path)
            VALUES ('a',%s,%s,1,'paragraph','body:paragraph:1','Please use the attached from Monday.','{}')""", (mail, revision))
        self.db.execute("""INSERT INTO extraction_runs (organization_id,workspace_id,source_id,revision_id,id,model_id,prompt_version,input_digest)
            VALUES ('a','admissions',%s,%s,'run-1','m','p',repeat('c',64))""", (mail, revision))
        self.db.execute("""INSERT INTO extraction_proposals (organization_id,workspace_id,id,run_id,source_id,revision_id,locator,kind,statement,quote)
            VALUES ('a','admissions','prop-1','run-1',%s,%s,'body:paragraph:1','rule','Use the attached rates.','Please use the attached')""",
                        (mail, revision))
        self.rule(30)
        self.assertEqual(self.apply()['unused_source_items'], 1)  # the attachment; the email waits for the owner
        self.assertFalse(self.purged()[mail])
        self.rule(None)
        self.age(800)
        self.db.execute('DELETE FROM extraction_proposals')
        self.assertEqual(self.apply()['unused_source_items'], 0)  # switched back to keep everything


# The base classes' own tests run in their own modules.
for _name in [n for n in dir(base.ConnectorAttachmentTests) if n.startswith('test_') and n not in SourceRetentionTests.__dict__]:
    setattr(SourceRetentionTests, _name, None)


if __name__ == '__main__':
    unittest.main()
