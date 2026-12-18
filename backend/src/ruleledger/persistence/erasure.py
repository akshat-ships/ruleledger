"""Erasure and retention: remove a source and everything derived from it, erase a person's own data, and
apply time-based retention. Run by an administrator (`ruleledger.admin`) on the owner connection.

This is the one governed exception to "originals are never deleted": erasure that the customer, as data
fiduciary, instructs under the DPDP Act. It removes content, never the record that something existed:
- **content is removed**: original files (database and object store), parsed text and headings, metadata,
  extraction proposals and quotes, message sorting, edit drafts, candidate and rule statements, embeddings,
  stored answers and calculation results that relied on the removed rules, findings and conflict reasons;
- **rules that cited it are retired**: their versions are closed in transaction time and their statements
  redacted, and read grants on the purged revisions are revoked, so no path can show them (every read
  requires all of a rule's evidence to be readable);
- **a tombstone remains**: who requested it, who approved it (a different person), why, when, how much was
  removed, and the content digests already on record. Audit logs are processing logs and are kept (they
  must be retained for at least a year under the DPDP Rules); they never contained source text.

Postgres keeps old row versions until vacuum and backups until they expire; deletion is complete when
both have run (see docs/operations/DATA_RETENTION.md).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from uuid import uuid4

from ruleledger.persistence.audit import record
from ruleledger.persistence.embedding_index import EMBEDDING_LOCK_EXCLUSIVE

REMOVED = '[removed]'
REMOVED_JSON = json.dumps({'removed': True})
TEAMS_REPLY_DAYS = 30


class ErasureRejected(ValueError):
    pass


def _owners(cur, organization_id, requested_by, approved_by):
    """Two different active workspace owners: erasure cannot be undone."""
    if requested_by == approved_by:
        raise ErasureRejected('Erasure needs a second person to approve it')
    for person in (requested_by, approved_by):
        if not cur.execute('''SELECT 1 FROM workspace_memberships m JOIN principals p ON (p.organization_id,p.id)=(m.organization_id,m.principal_id)
                WHERE m.organization_id=%s AND m.principal_id=%s AND m.role='owner' AND m.active AND p.active LIMIT 1''',
                           (organization_id, person)).fetchone():
            raise ErasureRejected('Requester and approver must both be active owners')


def _count(cur):
    return cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0


def _purge_answers(cur, organization_id, where, params):
    cur.execute(f'''UPDATE answer_jobs SET status='purged',result=NULL,manifest=NULL,not_covered=NULL,lease_token=NULL,lease_until=NULL
        WHERE organization_id=%s AND status<>'purged' AND ({where})''', (organization_id, *params))
    return _count(cur)


def purge_source(connection, *, organization_id, source_id, requested_by, approved_by, reason, revision_ids=None, reference=None):
    """Remove one source (all revisions, or the given ones) and everything derived from it."""
    if not isinstance(reason, str) or not reason.strip():
        raise ErasureRejected('A reason is required')
    with connection.transaction(), connection.cursor() as cur:
        # Wait for any embedding write in flight, and hold new ones until this commits (embedding_index).
        cur.execute(EMBEDDING_LOCK_EXCLUSIVE, (organization_id,))
        _owners(cur, organization_id, requested_by, approved_by)
        known = {r[0]: r[1] for r in cur.execute('SELECT id,content_sha256 FROM source_revisions WHERE organization_id=%s AND source_id=%s FOR UPDATE',
                                                 (organization_id, source_id)).fetchall()}
        revisions = sorted(known) if revision_ids is None else sorted(set(revision_ids))
        if not revisions or any(r not in known for r in revisions):
            raise ErasureRejected('No such source or revision')
        return _purge(cur, organization_id, source_id, revisions, known, requested_by, approved_by, reason.strip(), reference)


def _purge(cur, organization_id, source_id, revisions, known, requested_by, approved_by, reason, reference, keep_origin=False):
    """Remove the given revisions of one source and everything derived from them; leave a tombstone. In the caller's
    transaction, which must already hold the embedding lock. Retention keeps the origin: the item still exists at the
    provider, and its connector must still recognise it (a removed revision seen again stays removed)."""
    purge_id, counts = str(uuid4()), {}
    scope = (organization_id, source_id, revisions)
    versions = [r for r in cur.execute('''SELECT DISTINCT workspace_id,version_id FROM version_evidence
        WHERE organization_id=%s AND source_id=%s AND revision_id=ANY(%s)''', scope).fetchall()]
    version_ids = [v for _, v in versions]
    uploads = [r[0] for r in cur.execute('SELECT upload_id FROM quarantine_releases WHERE organization_id=%s AND source_id=%s AND revision_id=ANY(%s)',
                                         scope).fetchall()]
    objects = cur.execute('''SELECT object_bucket,object_key,object_version FROM revision_payloads WHERE organization_id=%s AND source_id=%s
            AND revision_id=ANY(%s) AND object_key IS NOT NULL
        UNION SELECT object_bucket,object_key,object_version FROM quarantined_uploads WHERE organization_id=%s AND id=ANY(%s) AND object_key IS NOT NULL''',
                          (*scope, organization_id, uploads)).fetchall()
    
    # The original and what was read from it.
    cur.execute('''UPDATE revision_payloads SET payload=NULL,object_bucket=NULL,object_key=NULL,object_version=NULL,object_size=NULL,purged_at=clock_timestamp()
        WHERE organization_id=%s AND source_id=%s AND revision_id=ANY(%s) AND purged_at IS NULL''', scope)
    counts['originals'] = _count(cur)
    cur.execute('''UPDATE canonical_blocks SET content=%s,section_path='{}' WHERE organization_id=%s AND source_id=%s AND revision_id=ANY(%s)''',
                (REMOVED, *scope))
    counts['passages'] = _count(cur)
    cur.execute('DELETE FROM revision_metadata WHERE organization_id=%s AND source_id=%s AND revision_id=ANY(%s)', scope)
    counts['metadata'] = _count(cur)
    cur.execute('UPDATE extraction_proposals SET statement=%s,quote=%s WHERE organization_id=%s AND source_id=%s AND revision_id=ANY(%s)',
                (REMOVED, REMOVED, *scope))
    counts['proposals'] = _count(cur)
    cur.execute('''UPDATE message_triage SET reason='',question=NULL WHERE organization_id=%s AND source_id=%s AND revision_id=ANY(%s)''', scope)
    counts['message_labels'] = _count(cur)
    cur.execute('''UPDATE source_version_proposals SET reason=%s WHERE organization_id=%s
        AND ((newer_source_id=%s AND newer_revision_id=ANY(%s)) OR (older_source_id=%s AND older_revision_id=ANY(%s)))''',
                (REMOVED, organization_id, source_id, revisions, source_id, revisions))
    cur.execute('''UPDATE revision_access_grants SET revoked_at=clock_timestamp() WHERE organization_id=%s AND source_id=%s
        AND revision_id=ANY(%s) AND revoked_at IS NULL''', scope)
    counts['grants_revoked'] = _count(cur)
    
    # Candidates and rules that relied on it.
    cur.execute('''UPDATE candidates c SET statement=%s,typed_value=NULL WHERE c.organization_id=%s AND EXISTS (
        SELECT 1 FROM candidate_evidence e WHERE (e.organization_id,e.workspace_id,e.candidate_id)=(c.organization_id,c.workspace_id,c.id)
          AND e.source_id=%s AND e.revision_id=ANY(%s))''', (REMOVED, *scope))
    counts['candidates'] = _count(cur)
    cur.execute('''UPDATE claim_versions SET statement=%s,typed_value=NULL,purged_at=clock_timestamp(),
            retracted_at=CASE WHEN retracted_at IS NULL THEN greatest(clock_timestamp(),recorded_at+interval '1 microsecond') ELSE retracted_at END
        WHERE organization_id=%s AND id=ANY(%s) AND purged_at IS NULL''', (REMOVED, organization_id, version_ids))
    counts['rule_versions'] = _count(cur)
    cur.execute('DELETE FROM claim_embeddings WHERE organization_id=%s AND version_id=ANY(%s)', (organization_id, version_ids))
    counts['embeddings'] = _count(cur)
    counts['answers'] = _purge_answers(cur, organization_id, '''EXISTS (SELECT 1 FROM jsonb_path_query(coalesce(result,'{}'),'$.**.version_id') v
            WHERE v #>> '{}' = ANY(%s)) OR EXISTS (SELECT 1 FROM jsonb_path_query(coalesce(manifest,'[]'),'$.**.version_id') v WHERE v #>> '{}' = ANY(%s))
            OR EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(manifest,'[]')) m JOIN claim_versions cv ON cv.organization_id=answer_jobs.organization_id
                AND cv.claim_id=m->>'claim_id' AND cv.id=ANY(%s))''', (version_ids, version_ids, version_ids))
    cur.execute('UPDATE capability_calculations SET outcome=%s::jsonb WHERE organization_id=%s AND version_ids && %s',
                (REMOVED_JSON, organization_id, version_ids))
    counts['calculations'] = _count(cur)
    cur.execute('''UPDATE knowledge_findings SET reason=%s,rationale=CASE WHEN rationale IS NULL THEN NULL ELSE %s END
        WHERE organization_id=%s AND (version_id=ANY(%s) OR other_version_id=ANY(%s))''', (REMOVED, REMOVED, organization_id, version_ids, version_ids))
    cur.execute('''UPDATE knowledge_conflicts SET reason=%s,rationale=CASE WHEN rationale IS NULL THEN NULL ELSE %s END
        WHERE organization_id=%s AND version_id=ANY(%s)''', (REMOVED, REMOVED, organization_id, version_ids))
    cur.execute('''UPDATE document_edit_drafts d SET original_text=%s,proposed_text=%s,summary='',problems='[]'::jsonb WHERE d.organization_id=%s AND (
            (d.source_id=%s AND d.revision_id=ANY(%s))
            OR d.publication_id IN (SELECT publication_id FROM claim_versions WHERE organization_id=%s AND id=ANY(%s)))''',
                (REMOVED, REMOVED, organization_id, source_id, revisions, organization_id, version_ids))
    counts['edit_drafts'] = _count(cur)
    
    # The upload it came from, and an expert's submission that became it.
    cur.execute('''UPDATE quarantined_uploads SET payload=NULL,object_bucket=NULL,object_key=NULL,object_version=NULL,object_size=NULL,
        purged_at=clock_timestamp() WHERE organization_id=%s AND id=ANY(%s) AND purged_at IS NULL''', (organization_id, uploads))
    counts['uploads'] = _count(cur)
    cur.execute('DELETE FROM upload_parts WHERE organization_id=%s AND upload_id=ANY(%s)', (organization_id, uploads))
    cur.execute('UPDATE knowledge_submissions SET payload=%s::jsonb,title=%s WHERE organization_id=%s AND upload_id=ANY(%s)',
                (REMOVED_JSON, REMOVED, organization_id, uploads))
    counts['submissions'] = _count(cur)
    if not keep_origin and not cur.execute('SELECT 1 FROM revision_payloads WHERE organization_id=%s AND source_id=%s AND purged_at IS NULL LIMIT 1',
                                           (organization_id, source_id)).fetchone():
        cur.execute('UPDATE source_resources SET origin_uri=%s WHERE organization_id=%s AND id=%s', (f'purged:{purge_id}', organization_id, source_id))
    
    for bucket, key, version in objects:
        cur.execute('INSERT INTO purged_objects (organization_id,purge_id,bucket,object_key,object_version) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                    (organization_id, purge_id, bucket, key, version))
    counts['objects_to_delete'] = len(objects)
    cur.execute('''INSERT INTO source_purges (organization_id,id,source_id,revision_ids,content_digests,requested_by,approved_by,reason,reference,counts)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', (organization_id, purge_id, source_id, revisions, [known[r] for r in revisions],
                                                         requested_by, approved_by, reason.strip(), reference, json.dumps(counts)))
    workspaces = {w for w, _ in versions} | {r[0] for r in cur.execute('SELECT workspace_id FROM workspace_sources WHERE organization_id=%s AND source_id=%s',
                                                                       (organization_id, source_id)).fetchall()}
    for workspace in sorted(workspaces):
        record(cur, (organization_id, workspace), actor=requested_by, action='source_purged', subject_type='source', subject_id=source_id,
               purge_id=purge_id, approved_by=approved_by, revisions=len(revisions), rule_versions=counts['rule_versions'])
    return {'purge_id': purge_id, 'counts': counts}


def delete_objects(connection, *, organization_id, deleter, limit=100):
    """Delete object-store versions recorded by purges; safe to re-run until none are left."""
    rows = connection.execute('''SELECT bucket,object_key,object_version FROM purged_objects WHERE organization_id=%s AND deleted_at IS NULL
        ORDER BY attempts,bucket,object_key LIMIT %s''', (organization_id, limit)).fetchall()
    done = failed = 0
    for bucket, key, version in rows:
        try:
            deleter.delete_version(bucket=bucket, key=key, version=version)
        except Exception:
            connection.execute('UPDATE purged_objects SET attempts=attempts+1 WHERE organization_id=%s AND bucket=%s AND object_key=%s AND object_version=%s',
                               (organization_id, bucket, key, version))
            failed += 1
            continue
        connection.execute('''UPDATE purged_objects SET deleted_at=clock_timestamp() WHERE organization_id=%s AND bucket=%s AND object_key=%s
            AND object_version=%s''', (organization_id, bucket, key, version))
        done += 1
    return {'deleted': done, 'failed': failed}


def erase_person(connection, *, organization_id, principal_id, requested_by, approved_by, reason, reference=None):
    """Erase what a person said and their contact and profile details; keep the minimal record that they acted."""
    if not isinstance(reason, str) or not reason.strip():
        raise ErasureRejected('A reason is required')
    with connection.transaction(), connection.cursor() as cur:
        _owners(cur, organization_id, requested_by, approved_by)
        if not cur.execute('SELECT 1 FROM principals WHERE organization_id=%s AND id=%s FOR UPDATE', (organization_id, principal_id)).fetchone():
            raise ErasureRejected('No such person')
        if principal_id in (requested_by, approved_by):
            raise ErasureRejected('Another owner must erase an owner')
        counts = {}
        jobs = [r[0] for r in cur.execute('SELECT id FROM answer_jobs WHERE organization_id=%s AND principal_id=%s', (organization_id, principal_id)).fetchall()]
        cur.execute('''UPDATE answer_jobs SET question=%s,context='{}'::jsonb,status='purged',result=NULL,manifest=NULL,not_covered=NULL,
            lease_token=NULL,lease_until=NULL WHERE organization_id=%s AND principal_id=%s''', (REMOVED, organization_id, principal_id))
        counts['questions'] = _count(cur)
        cur.execute('DELETE FROM answer_feedback WHERE organization_id=%s AND job_id=ANY(%s)', (organization_id, jobs))
        cur.execute('DELETE FROM teams_replies WHERE organization_id=%s AND job_id=ANY(%s)', (organization_id, jobs))
        cur.execute('UPDATE question_reviews SET resolution=CASE WHEN resolution IS NULL THEN NULL ELSE %s END WHERE organization_id=%s AND job_id=ANY(%s)',
                    (REMOVED, organization_id, jobs))
        cur.execute('''UPDATE knowledge_submissions SET payload=%s::jsonb,title=%s WHERE organization_id=%s AND author_id=%s''',
                    (REMOVED_JSON, REMOVED, organization_id, principal_id))
        counts['submissions'] = _count(cur)
        # What they wrote may already be a released source; those are listed for a separate source purge decision.
        counts['released_sources_to_review'] = [r[0] for r in cur.execute('''SELECT DISTINCT r.source_id FROM knowledge_submissions s
            JOIN quarantine_releases r ON (r.organization_id,r.upload_id)=(s.organization_id,s.upload_id) WHERE s.organization_id=%s AND s.author_id=%s''',
                                                                         (organization_id, principal_id)).fetchall()]
        cur.execute('UPDATE capability_calculations SET inputs=%s::jsonb,outcome=%s::jsonb WHERE organization_id=%s AND principal_id=%s',
                    (REMOVED_JSON, REMOVED_JSON, organization_id, principal_id))
        counts['calculations'] = _count(cur)
        cur.execute('DELETE FROM principal_contacts WHERE organization_id=%s AND principal_id=%s', (organization_id, principal_id))
        counts['contacts'] = _count(cur)
        cur.execute('UPDATE change_subscriptions SET active=false WHERE organization_id=%s AND principal_id=%s', (organization_id, principal_id))
        users = [r[0] for r in cur.execute('''UPDATE scim_users SET user_name='erased-'||id,external_id=NULL,display_name=NULL,given_name=NULL,family_name=NULL,
            email=NULL,department=NULL,job_title=NULL,manager_user_id=NULL,active=false,deleted_at=coalesce(deleted_at,clock_timestamp()),version=version+1,updated_at=clock_timestamp()
            WHERE organization_id=%s AND principal_id=%s RETURNING id''', (organization_id, principal_id)).fetchall()]
        cur.execute('DELETE FROM scim_group_members WHERE organization_id=%s AND user_id=ANY(%s)', (organization_id, users))
        cur.execute("UPDATE identity_audit SET details=details-'user_name' WHERE organization_id=%s AND subject_id=ANY(%s)", (organization_id, users))
        cur.execute('UPDATE identity_bindings SET active=false WHERE organization_id=%s AND principal_id=%s', (organization_id, principal_id))
        cur.execute('UPDATE workspace_memberships SET active=false WHERE organization_id=%s AND principal_id=%s', (organization_id, principal_id))
        cur.execute('UPDATE principals SET active=false WHERE organization_id=%s AND id=%s', (organization_id, principal_id))
        erasure_id = str(uuid4())
        cur.execute('''INSERT INTO person_erasures (organization_id,id,principal_id,requested_by,approved_by,reason,reference,counts)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', (organization_id, erasure_id, principal_id, requested_by, approved_by, reason.strip(), reference,
                                                         json.dumps(counts)))
        cur.execute('''INSERT INTO identity_audit (organization_id,id,actor,action,subject_type,subject_id,details) VALUES (%s,%s,%s,'person_erased','principal',%s,%s::jsonb)''',
                    (organization_id, str(uuid4()), requested_by, principal_id, json.dumps({'erasure_id': erasure_id, 'approved_by': approved_by})))
        return {'erasure_id': erasure_id, 'counts': counts}


def set_retention(connection, *, organization_id, answer_days, notification_days, rejected_upload_days, actor):
    with connection.transaction():
        connection.execute('''INSERT INTO retention_policies (organization_id,answer_days,notification_days,rejected_upload_days,set_by) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (organization_id) DO UPDATE SET answer_days=EXCLUDED.answer_days,notification_days=EXCLUDED.notification_days,
            rejected_upload_days=EXCLUDED.rejected_upload_days,set_by=EXCLUDED.set_by,set_at=clock_timestamp()''',
                           (organization_id, answer_days, notification_days, rejected_upload_days, actor))
        connection.execute('''INSERT INTO identity_audit (organization_id,id,actor,action,subject_type,subject_id,details) VALUES (%s,%s,%s,'retention_set','organization',%s,%s::jsonb)''',
                           (organization_id, str(uuid4()), actor, organization_id,
                            json.dumps({'answer_days': answer_days, 'notification_days': notification_days, 'rejected_upload_days': rejected_upload_days})))


def apply_retention(connection, *, organization_id, now=None):
    """Remove content past its retention period. Audit logs and tombstones are never removed here."""
    now = now or datetime.now(UTC)
    with connection.transaction(), connection.cursor() as cur:
        policy = cur.execute('SELECT answer_days,notification_days,rejected_upload_days FROM retention_policies WHERE organization_id=%s',
                             (organization_id,)).fetchone()
        unused = _apply_source_rules(cur, organization_id, now)
        if policy is None:
            return {'policy': None, 'unused_source_items': unused}
        answers, notices, uploads = (now - timedelta(days=d) for d in policy)
        counts = {'unused_source_items': unused}
        jobs = [r[0] for r in cur.execute('''SELECT id FROM answer_jobs WHERE organization_id=%s AND created_at<%s AND status IN ('answered','needs_review','failed')''',
                                          (organization_id, answers)).fetchall()]
        cur.execute('''UPDATE answer_jobs SET question=%s,context='{}'::jsonb,status='purged',result=NULL,manifest=NULL,not_covered=NULL
            WHERE organization_id=%s AND id=ANY(%s)''', (REMOVED, organization_id, jobs))
        counts['answers'] = _count(cur)
        cur.execute('DELETE FROM answer_feedback WHERE organization_id=%s AND job_id=ANY(%s)', (organization_id, jobs))
        cur.execute("DELETE FROM teams_replies WHERE organization_id=%s AND status<>'pending' AND settled_at<%s",
                    (organization_id, now - timedelta(days=TEAMS_REPLY_DAYS)))
        cur.execute("DELETE FROM teams_replies WHERE organization_id=%s AND job_id=ANY(%s)", (organization_id, jobs))
        cur.execute("DELETE FROM notifications WHERE organization_id=%s AND created_at<%s AND status<>'pending'", (organization_id, notices))
        counts['notifications'] = _count(cur)
        # Uploads that never became a source because screening blocked them or the reviewer rejected them.
        stale = cur.execute('''SELECT u.id,u.object_bucket,u.object_key,u.object_version FROM quarantined_uploads u
            WHERE u.organization_id=%s AND u.purged_at IS NULL AND u.submitted_at<%s
              AND NOT EXISTS (SELECT 1 FROM quarantine_releases r WHERE (r.organization_id,r.upload_id)=(u.organization_id,u.id))
              AND (EXISTS (SELECT 1 FROM quarantine_scan_receipts s WHERE (s.organization_id,s.workspace_id,s.upload_id)=(u.organization_id,u.workspace_id,u.id)
                       AND s.verdict='blocked')
                OR EXISTS (SELECT 1 FROM quarantine_review_decisions d WHERE (d.organization_id,d.workspace_id,d.upload_id)=(u.organization_id,u.workspace_id,u.id)
                       AND NOT d.approved))''', (organization_id, uploads)).fetchall()
        purge_id = f'retention-{now.date().isoformat()}'
        for _, bucket, key, version in stale:
            if key:
                cur.execute('INSERT INTO purged_objects (organization_id,purge_id,bucket,object_key,object_version) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                            (organization_id, purge_id, bucket, key, version))
        cur.execute('''UPDATE quarantined_uploads SET payload=NULL,object_bucket=NULL,object_key=NULL,object_version=NULL,object_size=NULL,
            purged_at=clock_timestamp() WHERE organization_id=%s AND id=ANY(%s)''', (organization_id, [s[0] for s in stale]))
        counts['rejected_uploads'] = _count(cur)
        cur.execute('DELETE FROM upload_parts WHERE organization_id=%s AND upload_id=ANY(%s)', (organization_id, [s[0] for s in stale]))
        return {'policy': dict(zip(('answer_days', 'notification_days', 'rejected_upload_days'), policy)), 'counts': counts}


SOURCE_RETENTION_BATCH = 500  # revisions per run; the rest go on the next daily run


def _rule_sources(cur, organization_id, kind, target_id):
    """Every source that came in through one connection or forwarding address, attachments included."""
    if kind == 'connection':
        cur.execute('''SELECT source_id FROM connector_resources WHERE organization_id=%s AND connection_id=%s
            UNION SELECT source_id FROM connector_attachments WHERE organization_id=%s AND connection_id=%s''',
                    (organization_id, target_id, organization_id, target_id))
    else:
        # A forwarded email is manual:email-<hash>; its attachments are the same id with -a<n> (ADR-100).
        cur.execute('''SELECT l.source_id FROM inbound_email_log l WHERE l.organization_id=%s AND l.address_id=%s AND l.source_id IS NOT NULL
            UNION SELECT w.source_id FROM workspace_sources w JOIN inbound_email_log l ON l.organization_id=w.organization_id
                AND l.address_id=%s AND l.source_id IS NOT NULL AND w.source_id LIKE l.source_id || '-a%%'
            WHERE w.organization_id=%s''', (organization_id, target_id, target_id, organization_id))
    return [row[0] for row in cur.fetchall()]


def unused_revisions(cur, organization_id, source_ids, before, limit=SOURCE_RETENTION_BATCH):
    """Revisions received before `before`, not yet removed, that nothing relies on: no rule version (current or past)
    cites them, no proposed change uses them, and no possible rule from them is waiting for the owner."""
    cur.execute('''SELECT r.source_id,r.id,r.content_sha256 FROM source_revisions r
        JOIN revision_payloads p ON (p.organization_id,p.source_id,p.revision_id)=(r.organization_id,r.source_id,r.id) AND p.purged_at IS NULL
        WHERE r.organization_id=%s AND r.source_id=ANY(%s) AND r.received_at<%s
          AND NOT EXISTS (SELECT 1 FROM version_evidence e WHERE (e.organization_id,e.source_id,e.revision_id)=(r.organization_id,r.source_id,r.id))
          AND NOT EXISTS (SELECT 1 FROM candidate_evidence e WHERE (e.organization_id,e.source_id,e.revision_id)=(r.organization_id,r.source_id,r.id))
          AND NOT EXISTS (SELECT 1 FROM extraction_proposals x WHERE (x.organization_id,x.source_id,x.revision_id)=(r.organization_id,r.source_id,r.id)
                          AND x.candidate_id IS NULL)
        ORDER BY r.received_at,r.source_id,r.id LIMIT %s''', (organization_id, source_ids, before, limit))
    return cur.fetchall()


def _apply_source_rules(cur, organization_id, now):
    """Remove what came in through a source with a rule and never became part of a rule. Returns revisions removed."""
    rules = cur.execute('''SELECT kind,target_id,unused_days,set_by FROM source_retention_rules WHERE organization_id=%s
        AND unused_days IS NOT NULL ORDER BY kind,target_id''', (organization_id,)).fetchall()
    removed, budget = 0, SOURCE_RETENTION_BATCH
    locked = False
    for kind, target_id, days, set_by in rules:
        if budget <= 0:
            break
        sources = _rule_sources(cur, organization_id, kind, target_id)
        if not sources:
            continue
        found = unused_revisions(cur, organization_id, sources, now - timedelta(days=days), budget)
        if not found:
            continue
        if not locked:  # as purge_source: wait for embedding writes in flight and hold new ones until this commits
            cur.execute(EMBEDDING_LOCK_EXCLUSIVE, (organization_id,))
            locked = True
        by_source = {}
        for source_id, revision_id, digest in found:
            by_source.setdefault(source_id, {})[revision_id] = digest
        for source_id, known in sorted(by_source.items()):
            # The administrator who set the rule asked for it; the rule itself is the approval, named in the tombstone.
            _purge(cur, organization_id, source_id, sorted(known), known, set_by, f'retention:{kind}:{target_id}'[:200],
                   f'Retention: not part of any rule after {days} days', None, keep_origin=True)
            removed += len(known)
        budget -= len(found)
    return removed
