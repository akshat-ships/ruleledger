"""Append-only governance audit entries, written in the caller's transaction.

Details hold identifiers, settings and rationales only, never rule statements or evidence
text, so an audit export cannot reveal content an owner is not entitled to read.
"""

import json
from uuid import uuid4

MAX_DETAILS = 8000


def record(cur, where, /, *, actor, action, subject_type, subject_id, **details):
    payload = json.dumps(details, default=str, sort_keys=True)
    if len(payload) > MAX_DETAILS:
        raise ValueError('Audit details too large')
    cur.execute("""INSERT INTO governance_audit (organization_id,workspace_id,id,actor_id,action,subject_type,subject_id,details)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""", (*where, str(uuid4()), actor, action, subject_type, str(subject_id), payload))
