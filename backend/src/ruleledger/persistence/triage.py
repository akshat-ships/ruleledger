"""Triage of communication revisions before extraction, owner relabelling and the question log.

`triage_revision` follows the extraction pattern: read blocks under current grants, call the
model outside any transaction, then re-check authorization and that the evidence is unchanged
before writing. Labels already present (including an owner's) are never overwritten by a run.
"""


from ruleledger.domain.triage import EXTRACT, LABELS, PROMPT_VERSION, SYSTEM, batches, model_input, parse_reply, rule_label, units
from ruleledger.ingestion.extraction import EvidenceChanged, ExtractionRejected
from ruleledger.persistence.audit import record as audit
from ruleledger.persistence.authorization import evidence_accessible


def _labels(cur, scope, source_id, revision_id):
    cur.execute("""SELECT unit,label FROM message_triage WHERE organization_id=%s AND workspace_id=%s AND source_id=%s AND revision_id=%s""",
                (*scope, source_id, revision_id))
    return dict(cur.fetchall())


def extractable(cur, scope, source_id, revision_id, blocks):
    """The blocks extraction may read: all of an ordinary document; only units labelled for extraction otherwise."""
    found = units(blocks)
    if not found:
        return blocks
    labels = _labels(cur, scope, source_id, revision_id)
    allowed = {loc for u in found if labels.get(u.id) in EXTRACT for loc in u.locators}
    return tuple(b for b in blocks if b.locator in allowed)


def triage_revision(connection, *, organization_id, workspace_id, source_id, revision_id, actor_id, model, request_active=lambda cur: True):
    """Label untriaged units of a communication revision; returns how many units remain untriaged."""
    from ruleledger.ingestion.proposals import _blocks
    if not connection.autocommit or connection.info.transaction_status.name != 'IDLE':
        raise ExtractionRejected('Triage requires a fresh autocommit connection')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        if not request_active(cur):
            raise ExtractionRejected('Triage request unavailable')
        blocks = _blocks(cur, scope, source_id, revision_id, actor_id)
        found = units(blocks)
        done = _labels(cur, scope, source_id, revision_id)
    pending = [u for u in found if u.id not in done]
    decided = {}
    for unit in pending:
        ruled = rule_label(unit)
        if ruled:
            decided[unit.id] = (*ruled, None, 'rule')
    for batch in batches([u for u in pending if u.id not in decided]):
        reply = model.complete(SYSTEM, model_input(batch))
        for unit_id, (label, reason, question) in parse_reply(reply.text, batch).items():
            decided[unit_id] = (label, reason, question, 'model')
    if not decided:
        return len(pending)
    with connection.transaction(), connection.cursor() as cur:
        if not request_active(cur):
            raise ExtractionRejected('Triage request unavailable')
        if _blocks(cur, scope, source_id, revision_id, actor_id) != blocks:
            raise EvidenceChanged('Evidence changed; retry triage')
        for unit in pending:
            if unit.id not in decided:
                continue
            label, reason, question, method = decided[unit.id]
            cur.execute("""INSERT INTO message_triage (organization_id,workspace_id,source_id,revision_id,unit,locators,label,reason,question,method,model_id,prompt_version)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (*scope, source_id, revision_id, unit.id, list(unit.locators), label, reason, question, method,
                 model.model_id if method == 'model' else None, PROMPT_VERSION))
    return len(pending) - len(decided)


def _parsed_blocks(cur, organization_id, source_id, revision_id):
    """Immutable parsed blocks, read without locks (callers have already checked owner and evidence)."""
    from ruleledger.ingestion.blocks import Block
    cur.execute("""SELECT ordinal,kind,locator,content,heading_level,section_path FROM canonical_blocks b
        WHERE organization_id=%s AND source_id=%s AND revision_id=%s AND EXISTS (SELECT 1 FROM ingestion_jobs j
            WHERE (j.organization_id,j.source_id,j.revision_id)=(b.organization_id,b.source_id,b.revision_id) AND j.status='parsed')
        ORDER BY ordinal""", (organization_id, source_id, revision_id))
    return tuple(Block(*row[:5], tuple(row[5] or ())) for row in cur.fetchall())


def _owner_with_evidence(cur, scope, identity, source_id, revision_id):
    from ruleledger.persistence.human_review import _actor
    from ruleledger.persistence.publication import PublicationRejected
    owner = _actor(cur, scope, identity, ('owner',))
    cur.execute('SELECT 1 FROM workspace_sources WHERE organization_id=%s AND workspace_id=%s AND source_id=%s', (*scope, source_id))
    if cur.fetchone() is None or not evidence_accessible(cur, scope[0], owner, [(source_id, revision_id, '')]):
        raise PublicationRejected('Source evidence unavailable')
    return owner


def relabel_unit(connection, *, organization_id, workspace_id, identity, source_id, revision_id, unit, label, rationale):
    """An owner's label replaces any other; extraction re-runs for the revision on the worker's next pass."""
    if label not in LABELS or not isinstance(rationale, str) or not rationale.strip() or len(rationale) > 300:
        raise ValueError('Invalid triage label or rationale')
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner_with_evidence(cur, scope, identity, source_id, revision_id)
        found = {u.id: u for u in units(_parsed_blocks(cur, organization_id, source_id, revision_id))}
        if unit not in found:
            raise ValueError('Unknown message unit')
        previous = _labels(cur, scope, source_id, revision_id).get(unit)
        cur.execute("""INSERT INTO message_triage (organization_id,workspace_id,source_id,revision_id,unit,locators,label,reason,method,decided_by,prompt_version)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'owner',%s,%s)
            ON CONFLICT (organization_id,workspace_id,source_id,revision_id,unit) DO UPDATE SET label=EXCLUDED.label,reason=EXCLUDED.reason,
                question=NULL,method='owner',model_id=NULL,decided_by=EXCLUDED.decided_by,prompt_version=EXCLUDED.prompt_version,decided_at=now()""",
            (*scope, source_id, revision_id, unit, list(found[unit].locators), label, rationale.strip(), owner, PROMPT_VERSION))
        audit(cur, scope, actor=owner, action='relabel_message', subject_type='message_unit',
              subject_id=f'{source_id}/{revision_id}/{unit}', previous=previous, label=label, rationale=rationale.strip())


TEXT_PREVIEW = 1200


def triage_overview(connection, *, organization_id, workspace_id, identity, source_id, revision_id):
    """Every unit of a revision with its label (None while untriaged), for the owner's review."""
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _owner_with_evidence(cur, scope, identity, source_id, revision_id)
        found = units(_parsed_blocks(cur, organization_id, source_id, revision_id))
        cur.execute("""SELECT unit,label,reason,question,method,decided_by FROM message_triage
            WHERE organization_id=%s AND workspace_id=%s AND source_id=%s AND revision_id=%s""", (*scope, source_id, revision_id))
        rows = {r[0]: r[1:] for r in cur.fetchall()}
    out = []
    for unit in found:
        label, reason, question, method, decided_by = rows.get(unit.id, (None,) * 5)
        # The owner already passed the evidence check for this revision, so the message text is shown (bounded).
        out.append(dict(unit=unit.id, blocks=len(unit.locators), text=unit.text[:TEXT_PREVIEW], truncated=len(unit.text) > TEXT_PREVIEW,
                        sender=dict(unit.headers).get('from'), label=label, reason=reason, question=question,
                        method=method, decided_by=decided_by, extracted=label in EXTRACT))
    return out


def open_questions(connection, *, organization_id, workspace_id, identity, limit=100):
    """Questions people asked in communications the owner can read: input for gaps and expert capture."""
    if type(limit) is not int or not 0 < limit <= 500:
        raise ValueError('Invalid limit')
    from ruleledger.persistence.human_review import _actor
    scope = (organization_id, workspace_id)
    with connection.transaction(), connection.cursor() as cur:
        owner = _actor(cur, scope, identity, ('owner',))
        cur.execute("""SELECT t.source_id,t.revision_id,t.unit,t.question,t.decided_at,
                (SELECT m.value FROM revision_metadata m WHERE (m.organization_id,m.source_id,m.revision_id)=(t.organization_id,t.source_id,t.revision_id)
                 AND m.field='title') FROM message_triage t
            WHERE t.organization_id=%s AND t.workspace_id=%s AND t.label='question' AND t.question IS NOT NULL
            ORDER BY t.decided_at DESC, t.source_id, t.revision_id, t.unit LIMIT %s""", (*scope, limit * 4))
        out = []
        for source_id, revision_id, unit, question, decided_at, title in cur.fetchall():
            if evidence_accessible(cur, organization_id, owner, [(source_id, revision_id, unit)]):
                out.append(dict(source_id=source_id, revision_id=revision_id, unit=unit, question=question, asked_at=decided_at, title=title))
            if len(out) == limit:
                break
        return out
