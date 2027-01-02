"""Authenticated routes for changes, notifications, capture, triage, edit drafts and review operations.

Every route takes the verified identity and the configured organization; roles and evidence
access are enforced by the persistence functions, which run under the restricted governance
database role. Errors never echo customer content: a refusal is 404, a conflict 409, a bad
request 422, anything else 503.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from psycopg import IntegrityError

from ruleledger.persistence import capture, changes, delivery, document_edits, entities, extraction_drops, review_operations, review_policy, schema_suggestions, triage, workspace_setup
from ruleledger.persistence.actors import workspace_actor
from ruleledger.persistence.publication import PublicationRejected

Id = Annotated[str, Field(min_length=1, max_length=512)]
Reason = Annotated[str, Field(min_length=1, max_length=2000)]
Topic = Annotated[str, Field(min_length=1, max_length=200)]


class Body(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Subscription(Body):
    topic: Topic = '*'
    active: StrictBool = True


class Preference(Body):
    mode: Literal['immediate', 'daily_digest', 'in_app']
    channel: Literal['email', 'teams'] = 'email'


class Contact(Body):
    channel: Literal['email', 'teams']
    address: Annotated[str, Field(min_length=3, max_length=320)]


class KnowHow(Body):
    answers: dict[Literal['subject', 'habit', 'trigger', 'what_to_do', 'evidence'], Annotated[str, Field(max_length=2000)]]


class Reply(Body):
    reply: Annotated[str, Field(min_length=1, max_length=4000)]


class SubmissionDecision(Body):
    accept: StrictBool
    rationale: Reason


class Relabel(Body):
    source_id: Id
    revision_id: Id
    unit: Id
    label: Literal['decision', 'proposal', 'practice', 'discussion', 'question', 'noise', 'spoof']
    rationale: Annotated[str, Field(min_length=1, max_length=300)]


class DropDecision(Body):
    decision: Literal['not_a_change', 'real_change']
    statement: Reason | None = None
    kind: Literal['rule', 'procedure', 'definition', 'practice', 'proposed_change'] | None = None


class EditDecision(Body):
    change_id: Id
    source_id: Id
    revision_id: Id
    locator: Id
    applied: StrictBool
    rationale: Reason


class TopicRisk(Body):
    topic: Topic
    risk: Literal['normal', 'high']
    rationale: Reason


class TopicOwner(Body):
    topic: Topic
    # '*' for every scope, {} for the general rule, or e.g. {"client": "Northwind"} for one scope.
    applicability: Literal['*'] | Annotated[dict[Annotated[str, Field(min_length=1, max_length=40)], Annotated[str, Field(min_length=1, max_length=200)]],
                                            Field(max_length=5)] = '*'
    principal_id: Id
    active: StrictBool = True


class Targets(Body):
    high_risk_days: Annotated[int, Field(ge=1, le=30)]
    normal_days: Annotated[int, Field(ge=1, le=60)]


class EntityRequest(Body):
    kind: Annotated[str, Field(min_length=1, max_length=40)]
    canonical_name: Annotated[str, Field(min_length=1, max_length=200)]
    aliases: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=50)


class AliasRequest(Body):
    alias: Annotated[str, Field(min_length=1, max_length=200)]
    active: StrictBool = True


class MergeRequest(Body):
    merge_id: Id
    rationale: Reason


def whoami(connection, *, organization_id, workspace_id, identity):
    """The caller's principal and role here, so the interface can show the right pages (the API still checks every call)."""
    with connection.transaction(), connection.cursor() as cur:
        principal = workspace_actor(cur, (organization_id, workspace_id), identity, ('employee', 'reviewer', 'owner'))
        cur.execute('SELECT role FROM workspace_memberships WHERE organization_id=%s AND workspace_id=%s AND principal_id=%s',
                    (organization_id, workspace_id, principal))
        return {'principal_id': principal, 'role': cur.fetchone()[0], 'workspace_id': workspace_id}


def knowledge_router(settings, verified_identity, connection_factory, *, quarantine_object_store=None):
    router = APIRouter(prefix='/v1/workspaces/{workspace_id}')

    def invoke(fn, workspace_id, identity, **kwargs):
        try:
            with connection_factory(settings) as conn:
                return fn(conn, organization_id=settings.organization_id, workspace_id=workspace_id, identity=identity, **kwargs)
        except (PublicationRejected, changes.ChangeUnavailable):
            raise HTTPException(404, 'Action unavailable') from None
        except IntegrityError:
            raise HTTPException(409, 'Conflict') from None
        except ValueError:
            raise HTTPException(422, 'Invalid request') from None
        except Exception:
            raise HTTPException(503, 'Service unavailable') from None

    @router.get('/me')
    def me(workspace_id: str, identity=Depends(verified_identity)):
        return invoke(whoami, workspace_id, identity)

    # --- Changes and notifications (every member)
    @router.get('/changes')
    def feed(workspace_id: str, limit: Annotated[int, Query(ge=1, le=200)] = 50, before: datetime | None = None, identity=Depends(verified_identity)):
        return {'changes': invoke(changes.change_feed, workspace_id, identity, limit=limit, before=before)}

    @router.post('/changes/{change_id}/acknowledgement')
    def acknowledge(workspace_id: str, change_id: str, identity=Depends(verified_identity)):
        invoke(changes.acknowledge, workspace_id, identity, change_id=change_id)
        return {'status': 'acknowledged'}

    @router.get('/notifications')
    def notifications(workspace_id: str, limit: Annotated[int, Query(ge=1, le=200)] = 50, identity=Depends(verified_identity)):
        return {'notifications': invoke(changes.my_notifications, workspace_id, identity, limit=limit)}

    @router.post('/subscriptions')
    def subscription(workspace_id: str, body: Subscription, identity=Depends(verified_identity)):
        invoke(changes.subscribe if body.active else changes.unsubscribe, workspace_id, identity, topic=body.topic)
        return {'topic': body.topic, 'active': body.active}

    @router.get('/notification-preferences')
    def my_preferences(workspace_id: str, identity=Depends(verified_identity)):
        return invoke(delivery.my_settings, workspace_id, identity)

    @router.put('/notification-preferences')
    def preference(workspace_id: str, body: Preference, identity=Depends(verified_identity)):
        invoke(delivery.set_preference, workspace_id, identity, **body.model_dump())
        return body.model_dump()

    # --- Capture and escalated questions (every member; the reply only by the assigned expert)
    @router.get('/capture/questions')
    def capture_questions(workspace_id: str, identity=Depends(verified_identity)):
        return {'questions': capture.questions()}

    @router.post('/capture/know-how', status_code=201)
    def know_how(workspace_id: str, body: KnowHow, identity=Depends(verified_identity)):
        return {'submission_id': invoke(capture.capture_know_how, workspace_id, identity, answers=body.answers), 'status': 'waiting for owner'}

    @router.get('/questions/escalated')
    def escalated(workspace_id: str, identity=Depends(verified_identity)):
        return {'questions': invoke(capture.my_escalations, workspace_id, identity)}

    @router.post('/governance/questions/{job_id}/reply', status_code=201)
    def reply(workspace_id: str, job_id: str, body: Reply, identity=Depends(verified_identity)):
        return {'submission_id': invoke(capture.reply_to_question, workspace_id, identity, job_id=job_id, reply=body.reply)}

    # --- Owner work
    @router.get('/governance/setup')
    def setup(workspace_id: str, identity=Depends(verified_identity)):
        return invoke(workspace_setup.workspace_setup, workspace_id, identity)

    @router.get('/governance/changes/{change_id}/acknowledgements')
    def acknowledgements(workspace_id: str, change_id: str, identity=Depends(verified_identity)):
        return invoke(changes.acknowledgement_report, workspace_id, identity, change_id=change_id)

    @router.put('/governance/contacts/{principal_id}')
    def contact(workspace_id: str, principal_id: str, body: Contact, identity=Depends(verified_identity)):
        invoke(delivery.set_contact, workspace_id, identity, principal_id=principal_id, **body.model_dump())
        return {'principal_id': principal_id, 'channel': body.channel}

    @router.get('/governance/submissions')
    def submissions(workspace_id: str, status: Literal['pending', 'accepted', 'rejected'] = 'pending', identity=Depends(verified_identity)):
        return {'submissions': invoke(capture.list_submissions, workspace_id, identity, status=status)}

    @router.post('/governance/submissions/{submission_id}/decision')
    def submission_decision(workspace_id: str, submission_id: str, body: SubmissionDecision, identity=Depends(verified_identity)):
        return invoke(capture.decide_submission, workspace_id, identity, submission_id=submission_id, object_store=quarantine_object_store, **body.model_dump())

    @router.get('/governance/sources/{source_id}/revisions/{revision_id}/triage')
    def triage_view(workspace_id: str, source_id: str, revision_id: str, identity=Depends(verified_identity)):
        return {'units': invoke(triage.triage_overview, workspace_id, identity, source_id=source_id, revision_id=revision_id)}

    @router.post('/governance/triage/relabel')
    def relabel(workspace_id: str, body: Relabel, identity=Depends(verified_identity)):
        invoke(triage.relabel_unit, workspace_id, identity, **body.model_dump())
        return {'status': 'relabelled', 'label': body.label}

    @router.get('/governance/questions-asked')
    def questions_asked(workspace_id: str, limit: Annotated[int, Query(ge=1, le=500)] = 100, identity=Depends(verified_identity)):
        return {'questions': invoke(triage.open_questions, workspace_id, identity, limit=limit)}

    @router.get('/governance/extraction-drops')
    def extraction_drops_list(workspace_id: str, limit: Annotated[int, Query(ge=1, le=200)] = 100, identity=Depends(verified_identity)):
        return invoke(extraction_drops.list_drops, workspace_id, identity, limit=limit)

    @router.post('/governance/extraction-drops/{drop_id}/decision')
    def extraction_drop_decision(workspace_id: str, drop_id: Annotated[str, Path(min_length=1, max_length=64)], body: DropDecision,
                                 identity=Depends(verified_identity)):
        proposal = invoke(extraction_drops.decide_drop, workspace_id, identity, drop_id=drop_id, **body.model_dump())
        return {'status': body.decision, 'proposal_id': proposal}

    @router.get('/governance/edit-drafts')
    def edit_drafts(workspace_id: str, status: Literal['pending', 'applied', 'dismissed'] = 'pending', identity=Depends(verified_identity)):
        return {'drafts': invoke(document_edits.list_edit_drafts, workspace_id, identity, status=status)}

    @router.post('/governance/edit-drafts/decision')
    def edit_decision(workspace_id: str, body: EditDecision, identity=Depends(verified_identity)):
        invoke(document_edits.decide_edit_draft, workspace_id, identity, **body.model_dump())
        return {'status': 'applied' if body.applied else 'dismissed'}

    @router.get('/governance/review-queue')
    def review_queue(workspace_id: str, identity=Depends(verified_identity)):
        return {'reviews': invoke(review_operations.review_queue, workspace_id, identity)}

    @router.put('/governance/review-targets')
    def review_targets(workspace_id: str, body: Targets, identity=Depends(verified_identity)):
        invoke(review_operations.set_review_targets, workspace_id, identity, **body.model_dump())
        return body.model_dump()

    @router.get('/governance/audit-export')
    def audit_export(workspace_id: str, since: datetime, until: datetime, identity=Depends(verified_identity)):
        return {'entries': invoke(review_operations.export_audit, workspace_id, identity, since=since, until=until)}

    @router.put('/governance/topics/risk')
    def topic_risk(workspace_id: str, body: TopicRisk, identity=Depends(verified_identity)):
        invoke(review_policy.set_topic_risk, workspace_id, identity, **body.model_dump())
        return body.model_dump()

    @router.post('/governance/topic-owners')
    def topic_owner(workspace_id: str, body: TopicOwner, identity=Depends(verified_identity)):
        fn = review_policy.grant_topic_owner if body.active else review_policy.revoke_topic_owner
        invoke(fn, workspace_id, identity, topic=body.topic, applicability=body.applicability, principal_id=body.principal_id)
        return body.model_dump()

    @router.get('/governance/catalog-suggestions')
    def suggestions(workspace_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 50, identity=Depends(verified_identity)):
        return {'suggestions': invoke(schema_suggestions.catalog_suggestions, workspace_id, identity, limit=limit)}

    @router.get('/governance/entities')
    def entity_list(workspace_id: str, kind: Annotated[str, Query(min_length=1, max_length=40)] = 'client', identity=Depends(verified_identity)):
        return {'entities': invoke(entities.list_entities, workspace_id, identity, kind=kind)}

    @router.post('/governance/entities', status_code=201)
    def entity_create(workspace_id: str, body: EntityRequest, identity=Depends(verified_identity)):
        entity_id, similar = invoke(entities.create_entity, workspace_id, identity, kind=body.kind,
                                    canonical_name=body.canonical_name, aliases=tuple(body.aliases))
        return {'entity_id': entity_id, 'similar': similar}

    @router.post('/governance/entities/{entity_id}/aliases')
    def entity_alias(workspace_id: str, entity_id: str, body: AliasRequest, identity=Depends(verified_identity)):
        invoke(entities.add_alias if body.active else entities.remove_alias, workspace_id, identity, entity_id=entity_id, alias=body.alias)
        return {'entity_id': entity_id, 'alias': body.alias, 'active': body.active}

    @router.post('/governance/entities/{entity_id}/merge')
    def entity_merge(workspace_id: str, entity_id: str, body: MergeRequest, identity=Depends(verified_identity)):
        invoke(entities.merge_entities, workspace_id, identity, keep_id=entity_id, **body.model_dump())
        return {'entity_id': entity_id, 'merged': body.merge_id}

    return router
