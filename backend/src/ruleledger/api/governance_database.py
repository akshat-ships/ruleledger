"""Opt-in trusted governance service role; application enforces human identity and evidence."""

from contextlib import contextmanager
import psycopg


# Exact writable columns. Lock-only grants cannot change rows due to RLS WITH CHECK(false).
INSERT={
    # ADR-105: an owner turning an unchecked item into a proposal (quote = the passage itself).
    'extraction_proposals':('organization_id','workspace_id','id','run_id','source_id','revision_id','locator','kind','statement','quote','warnings'),
    'connector_onboarding_requests':('organization_id','workspace_id','id','collection_id','requested_by','provider','label'),
    'connector_admin_reviews':('organization_id','workspace_id','request_id','reviewed_by','approved'),
    'claims':('organization_id','workspace_id','id','applicability'),
    'knowledge_topics':('organization_id','workspace_id','id','label','normalized_label','approved_by'),
    'claim_catalog':('organization_id','workspace_id','claim_id','topic_id','label','normalized_label','scope_key','approved_by'),
    'candidates':('organization_id','workspace_id','id','claim_id','statement','valid_from','valid_to','submitted_by','submitted_at','replaces_version_id','kind','typed_value'),
    'candidate_evidence':('organization_id','workspace_id','candidate_id','source_id','revision_id','locator'),
    'candidate_reviews':('organization_id','workspace_id','candidate_id','reviewer_id'),
    'candidate_review_events':('organization_id','workspace_id','candidate_id','id','actor_id','reviewer_id','action','rationale','review_digest'),
    'publications':('organization_id','workspace_id','id','candidate_id','approved_by','recorded_at','review_digest'),
    'claim_versions':('organization_id','workspace_id','id','claim_id','publication_id','statement','valid_from','valid_to','recorded_at','predecessor_version_id','kind','typed_value'),
    'version_evidence':('organization_id','workspace_id','version_id','source_id','revision_id','locator'),
    'question_reviews':('organization_id','workspace_id','job_id','reviewer_id','assigned_by'),
    'quarantined_uploads':('organization_id','workspace_id','id','submitted_by','request_key','title','media_type','payload','content_sha256','object_bucket','object_key','object_version','object_size'),
    'upload_reservations':('organization_id','workspace_id','id','submitted_by','request_key','title','media_type','content_sha256','size_bytes','bucket','transport'),
    'upload_parts':('organization_id','workspace_id','upload_id','part_index','content_sha256','payload'),
    'quarantine_reviews':('organization_id','workspace_id','upload_id','receipt_id','assigned_by','reviewer_id'),
    'quarantine_review_decisions':('organization_id','workspace_id','upload_id','receipt_id','approved','rationale','reviewed_original'),
    'screening_jobs':('organization_id','workspace_id','upload_id'),
    'source_authority':('organization_id','workspace_id','source_id','rank','rationale','approved_by','status'),
    'workspace_capabilities':('organization_id','workspace_id','capability','enabled_by'),
    'capability_bindings':('organization_id','workspace_id','capability','parameter','topic_id','normalized_label','bound_by'),
    'capability_calculations':('organization_id','workspace_id','id','capability','calculator','principal_id','inputs','outcome',
        'version_ids','valid_at','known_at'),
    'topic_policies':('organization_id','workspace_id','topic_id','risk','rationale','set_by'),
    'topic_owners':('organization_id','workspace_id','topic_id','scope_key','principal_id','granted_by'),
    'entities':('organization_id','workspace_id','id','kind','canonical_name','created_by'),
    'entity_aliases':('organization_id','workspace_id','entity_id','kind','alias','normalized','added_by'),
    'governance_audit':('organization_id','workspace_id','id','actor_id','action','subject_type','subject_id','details'),
    'source_audiences':('organization_id','workspace_id','source_id','audience','set_by','reason'),
    'inbound_addresses':('organization_id','workspace_id','id','local_part','label','allowed_domains','audience','created_by'),
    # Owners narrow a mailbox connection to named sender domains (M41); updated in place, never deleted.
    'connection_sender_filters':('organization_id','workspace_id','request_id','domains','set_by'),
    'value_baselines':('organization_id','workspace_id','metric','before_value','before_basis','measured_on','now_value','now_measured_on','set_by'),
    # Meetings the Teams app was added to (M45): the endpoint records the install and the end; the worker reads transcripts.
    'teams_meetings':('organization_id','workspace_id','chat_id','meeting_id','service_url','installed_by'),
    'review_targets':('organization_id','workspace_id','high_risk_days','normal_days','set_by'),
    'message_triage':('organization_id','workspace_id','source_id','revision_id','unit','locators','label','reason','method','decided_by','prompt_version'),
    'change_subscriptions':('organization_id','workspace_id','principal_id','topic_id','active'),
    'knowledge_submissions':('organization_id','workspace_id','id','kind','job_id','author_id','title','payload'),
    'principal_contacts':('organization_id','principal_id','channel','address','set_by'),
    'notification_preferences':('organization_id','workspace_id','principal_id','mode','channel'),
    'change_acknowledgements':('organization_id','workspace_id','publication_id','principal_id'),
    'knowledge_conflicts':('organization_id','workspace_id','id','claim_id','candidate_id','version_id','kind','authoritative','reason','opened_by'),
    'approval_chains':('organization_id','workspace_id','id','risk','name','created_by','applies_to'),
    'candidate_routing':('organization_id','workspace_id','candidate_id','change_size','declared_by','chain_id','routed'),
    'approval_chain_steps':('organization_id','workspace_id','chain_id','name','position','required','deadline_days','escalate_to','external','share_evidence','members_from'),
    # Who an organisation-following step names for one change, fixed when its chain starts (M38).
    'candidate_step_members':('organization_id','workspace_id','candidate_id','step_name','principal_id','resolved_from'),
    'approval_chain_members':('organization_id','workspace_id','chain_id','step_name','principal_id'),
    'candidate_chains':('organization_id','workspace_id','candidate_id','chain_id'),
    'candidate_approval_votes':('organization_id','workspace_id','candidate_id','principal_id','step_name','approve','on_behalf_of','rationale','review_digest','via'),
    'candidate_approval_delegations':('organization_id','workspace_id','candidate_id','step_name','principal_id','delegate_id','rationale'),
    # Client approvers are principals without sign-in or membership (M10d); the id is generated, active defaults to true.
    'principals':('organization_id','id'),
    'external_approvers':('organization_id','workspace_id','principal_id','display_name','company','email','added_by'),
    'approval_links':('organization_id','workspace_id','token_sha256','candidate_id','step_name','principal_id','issued_by','expires_at'),
    # Written with the decision that caused it (M53); the worker sends it, the person marks it seen.
    'proposal_updates':('organization_id','workspace_id','id','principal_id','event','subject_type','subject_id','actor_id','actor_name'),
}
UPDATE={name:('organization_id',) for name in ('identity_bindings','principals','workspace_memberships',
    'claims','candidates','candidate_evidence','version_evidence','canonical_blocks','knowledge_topics')}
UPDATE.update(inbound_addresses=('disabled_at','disabled_by'),
              connection_sender_filters=('domains','set_by','set_at'),
              value_baselines=('before_value','before_basis','measured_on','now_value','now_measured_on','set_by','set_at'),
              teams_meetings=('status','ended_at','title','next_try_at'),
              source_audiences=('audience','set_by','set_at','reason'),
              revision_access_grants=('organization_id','revoked_at'),  # disconnecting withdraws access to that connection's evidence (M16)
              connector_connections=('status','generation','paused_at','paused_by'),
              extraction_proposals=('candidate_id',),extraction_drops=('decision','decided_by','decided_at','proposal_id'),change_cases=('status','candidate_id','staged_at'),approval_chains=('retired_at',),candidate_chains=('status','closed_at'),connector_schedules=('next_sync_at','next_refresh_at'),connector_resources=('refresh_requested_at',),external_approvers=('active',),approval_links=('used_at','revoked_at'),candidate_reviews=('reviewer_id','status','publication_id','corroborated_version_id'),
              claim_versions=('retracted_at',),source_version_proposals=('status','decided_by','decided_at','rationale'),knowledge_findings=('status','decided_by','decided_at','rationale'),capability_bindings=('topic_id','normalized_label','bound_by','bound_at'),topic_policies=('risk','rationale','set_by','set_at'),topic_owners=('granted_by','granted_at','revoked_by','revoked_at'),entities=('merged_into','merged_by','merged_at'),review_targets=('high_risk_days','normal_days','set_by','set_at'),change_subscriptions=('active',),knowledge_submissions=('status','upload_id','decided_by','decided_at','rationale'),document_edit_drafts=('status','decided_by','decided_at','rationale'),principal_contacts=('address','active','set_by','set_at'),notification_preferences=('mode','channel','updated_at'),message_triage=('label','reason','question','method','model_id','decided_by','prompt_version','decided_at'),entity_aliases=('alias','added_by','added_at','removed_by','removed_at'),source_authority=('rank','rationale','approved_by','approved_at','status'),question_reviews=('status','resolution','resolved_at'),proposal_updates=('seen_at',))
TABLES=tuple(sorted(set(INSERT)|set(UPDATE)|{'extraction_proposals','extraction_runs','answer_feedback','source_authority','answer_jobs','connector_connections','connector_schedules','connector_resources','connector_attachments','connector_activations',
    'workspace_sources','source_revisions','ingestion_jobs','revision_metadata','extraction_policies','extraction_jobs','quarantine_scan_receipts','quarantine_releases',
    'notifications','change_fanout','edit_draft_scans','candidate_step_alerts','workspaces','inbound_email_log',
    'scim_users'}))  # names, departments and managers from the directory (M38)


def check_governance_role(conn):
    for table in TABLES:
        if not conn.execute('SELECT row_security_active(%s::regclass)',(table,)).fetchone()[0]:
            raise RuntimeError('Governance role must enforce row security')
        if conn.execute("SELECT has_table_privilege(%s,'DELETE,TRUNCATE')",(table,)).fetchone()[0]:
            raise RuntimeError('Governance role has excessive privileges')
        columns=conn.execute("""SELECT attname,has_column_privilege(attrelid,attnum,'INSERT'),has_column_privilege(attrelid,attnum,'UPDATE')
            FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped""",(table,)).fetchall()
        if {name for name,ins,_ in columns if ins}!=set(INSERT.get(table,())) or {name for name,_,upd in columns if upd}!=set(UPDATE.get(table,())):
            raise RuntimeError('Governance role privileges do not match contract')


@contextmanager
def governance_connection(settings):
    if not settings.governance_database_url:
        raise RuntimeError('Governance API disabled')
    with psycopg.connect(settings.governance_database_url,connect_timeout=5,autocommit=True) as conn:
        conn.execute("SELECT set_config('ruleledger.organization_id',%s,false)",(settings.organization_id,))
        conn.execute("SELECT set_config('statement_timeout','5000',false)")
        check_governance_role(conn)
        yield conn
