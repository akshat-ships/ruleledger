"""Items the model proposed that could not be checked against the text (ADR-105).

Owners see them next to the passage they came from and decide in one step: not a change, or a real change. A real
change becomes an ordinary extraction proposal whose quote is the whole passage (so the evidence check holds by
construction) and then follows the normal staging and review. Model text here is unverified and only displayed.
"""

from uuid import uuid4

from ruleledger.domain.instructions import instruction_like
from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.audit import record as audit
from ruleledger.persistence.publication import PublicationRejected
from ruleledger.persistence.source_inventory import source_names

KINDS = ('rule', 'procedure', 'definition', 'practice', 'proposed_change')
REASON = {'evidence': 'its quote is not in the passage', 'date': 'its date could not be read',
          'value': 'its value could not be read', 'fields': 'a part was missing', 'schema': 'it was malformed'}
WINDOW_DAYS = 90



def list_drops(connection, *, organization_id, workspace_id, identity, limit=100):
    """Open drops on revisions the owner can read now, oldest first, with the passage and how drops have been judged."""
    if not 1 <= limit <= 200:
        raise ValueError('Invalid page')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT d.id,d.source_id,d.revision_id,d.locator,d.kind,d.statement,d.reason,d.created_at,b.content
            FROM extraction_drops d JOIN revision_access_grants g ON (g.organization_id,g.source_id,g.revision_id)=(d.organization_id,d.source_id,d.revision_id)
                AND g.principal_id=%s AND g.revoked_at IS NULL AND g.expires_at>statement_timestamp()
            LEFT JOIN canonical_blocks b ON (b.organization_id,b.source_id,b.revision_id,b.locator)=(d.organization_id,d.source_id,d.revision_id,d.locator)
            WHERE d.organization_id=%s AND d.workspace_id=%s AND d.decision IS NULL
            ORDER BY d.created_at,d.id LIMIT %s""", (owner, *scope, limit))
        rows = cur.fetchall()
        names = source_names(cur, organization_id, workspace_id, [r[1] for r in rows])
        cur.execute("""SELECT count(*) FILTER (WHERE decision='real_change'),count(*) FILTER (WHERE decision='not_a_change'),count(*)
            FROM extraction_drops d WHERE d.organization_id=%s AND d.workspace_id=%s
              AND d.created_at > clock_timestamp() - make_interval(days => %s)""", (*scope, WINDOW_DAYS))
        real, not_change, surfaced = cur.fetchone()
        cur.execute("""SELECT coalesce(sum(r.rejected_items),0),
                (SELECT count(*) FROM extraction_proposals p JOIN extraction_runs q ON (q.organization_id,q.workspace_id,q.id)=(p.organization_id,p.workspace_id,p.run_id)
                 WHERE q.organization_id=%s AND q.workspace_id=%s AND q.created_at > clock_timestamp() - make_interval(days => %s))
            FROM extraction_runs r WHERE r.organization_id=%s AND r.workspace_id=%s AND r.created_at > clock_timestamp() - make_interval(days => %s)""",
            (*scope, WINDOW_DAYS, *scope, WINDOW_DAYS))
        dropped, proposed = cur.fetchone()
    return {'drops': [{'drop_id': i, 'source_id': s, 'source_title': names.get(s), 'revision_id': r, 'locator': loc, 'kind': k,
                       'statement': st, 'reason': reason, 'reason_text': REASON[reason], 'created_at': at, 'passage': passage,
                       'warnings': list(instruction_like(passage))}
                      for i, s, r, loc, k, st, reason, at, passage in rows],
            'measures': {'days': WINDOW_DAYS, 'items_proposed': proposed, 'items_dropped': dropped, 'surfaced': surfaced,
                         'judged_real': real, 'judged_not_a_change': not_change}}


def decide_drop(connection, *, organization_id, workspace_id, identity, drop_id, decision, statement=None, kind=None):
    """Record the owner's judgement. A real change with a passage becomes a proposal; returns its id, else None."""
    if decision not in ('not_a_change', 'real_change'):
        raise PublicationRejected('Invalid decision')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = workspace_actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT d.run_id,d.source_id,d.revision_id,d.locator,d.kind,d.statement,b.content FROM extraction_drops d
            JOIN revision_access_grants g ON (g.organization_id,g.source_id,g.revision_id)=(d.organization_id,d.source_id,d.revision_id)
                AND g.principal_id=%s AND g.revoked_at IS NULL AND g.expires_at>statement_timestamp()
            LEFT JOIN canonical_blocks b ON (b.organization_id,b.source_id,b.revision_id,b.locator)=(d.organization_id,d.source_id,d.revision_id,d.locator)
            WHERE d.organization_id=%s AND d.workspace_id=%s AND d.id=%s AND d.decision IS NULL FOR UPDATE OF d""",
            (owner, *scope, drop_id))
        row = cur.fetchone()
        if row is None:
            raise PublicationRejected('Item unavailable')
        run_id, source_id, revision_id, locator, model_kind, model_statement, passage = row
        proposal_id = None
        if decision == 'real_change' and locator is not None:
            text = statement if statement is not None else model_statement
            if not isinstance(text, str) or not text.strip() or len(text) > 2000:
                raise PublicationRejected('Statement required')
            kind = kind or model_kind or 'rule'
            if kind not in KINDS:
                raise PublicationRejected('Invalid kind')
            proposal_id = str(uuid4())
            cur.execute("""INSERT INTO extraction_proposals (organization_id,workspace_id,id,run_id,source_id,revision_id,locator,kind,statement,quote,warnings)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (*scope, proposal_id, run_id, source_id, revision_id, locator, kind, text.strip(), passage, list(instruction_like(passage))))
        cur.execute("""UPDATE extraction_drops SET decision=%s,decided_by=%s,decided_at=clock_timestamp(),proposal_id=%s
            WHERE organization_id=%s AND workspace_id=%s AND id=%s""", (decision, owner, proposal_id, *scope, drop_id))
        audit(cur, scope, actor=owner, action='extraction_drop_' + decision, subject_type='extraction_drop', subject_id=drop_id,
              source_id=source_id, revision_id=revision_id, proposal_id=proposal_id)
    return proposal_id
