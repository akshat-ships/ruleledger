"""Internal proposal persistence; model calls outside database transactions."""

from hashlib import sha256
from uuid import uuid4

from ruleledger.domain.instructions import instruction_like
from ruleledger.domain import dates
from ruleledger.domain.temporal import Interval
from ruleledger.domain.values import InvalidTypedValue, validate_typed_value
from ruleledger.ingestion.blocks import Block
from ruleledger.ingestion.extraction import PROMPT_VERSION, EvidenceChanged, ExtractionRejected, ExtractionResult, extract_with_report, model_input
from ruleledger.persistence import change_cases
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.publication import _jsonb

CANDIDATE_KINDS = frozenset({'rule','procedure','definition','practice'})


def _membership(cur,scope,actor,owner=False):
    cur.execute("""SELECT m.role FROM workspace_memberships m JOIN principals p
        ON p.organization_id=m.organization_id AND p.id=m.principal_id
        WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s AND m.active AND p.active
        FOR SHARE OF m,p""", (*scope,actor))
    row = cur.fetchone()
    if row is None or (owner and row[0]!='owner'):
        raise ExtractionRejected('Workspace action unavailable')


def _blocks(cur,scope,source_id,revision_id,actor):
    _membership(cur,scope,actor)
    cur.execute("""SELECT 1 FROM workspace_sources WHERE organization_id=%s AND workspace_id=%s AND source_id=%s FOR SHARE""", (*scope,source_id))
    if cur.fetchone() is None or not evidence_accessible(cur,scope[0],actor,[(source_id,revision_id,'')]):
        raise ExtractionRejected('Source evidence unavailable')
    cur.execute("""SELECT ordinal,kind,locator,content,heading_level,section_path FROM canonical_blocks b WHERE organization_id=%s AND source_id=%s AND revision_id=%s
        AND EXISTS (SELECT 1 FROM ingestion_jobs j WHERE j.organization_id=b.organization_id AND j.source_id=b.source_id AND j.revision_id=b.revision_id AND j.status='parsed')
        ORDER BY ordinal FOR SHARE""", (scope[0],source_id,revision_id))
    return tuple(Block(*row[:5],tuple(row[5] or ())) for row in cur.fetchall())


def _readable(cur,scope,source_id,revision_id,actor_id):
    """Blocks extraction may read: communications only through units triaged for extraction."""
    from ruleledger.persistence.triage import extractable
    return extractable(cur,scope,source_id,revision_id,_blocks(cur,scope,source_id,revision_id,actor_id))


def _sent_context(cur,scope,source_id,revision_id):
    """When this revision's words were written: email Date header, else when it was received; and the workspace zone."""
    cur.execute("""SELECT w.time_zone,r.received_at,(SELECT content FROM canonical_blocks b WHERE b.organization_id=r.organization_id
        AND b.source_id=r.source_id AND b.revision_id=r.id AND b.locator='header:date')
        FROM workspaces w JOIN source_revisions r ON r.organization_id=w.organization_id AND r.source_id=%s AND r.id=%s
        WHERE w.organization_id=%s AND w.id=%s""",(source_id,revision_id,*scope))
    zone,received,header = cur.fetchone()
    return dates.time_zone(zone),(header and dates.email_sent_at(header)) or received


def effective(proposal,zone,revision_sent):
    """Resolve the proposal's effective date; a chat message's own timestamp beats the revision's."""
    reference = dates.chat_sent_at(proposal.locator) or revision_sent
    if proposal.effective_phrase:
        result = dates.resolve(proposal.effective_phrase,reference,zone)
        if result.date is not None or proposal.effective_date_hint is None:
            return result,reference
    return dates.explicit(proposal.effective_date_hint),reference


def extract_revision(connection, *, organization_id,workspace_id,source_id,revision_id,actor_id,model,request_active=lambda cur: True):
    """Synthetic internal flow: validate input grants, call approved model, recheck and persist."""
    if not connection.autocommit or connection.info.transaction_status.name != 'IDLE':
        raise ExtractionRejected('Extraction requires a fresh autocommit connection')
    scope = (organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        if not request_active(cur):
            raise ExtractionRejected('Extraction request unavailable')
        blocks = _readable(cur,scope,source_id,revision_id,actor_id)
        digest = sha256((model_input(blocks) if blocks else '[]').encode()).hexdigest()
        key = (*scope,source_id,revision_id,model.model_id,PROMPT_VERSION,digest)
        cur.execute("""SELECT id FROM extraction_runs WHERE organization_id=%s AND workspace_id=%s AND source_id=%s AND revision_id=%s
            AND model_id=%s AND prompt_version=%s AND input_digest=%s""",key)
        existing = cur.fetchone()
        if existing:
            return existing[0]
    # Nothing to read (every message triaged as discussion, question or noise): no model call.
    extracted = extract_with_report(model,blocks) if blocks else ExtractionResult((),0)
    proposals = extracted.proposals
    with connection.transaction(),connection.cursor() as cur:
        if not request_active(cur):
            raise ExtractionRejected('Extraction request unavailable')
        if _readable(cur,scope,source_id,revision_id,actor_id)!=blocks:
            raise EvidenceChanged('Evidence changed; retry extraction')
        run_id = str(uuid4())
        cur.execute("""INSERT INTO extraction_runs (organization_id,workspace_id,source_id,revision_id,model_id,prompt_version,input_digest,id,rejected_items)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",(*key,run_id,extracted.rejected))
        if cur.fetchone() is None:
            cur.execute("""SELECT id FROM extraction_runs WHERE organization_id=%s AND workspace_id=%s AND source_id=%s AND revision_id=%s
                AND model_id=%s AND prompt_version=%s AND input_digest=%s""",key)
            return cur.fetchone()[0]
        zone,revision_sent = _sent_context(cur,scope,source_id,revision_id)
        passages = {b.locator: b.content for b in blocks}
        for proposal in proposals:
            # A re-run (new model, new prompt, relabelled message) does not repeat a proposal still awaiting the owner.
            cur.execute("""SELECT 1 FROM extraction_proposals WHERE organization_id=%s AND workspace_id=%s AND source_id=%s AND revision_id=%s
                AND locator=%s AND quote=%s AND kind=%s AND candidate_id IS NULL""",(*scope,source_id,revision_id,proposal.locator,proposal.quote,proposal.kind))
            if cur.fetchone():
                continue
            when,reference = effective(proposal,zone,revision_sent)
            proposal_id = str(uuid4())
            warnings = list(instruction_like(passages.get(proposal.locator)))
            cur.execute("""INSERT INTO extraction_proposals (organization_id,workspace_id,id,run_id,source_id,revision_id,locator,kind,statement,quote,
                effective_date_hint,typed_value,scope_hint,parameter,effective_phrase,effective_basis,effective_note,effective_reference,warnings)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*scope,proposal_id,run_id,source_id,revision_id,
                proposal.locator,proposal.kind,proposal.statement,proposal.quote,when.date,
                _jsonb(proposal.typed_value),_jsonb(dict(proposal.scope)),proposal.parameter,
                proposal.effective_phrase,when.basis,when.note,reference,warnings))
            change_cases.attach(cur,scope,proposal_id,subject=proposal.parameter,scope_hint=dict(proposal.scope),
                                value=proposal.typed_value,sent_at=reference)
        _keep_drops(cur,scope,run_id,source_id,revision_id,extracted.drops)
        return run_id


def _keep_drops(cur,scope,run_id,source_id,revision_id,drops):
    """Unchecked items go to the owner (ADR-105); one open entry per passage and reading, nothing without either."""
    for drop in drops:
        if drop.locator is None and drop.statement is None:
            continue  # nothing an owner could look at; it stays a count on the run
        cur.execute("""SELECT 1 FROM extraction_drops WHERE organization_id=%s AND workspace_id=%s AND source_id=%s AND revision_id=%s
            AND locator IS NOT DISTINCT FROM %s AND statement IS NOT DISTINCT FROM %s AND decision IS NULL""",
            (*scope,source_id,revision_id,drop.locator,drop.statement))
        if cur.fetchone():
            continue
        cur.execute("""INSERT INTO extraction_drops (organization_id,workspace_id,id,run_id,source_id,revision_id,locator,kind,statement,reason)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(*scope,str(uuid4()),run_id,source_id,revision_id,drop.locator,drop.kind,drop.statement,drop.reason))


def stage_candidate(connection, *, organization_id,workspace_id,proposal_id,owner_id,claim_id,
                    confirmed_statement,valid_from,valid_to=None,replaces_version_id=None,
                    kind=None,typed_value=None):
    """Owner explicitly maps a proposal to a stable claim and dates; independent review follows.

    `kind` defaults to the proposal's extracted kind (a proposed change is staged as a rule);
    `typed_value` is an optional owner-confirmed value used for authority resolution.
    """
    validity = Interval(valid_from,valid_to)
    try:
        typed_value = validate_typed_value(typed_value)
    except InvalidTypedValue as exc:
        raise ExtractionRejected('Invalid typed value') from exc
    if kind is not None and kind not in CANDIDATE_KINDS:
        raise ExtractionRejected('Invalid knowledge kind')
    if not isinstance(confirmed_statement,str) or not confirmed_statement.strip():
        raise ExtractionRejected('Confirmed statement required')
    scope = (organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        _membership(cur,scope,owner_id,owner=True)
        cur.execute("""SELECT source_id,revision_id,locator,quote,candidate_id,kind,typed_value,case_id FROM extraction_proposals
            WHERE organization_id=%s AND workspace_id=%s AND id=%s FOR UPDATE""",(*scope,proposal_id))
        row = cur.fetchone()
        if row is None or row[4] is not None or not evidence_accessible(cur,scope[0],owner_id,[row[:3]]):
            raise ExtractionRejected('Proposal unavailable')
        source_id,revision_id,locator,quote,_,proposed_kind,proposed_value,case_id = row
        if typed_value is None and proposed_value is not None:  # the owner may confirm or override the model's value
            typed_value = validate_typed_value(proposed_value)
        kind = kind or (proposed_kind if proposed_kind in CANDIDATE_KINDS else 'rule')
        cur.execute("""SELECT content FROM canonical_blocks WHERE organization_id=%s AND source_id=%s AND revision_id=%s AND locator=%s FOR SHARE""",(scope[0],source_id,revision_id,locator))
        content = cur.fetchone()
        if content is None or quote not in content[0]:
            raise ExtractionRejected('Evidence changed')
        if replaces_version_id is None:
            # Mapping onto a rule that is already in force changes that rule from this date (M48): the change replaces the
            # version in force then. Without it publishing could only fail, because two versions of one rule can't overlap.
            cur.execute("""SELECT id FROM claim_versions WHERE organization_id=%s AND workspace_id=%s AND claim_id=%s AND retracted_at IS NULL
                AND valid_from<=%s AND (valid_to IS NULL OR valid_to>%s) ORDER BY valid_from DESC LIMIT 1""",
                        (*scope,claim_id,validity.start,validity.start))
            replaces_version_id = (cur.fetchone() or (None,))[0]
        candidate_id = str(uuid4())
        cur.execute("""INSERT INTO candidates (organization_id,workspace_id,id,claim_id,statement,valid_from,valid_to,submitted_by,submitted_at,replaces_version_id,kind,typed_value)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp(),%s,%s,%s)""",(*scope,candidate_id,claim_id,confirmed_statement,
            validity.start,validity.end,owner_id,replaces_version_id,kind,_jsonb(typed_value)))
        cur.execute('INSERT INTO candidate_evidence VALUES (%s,%s,%s,%s,%s,%s)',(*scope,candidate_id,source_id,revision_id,locator))
        cur.execute('UPDATE extraction_proposals SET candidate_id=%s WHERE organization_id=%s AND workspace_id=%s AND id=%s',(candidate_id,*scope,proposal_id))
        change_cases.close_on_staging(cur,scope,case_id,candidate_id,owner_id)
        return candidate_id
