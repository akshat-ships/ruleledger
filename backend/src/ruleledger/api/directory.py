"""People from Microsoft Entra in the administration API (M37, ADR-113).

Administrators see the last syncs, the directory's health (people without a department, manager or email), the
departments and the people, start a sync, and choose which Entra groups to bring in for workspace roles. Reads and
the administrator check use the administration role; the sync itself writes through the SCIM role, the only role
allowed to create and retire people. A background loop syncs on a schedule when one is set; overlapping runs, from
several API instances or an administrator's click, are refused by the sync itself.
"""


import logging
import threading

from ruleledger.persistence import administration as admin

log = logging.getLogger('ruleledger.directory')


def directory_reader(settings, *, request=None):
    """The tenant's directory, read with the directory app's own token. Nothing calls Microsoft until it is used."""
    from ruleledger.ingestion.entra_directory import EntraDirectory
    from ruleledger.ingestion.microsoft_transport import EntraApplicationToken, https_request
    secret = settings.directory_client_secret
    token = EntraApplicationToken(tenant_id=settings.entra_tenant_id, client_id=settings.directory_client_id,
                                  secret_provider=lambda: secret, enabled=True, request=request or https_request)
    return EntraDirectory(tenant_id=settings.entra_tenant_id, token_source=token, enabled=True, request=request or https_request)


def run_sync(settings, scim_connection_factory, directory, *, trigger, actor):
    from ruleledger.persistence.directory_sync import sync_directory
    with scim_connection_factory(settings) as conn:
        return sync_directory(conn, organization_id=settings.organization_id, tenant_id=settings.entra_tenant_id, directory=directory,
                              trigger=trigger, actor=actor)


def start_schedule(settings, scim_connection_factory, directory_factory, *, stop: threading.Event, first_delay=60.0):
    """Sync every `directory_sync_minutes` until `stop` is set. Failures are recorded by the sync and logged here by kind."""
    if not settings.directory_sync_minutes:
        return None

    def loop():
        delay = first_delay
        while not stop.wait(delay):
            delay = settings.directory_sync_minutes * 60.0
            try:
                result = run_sync(settings, scim_connection_factory, directory_factory(), trigger='schedule', actor='directory')
                log.info('directory sync', extra={'added': result['added'], 'updated': result['updated'], 'retired': result['retired']})
            except Exception as exc:  # recorded in directory_sync_runs; the loop carries on
                log.warning('directory sync failed: %s', type(exc).__name__)

    thread = threading.Thread(target=loop, name='directory-sync', daemon=True)
    thread.start()
    return thread


def directory_router(settings, verified_identity, administration_connection_factory, scim_connection_factory, directory_factory):
    from fastapi import APIRouter, Depends, HTTPException, Query
    from pydantic import BaseModel, ConfigDict, Field

    from ruleledger.ingestion.connector_contract import ConnectorRejected
    from ruleledger.ingestion.entra_directory import DirectoryUnavailable
    from ruleledger.persistence.directory_sync import SyncBusy

    class TrackGroup(BaseModel):
        model_config = ConfigDict(extra='forbid')
        entra_group_id: str = Field(min_length=36, max_length=36)
        name: str = Field(min_length=1, max_length=256)
        active: bool = True

    router = APIRouter(prefix='/v1/admin/directory')
    configured = settings.directory_client_id is not None

    def as_admin(fn, identity, **kwargs):
        try:
            with administration_connection_factory(settings) as conn:
                return fn(conn, organization_id=settings.organization_id, identity=identity, **kwargs)
        except admin.AdminDenied:
            raise HTTPException(403, 'Administrators only') from None
        except admin.AdminRequestRejected as exc:
            raise HTTPException(409, str(exc)[:200]) from None
        except Exception:
            raise HTTPException(503, 'Administration service unavailable') from None

    def need_directory():
        if not configured:
            raise HTTPException(409, 'Reading people from Microsoft is not set up for this deployment')

    @router.get('')
    def status(identity=Depends(verified_identity)):
        return as_admin(admin.directory_status, identity, configured=configured)

    @router.get('/people')
    def people(q: str | None = Query(default=None, max_length=100), department: str | None = Query(default=None, max_length=128),
               offset: int = Query(default=0, ge=0, le=100000), identity=Depends(verified_identity)):
        return as_admin(admin.directory_people, identity, text=q, department=department, offset=offset)

    @router.post('/sync')
    def sync(identity=Depends(verified_identity)):
        need_directory()
        actor = as_admin(admin.whoami, identity)['principal_id']
        try:
            return run_sync(settings, scim_connection_factory, directory_factory(), trigger='admin', actor=actor)
        except SyncBusy as exc:
            raise HTTPException(409, str(exc)) from None
        except DirectoryUnavailable as exc:
            raise HTTPException(502, str(exc)[:300]) from None  # fixed texts from entra_directory and directory_sync
        except ConnectorRejected:
            raise HTTPException(502, 'Microsoft sent something the sync could not use') from None
        except Exception:
            raise HTTPException(503, 'The sync stopped unexpectedly; nothing was changed') from None

    @router.get('/groups/search')
    def search_groups(q: str = Query(min_length=1, max_length=100), identity=Depends(verified_identity)):
        need_directory()
        as_admin(admin.whoami, identity)
        try:
            return {'groups': directory_factory().search_groups(q)}
        except DirectoryUnavailable as exc:
            raise HTTPException(502, str(exc)[:300]) from None
        except ConnectorRejected:
            raise HTTPException(422, 'Search text must be 1 to 100 characters') from None
        except Exception:
            raise HTTPException(503, 'Microsoft could not be searched just now') from None

    @router.put('/groups')
    def track(body: TrackGroup, identity=Depends(verified_identity)):
        need_directory()
        return as_admin(admin.track_group, identity, entra_group_id=body.entra_group_id, display_name=body.name, active=body.active)

    return router
