"""Immediate suspension of one person (incident containment, RUNBOOKS R10).

Suspending turns off, in one transaction: the person, every identity link (Entra sign-in, Teams, agent API) and
every workspace membership. Each of those already ends access on every path (ACCESS_MATRIX.md); queued answers,
Teams replies and notifications re-check access before delivery. SCIM provisioning treats a suspended person as
inactive, so a sync from Entra cannot re-enable them. Lifting restores exactly what was active before, unless
Entra has since deactivated or deleted the person, in which case they stay inactive.
"""

import json
from uuid import uuid4

from ruleledger.persistence.provisioning import audit


class SuspensionRejected(ValueError):
    pass


def _reason(text, name='reason'):
    if not isinstance(text, str) or not 3 <= len(text.strip()) <= 500:
        raise SuspensionRejected(f'A {name} of 3 to 500 characters is required')
    return text.strip()


def is_suspended(cur, organization_id, principal_id) -> bool:
    return cur.execute('SELECT 1 FROM principal_suspensions WHERE organization_id=%s AND principal_id=%s AND lifted_at IS NULL',
                       (organization_id, principal_id)).fetchone() is not None


def suspend_person(connection, *, organization_id, principal_id, actor, reason, reference=None) -> dict:
    reason = _reason(reason)
    with connection.transaction(), connection.cursor() as cur:
        row = cur.execute('SELECT active FROM principals WHERE organization_id=%s AND id=%s FOR UPDATE', (organization_id, principal_id)).fetchone()
        if row is None:
            raise SuspensionRejected('No such person')
        if is_suspended(cur, organization_id, principal_id):
            raise SuspensionRejected('That person is already suspended')
        bindings = cur.execute('''UPDATE identity_bindings SET active=false WHERE organization_id=%s AND principal_id=%s AND active
            RETURNING issuer,subject''', (organization_id, principal_id)).fetchall()
        memberships = cur.execute('''UPDATE workspace_memberships SET active=false WHERE organization_id=%s AND principal_id=%s AND active
            RETURNING workspace_id,role''', (organization_id, principal_id)).fetchall()
        cur.execute('UPDATE principals SET active=false WHERE organization_id=%s AND id=%s', (organization_id, principal_id))
        prior = {'principal_active': row[0], 'bindings': sorted(map(list, bindings)), 'memberships': sorted(map(list, memberships))}
        suspension = str(uuid4())
        cur.execute('''INSERT INTO principal_suspensions (organization_id,id,principal_id,suspended_by,reason,reference,prior)
            VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)''', (organization_id, suspension, principal_id, actor, reason, reference, json.dumps(prior)))
        audit(cur, organization_id, actor=actor, action='person_suspended', subject_type='principal', subject_id=principal_id,
              suspension_id=suspension, bindings=len(bindings), memberships=len(memberships), reference=reference)
    return {'suspension_id': suspension, 'bindings': len(bindings), 'memberships': len(memberships)}


def lift_suspension(connection, *, organization_id, principal_id, actor, reason) -> dict:
    reason = _reason(reason)
    with connection.transaction(), connection.cursor() as cur:
        row = cur.execute('''SELECT id,prior FROM principal_suspensions WHERE organization_id=%s AND principal_id=%s AND lifted_at IS NULL
            FOR UPDATE''', (organization_id, principal_id)).fetchone()
        if row is None:
            raise SuspensionRejected('That person is not suspended')
        suspension, prior = row
        cur.execute('''UPDATE principal_suspensions SET lifted_by=%s,lifted_reason=%s,lifted_at=clock_timestamp()
            WHERE organization_id=%s AND id=%s''', (actor, reason, organization_id, suspension))
        scim = cur.execute('''SELECT active AND deleted_at IS NULL FROM scim_users WHERE organization_id=%s AND principal_id=%s''',
                           (organization_id, principal_id)).fetchone()
        if scim is not None and not scim[0]:
            restored = False  # Entra deactivated or deleted them meanwhile: they stay inactive
        else:
            restored = True
            cur.execute('UPDATE principals SET active=%s WHERE organization_id=%s AND id=%s', (prior['principal_active'], organization_id, principal_id))
            for issuer, subject in prior['bindings']:
                cur.execute('''UPDATE identity_bindings SET active=true WHERE organization_id=%s AND issuer=%s AND subject=%s AND principal_id=%s''',
                            (organization_id, issuer, subject, principal_id))
            for workspace_id, role in prior['memberships']:
                cur.execute('''UPDATE workspace_memberships SET active=true,role=%s WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s''',
                            (role, organization_id, workspace_id, principal_id))
        audit(cur, organization_id, actor=actor, action='suspension_lifted', subject_type='principal', subject_id=principal_id,
              suspension_id=suspension, restored=restored)
    return {'suspension_id': suspension, 'restored': restored}
