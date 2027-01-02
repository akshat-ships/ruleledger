"""Internal human governance; actors are verified server-side identity references."""

from hashlib import sha256
import json
from uuid import uuid4

from ruleledger.persistence.approval_chains import ChainUnavailable, change_size, chain_gate, progress as chain_progress, routing, start_chain
from ruleledger.persistence.authority import record_conflicts
from ruleledger.persistence.authorization import evidence_accessible
from ruleledger.persistence.catalog import inspect_candidate_conflicts
from ruleledger.persistence.publication import PublicationRejected, _publish_candidate, _review_snapshot
from ruleledger.persistence.review_policy import evaluate as evaluate_policy


def _actor(cur, scope, identity, roles):
    cur.execute('''SELECT p.id FROM identity_bindings i JOIN principals p ON (i.organization_id,i.principal_id)=(p.organization_id,p.id)
        JOIN workspace_memberships m ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
        WHERE i.organization_id=%s AND m.workspace_id=%s AND i.issuer=%s AND i.subject=%s AND i.active AND p.active AND m.active
        AND m.role=ANY(%s) FOR SHARE OF i,p,m''',(*scope,identity.issuer,identity.subject,list(roles)))
    row=cur.fetchone()
    if not row:
        raise PublicationRejected('Review unavailable')
    return row[0]


def _reason(value):
    if not isinstance(value,str) or not value.strip() or len(value)>2000:
        raise PublicationRejected('Decision rationale required')


def _event(cur,scope,candidate_id,actor,reviewer,action,rationale,digest=None):
    cur.execute('''INSERT INTO candidate_review_events (organization_id,workspace_id,candidate_id,id,actor_id,reviewer_id,action,rationale,review_digest)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',(*scope,candidate_id,str(uuid4()),actor,reviewer,action,rationale,digest))


def assign_candidate(connection, *, organization_id,workspace_id,identity,candidate_id,reviewer_id,rationale,wording_only=False):
    _reason(rationale)
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        owner=_actor(cur,scope,identity,('owner',))
        _,evidence,_,_=_review_snapshot(cur,scope,candidate_id,reviewer_id)
        if not evidence_accessible(cur,scope[0],owner,evidence):
            raise PublicationRejected('Review unavailable')
        cur.execute('SELECT 1 FROM publications WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s',(*scope,candidate_id))
        if cur.fetchone():
            raise PublicationRejected('Already published')
        verdict=evaluate_policy(cur,scope,candidate_id=candidate_id,reviewer_id=reviewer_id)
        if not verdict['allowed']:  # route to someone who may approve it
            raise PublicationRejected('Review policy requires a '+verdict['requires'].replace('_',' ')+': '+'; '.join(verdict['reasons']))
        cur.execute('''INSERT INTO candidate_reviews (organization_id,workspace_id,candidate_id,reviewer_id) VALUES (%s,%s,%s,%s)
            ON CONFLICT (organization_id,workspace_id,candidate_id) DO UPDATE SET reviewer_id=EXCLUDED.reviewer_id
            WHERE candidate_reviews.status='pending' RETURNING candidate_id''',(*scope,candidate_id,reviewer_id))
        if not cur.fetchone():
            raise PublicationRejected('Review already closed')
        size=change_size(cur,scope,candidate_id,wording_only=wording_only is True)
        _event(cur,scope,candidate_id,owner,reviewer_id,'assigned',rationale)
        start_chain(cur,scope,candidate_id,verdict.get('risk','normal'),size,declared_by=owner)


def _passages(cur,organization_id,evidence):
    """The evidence text the reviewer must read (access already checked by the review snapshot); immutable, so the digest is stable."""
    from ruleledger.ingestion.structure import citation_label
    out=[]
    for source_id,revision_id,locator in evidence:
        cur.execute('''SELECT b.content,b.section_path,(SELECT value FROM revision_metadata m WHERE (m.organization_id,m.source_id,m.revision_id)=(b.organization_id,b.source_id,b.revision_id)
                AND m.field='title'),b.ocr_confidence FROM canonical_blocks b WHERE b.organization_id=%s AND b.source_id=%s AND b.revision_id=%s AND b.locator=%s''',
                    (organization_id,source_id,revision_id,locator))
        row=cur.fetchone()
        out.append(dict(source_id=source_id,revision_id=revision_id,locator=locator,text=row[0] if row else None,
                        citation=citation_label(tuple(row[1] or ())) if row else None,title=row[2] if row else None,
                        ocr_confidence=row[3] if row else None))
    return out


def _preview(connection,cur,scope,identity,candidate_id):
    actor=_actor(cur,scope,identity,('owner','reviewer'))
    candidate,evidence,_,applicability=_review_snapshot(cur,scope,candidate_id,actor)
    cur.execute('SELECT reviewer_id,status FROM candidate_reviews WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s FOR UPDATE',(*scope,candidate_id))
    if cur.fetchone()!=(actor,'pending'):
        raise PublicationRejected('Review unavailable')
    preview=inspect_candidate_conflicts(connection,organization_id=scope[0],workspace_id=scope[1],candidate_id=candidate_id,reviewer_id=actor)
    preview.update(candidate=candidate,evidence=evidence,applicability=applicability,passages=_passages(cur,scope[0],evidence),
                   policy=evaluate_policy(cur,scope,candidate_id=candidate_id,reviewer_id=actor),
                   chain=chain_progress(cur,scope,candidate_id,timeless=True),routing=routing(cur,scope,candidate_id))
    # People's names come from the directory and may change at any sync; the digest binds what is being decided, so
    # it covers who the approvers are (their IDs), not how they are currently named.
    bound={**preview,'chain':{k:v for k,v in preview['chain'].items() if k!='people'} if preview.get('chain') else None}
    digest=sha256(json.dumps(bound,sort_keys=True,default=str).encode()).hexdigest()
    if preview.get('routing') and preview['routing']['declared_by']:  # a name for display only, outside the digest
        from ruleledger.persistence import people
        who=preview['routing']['declared_by']
        preview['routing']={**preview['routing'],'declared_by_name':people.names(cur,scope[0],scope[1],{who}).get(who,who)}
    return actor,preview,digest


def preview_candidate(connection, *, organization_id,workspace_id,identity,candidate_id):
    with connection.transaction(),connection.cursor() as cur:
        _,preview,digest=_preview(connection,cur,(organization_id,workspace_id),identity,candidate_id)
        return {**preview,'decision_digest':digest}


def decide_candidate(connection, *, organization_id,workspace_id,identity,candidate_id,decision_digest,approve,rationale):
    _reason(rationale)
    if type(approve) is not bool:
        raise PublicationRejected('Explicit decision required')
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor,preview,digest=_preview(connection,cur,scope,identity,candidate_id)
        if digest!=decision_digest:
            raise PublicationRejected('Review changed; inspect again')
        publication=None
        if approve and not preview['policy']['allowed']:
            raise PublicationRejected('Review policy does not allow you to approve this change')
        if approve and (waiting:=chain_gate(cur,scope,candidate_id)):
            raise ChainUnavailable(waiting)
        if approve:
            publication=_publish_candidate(connection,organization_id=scope[0],workspace_id=scope[1],candidate_id=candidate_id,
                                           reviewer_id=actor,reviewed_digest=preview['review_digest'],governed=True)
        action='approved' if approve else 'rejected'
        cur.execute('UPDATE candidate_reviews SET status=%s,publication_id=%s WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s',
                    (action,publication,*scope,candidate_id))
        _event(cur,scope,candidate_id,actor,actor,action,rationale,digest)
        from ruleledger.persistence import proposal_updates
        proposal_updates.change_decided(cur,scope,candidate_id,actor,approve)
        # Conflicts the reviewer saw are closed by this decision, keeping an audit trail.
        record_conflicts(cur,scope,claim_id=preview['candidate'][0],candidate_id=candidate_id,actor=actor,
                         recommendation=preview['recommendation'],decided_rationale=f'{action}: {rationale}')
        return publication


def corroborate_candidate(connection, *, organization_id,workspace_id,identity,candidate_id,decision_digest,version_id,rationale):
    """Attach the candidate's evidence to a current version that states the same rule.

    Allowed only when the reviewed recommendation is `corroborate` and `version_id` is one of
    the overlapping versions of the same claim the reviewer saw. The version's statement,
    validity and approval do not change; the decision and its digest are recorded.
    """
    _reason(rationale)
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor,preview,digest=_preview(connection,cur,scope,identity,candidate_id)
        if digest!=decision_digest:
            raise PublicationRejected('Review changed; inspect again')
        if not preview['policy']['allowed']:
            raise PublicationRejected('Review policy does not allow you to approve this change')
        if waiting:=chain_gate(cur,scope,candidate_id):
            raise ChainUnavailable(waiting)
        recommendation=preview['recommendation']
        current={a['version_id'] for a in recommendation['assessments'] if a['status']=='current'}
        if recommendation['action']!='corroborate' or version_id not in current or version_id not in {o['version_id'] for o in preview['overlaps']}:
            raise PublicationRejected('Corroboration not supported by the review')
        cur.execute("""SELECT 1 FROM claim_versions WHERE organization_id=%s AND workspace_id=%s AND id=%s AND claim_id=%s
            AND retracted_at IS NULL FOR SHARE""",(*scope,version_id,preview['candidate'][0]))
        if cur.fetchone() is None:
            raise PublicationRejected('Version is no longer current')
        cur.executemany("""INSERT INTO version_evidence (organization_id,workspace_id,version_id,source_id,revision_id,locator)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",[(*scope,version_id,*item) for item in preview['evidence']])
        cur.execute("""UPDATE candidate_reviews SET status='corroborated',corroborated_version_id=%s
            WHERE organization_id=%s AND workspace_id=%s AND candidate_id=%s""",(version_id,*scope,candidate_id))
        _event(cur,scope,candidate_id,actor,actor,'corroborated',rationale,digest)
        from ruleledger.persistence.proposal_updates import change_corroborated
        change_corroborated(cur,scope,candidate_id,actor)  # the people who sent it in hear their material backs the rule (M58)
        return version_id


def list_pending(connection, *, organization_id,workspace_id,identity):
    """Only assigned task IDs; statements and questions require separate previews."""
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=_actor(cur,scope,identity,('owner','reviewer'))
        cur.execute('SELECT candidate_id FROM candidate_reviews WHERE organization_id=%s AND workspace_id=%s AND reviewer_id=%s AND status=\'pending\' ORDER BY candidate_id LIMIT 100',(*scope,actor))
        candidates=[row[0] for row in cur.fetchall()]
        cur.execute('SELECT job_id FROM question_reviews WHERE organization_id=%s AND workspace_id=%s AND reviewer_id=%s AND status=\'pending\' ORDER BY job_id LIMIT 100',(*scope,actor))
        return {'candidates':candidates,'questions':[row[0] for row in cur.fetchall()]}


def escalate_question(connection, *, organization_id,workspace_id,identity,job_id,reviewer_id,consent):
    """Requester explicitly selects an authorized reviewer and consents to sharing question text."""
    if consent is not True:
        raise PublicationRejected('Explicit sharing consent required')
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        actor=_actor(cur,scope,identity,('employee','owner','reviewer'))
        cur.execute('''SELECT 1 FROM answer_jobs WHERE organization_id=%s AND workspace_id=%s AND id=%s AND principal_id=%s
            AND issuer=%s AND subject=%s AND status='needs_review' ''',(*scope,job_id,actor,identity.issuer,identity.subject))
        if not cur.fetchone() or reviewer_id==actor:
            raise PublicationRejected('Question unavailable')
        cur.execute('''SELECT 1 FROM workspace_memberships m JOIN principals p ON (m.organization_id,m.principal_id)=(p.organization_id,p.id)
            WHERE m.organization_id=%s AND m.workspace_id=%s AND m.principal_id=%s AND m.active AND p.active AND m.role IN ('owner','reviewer') FOR SHARE OF m,p''',(*scope,reviewer_id))
        if not cur.fetchone():
            raise PublicationRejected('Reviewer unavailable')
        cur.execute('''INSERT INTO question_reviews (organization_id,workspace_id,job_id,reviewer_id,assigned_by)
            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING job_id''',(*scope,job_id,reviewer_id,actor))
        if not cur.fetchone():
            raise PublicationRejected('Question already assigned')
        from ruleledger.persistence.people import names
        # The expert as the asker knows them (M52), for the confirmation; the ID if the directory doesn't know them.
        return {'reviewer_id':reviewer_id,'reviewer_name':names(cur,organization_id,workspace_id,{reviewer_id}).get(reviewer_id)}


def _question(cur,scope,identity,job_id):
    actor=_actor(cur,scope,identity,('owner','reviewer'))
    cur.execute('''SELECT j.question,j.valid_at,j.known_at,j.context FROM question_reviews q JOIN answer_jobs j
        ON (j.organization_id,j.workspace_id,j.id)=(q.organization_id,q.workspace_id,q.job_id)
        JOIN identity_bindings i ON (i.organization_id,i.issuer,i.subject,i.principal_id)=(j.organization_id,j.issuer,j.subject,j.principal_id)
        JOIN principals p ON (p.organization_id,p.id)=(j.organization_id,j.principal_id)
        JOIN workspace_memberships m ON (m.organization_id,m.workspace_id,m.principal_id)=(j.organization_id,j.workspace_id,j.principal_id)
        WHERE q.organization_id=%s AND q.workspace_id=%s AND q.job_id=%s AND q.reviewer_id=%s AND q.status='pending'
        AND i.active AND p.active AND m.active AND j.status='needs_review' FOR UPDATE OF q''',(*scope,job_id,actor))
    row=cur.fetchone()
    if not row:
        raise PublicationRejected('Question unavailable')
    return row


def preview_question(connection, *, organization_id,workspace_id,identity,job_id):
    with connection.transaction(),connection.cursor() as cur:
        return dict(zip(('question','valid_at','known_at','context'),_question(cur,(organization_id,workspace_id),identity,job_id)))


def close_question(connection, *, organization_id,workspace_id,identity,job_id,resolved,rationale):
    """Record triage outcome only; no unverified answer or publication is delivered."""
    _reason(rationale)
    if type(resolved) is not bool:
        raise PublicationRejected('Explicit decision required')
    scope=(organization_id,workspace_id)
    with connection.transaction(),connection.cursor() as cur:
        _question(cur,scope,identity,job_id)
        cur.execute('UPDATE question_reviews SET status=%s,resolution=%s,resolved_at=clock_timestamp() WHERE organization_id=%s AND workspace_id=%s AND job_id=%s',
                    ('resolved' if resolved else 'dismissed',rationale,*scope,job_id))
