"""Approval chains that follow the organisation (M38, ADR-114): manager, manager's manager and department steps,
the fallback when the structure names nobody, and names on screen without changing what a vote is bound to."""

import os
import unittest

try:
    import test_approval_chain as base
except ImportError:
    from tests import test_approval_chain as base


@unittest.skipUnless(os.environ.get('RULELEDGER_TEST_DATABASE_URL'), 'isolated PostgreSQL not configured')
class StructureApprovalTests(base.ApprovalChainDatabaseTests):
    def setUp(self):
        super().setUp()
        # The directory: owner (who submits the change) reports to manager, who reports to lead. Finance holds owner,
        # manager and deputy; ravi is in Tax.
        people = [('u-lead', 'lead', 'Lena Lead', 'Finance', None), ('u-manager', 'manager', 'Mohan Manager', 'Finance', 'u-lead'),
                  ('u-owner', 'owner', 'Olga Owner', 'Finance', 'u-manager'), ('u-deputy', 'deputy', 'Dev Deputy', 'Finance', None),
                  ('u-ravi', 'ravi', 'Ravi Kumar', 'Tax', None)]
        for uid, principal, name, department, _ in people:
            self.db.execute('''INSERT INTO scim_users (organization_id,id,principal_id,user_name,display_name,department,source)
                VALUES ('a',%s,%s,%s,%s,%s,'directory')''', (uid, principal, f'{principal}@contoso.example', name, department))
        for uid, _, _, _, manager in people:
            if manager:
                self.db.execute("UPDATE scim_users SET manager_user_id=%s WHERE organization_id='a' AND id=%s", (manager, uid))

    def chain(self, steps):
        return self.define(steps=steps)

    def test_steps_name_the_manager_then_the_managers_manager_and_publish(self):
        from ruleledger.persistence.approval_chains import my_approvals
        self.chain([dict(position=1, name='Manager', members=['ravi'], members_from='manager'),
                    dict(position=2, name='Department head', members=['ravi'], members_from='skip_manager')])
        self.assign()
        self.assertEqual([a['step'] for a in my_approvals(self.db, **self.as_('manager'))], ['Manager'])
        self.assertEqual(my_approvals(self.db, **self.as_('ravi')), [])  # the fallback is not used: the structure named someone
        self.assertEqual(self.vote('manager'), 'in_progress')
        self.assertEqual(self.vote('lead'), 'approved')
        self.assertIsNotNone(self.final())
        rows = self.db.execute('SELECT step_name,principal_id,resolved_from FROM candidate_step_members ORDER BY step_name').fetchall()
        self.assertEqual(rows, [('Department head', 'lead', 'structure'), ('Manager', 'manager', 'structure')])

    def test_department_step_and_the_fallback_when_the_structure_names_nobody(self):
        from ruleledger.persistence.approval_chains import my_approvals
        self.db.execute("UPDATE scim_users SET manager_user_id=NULL WHERE organization_id='a' AND id='u-owner'")
        self.chain([dict(position=1, name='Manager', members=['ravi'], members_from='manager'),
                    dict(position=1, name='Finance reviewers', members=['ravi'], members_from='department', required=2)])
        self.assign()
        by_step = {}
        for step, principal, how in self.db.execute('SELECT step_name,principal_id,resolved_from FROM candidate_step_members').fetchall():
            by_step.setdefault(step, set()).add((principal, how))
        self.assertEqual(by_step['Manager'], {('ravi', 'fallback')})  # no manager on record
        self.assertEqual(by_step['Finance reviewers'], {('deputy', 'structure'), ('lead', 'structure'), ('manager', 'structure')})
        self.assertEqual({a['step'] for a in my_approvals(self.db, **self.as_('deputy'))}, {'Finance reviewers'})

    def test_a_later_directory_change_does_not_move_an_approval_in_progress(self):
        from ruleledger.persistence.approval_chains import my_approvals
        self.chain([dict(position=1, name='Manager', members=['ravi'], members_from='manager')])
        self.assign()
        self.db.execute("UPDATE scim_users SET manager_user_id='u-deputy' WHERE organization_id='a' AND id='u-owner'")
        self.assertEqual([a['step'] for a in my_approvals(self.db, **self.as_('manager'))], ['Manager'])
        self.assertEqual(my_approvals(self.db, **self.as_('deputy')), [])

    def test_names_show_but_a_rename_does_not_invalidate_a_read_decision(self):
        from ruleledger.persistence.human_review import decide_candidate, preview_candidate
        self.chain([dict(position=1, name='Manager', members=['ravi'], members_from='manager')])
        self.assign()
        self.vote('manager')
        preview = preview_candidate(self.db, **self.as_('ravi'), candidate_id=self.candidate)
        self.assertEqual(preview['chain']['people']['manager'], 'Mohan Manager')
        self.assertEqual(preview['chain']['steps'][0]['members_from'], 'manager')
        self.assertEqual(preview['chain']['steps'][0]['resolved_from'], 'structure')
        self.db.execute("UPDATE scim_users SET display_name='Mohan M.' WHERE organization_id='a' AND id='u-manager'")
        self.assertIsNotNone(decide_candidate(self.db, **self.as_('ravi'), candidate_id=self.candidate, decision_digest=preview['decision_digest'],
                                              approve=True, rationale='Final'))

    def test_a_client_step_cannot_follow_the_organisation(self):
        from ruleledger.persistence.approval_chains import ChainUnavailable
        with self.assertRaisesRegex(ChainUnavailable, 'client step'):
            self.chain([dict(position=1, name='Client', members=['client1'], members_from='manager', external=True)])

    def test_pickers_find_people_by_name_with_my_department_first(self):
        from ruleledger.persistence.people import search_members
        with self.db.cursor() as cur:
            found = search_members(cur, ('a', 'ap'), 'owner')
            self.assertEqual([p['name'] for p in found[:3]], ['Dev Deputy', 'Lena Lead', 'Mohan Manager'])  # Finance first
            self.assertEqual(search_members(cur, ('a', 'ap'), 'owner', text='kumar')[0]['principal_id'], 'ravi')
            self.assertEqual([p['principal_id'] for p in search_members(cur, ('a', 'ap'), 'owner', department='Tax')], ['ravi'])


# Only this file's tests: the inherited ones already run in test_approval_chain.
for _name in [n for n in vars(base.ApprovalChainDatabaseTests) if n.startswith('test_')]:
    if _name not in vars(StructureApprovalTests):
        setattr(StructureApprovalTests, _name, None)


if __name__ == '__main__':
    unittest.main()
