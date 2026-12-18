"""Tenant-bound worker runtime. Explicit deployment wiring is required to start."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
import logging
import signal
from threading import Event
from time import monotonic

from ruleledger.ai.governance import Route
from ruleledger.ingestion import intake
from ruleledger.observability import configure_logging,emit_metrics,event
from ruleledger.persistence import answer_jobs,approval_chains,approval_delivery,changes,connector_scheduler,delivery,document_edits,embedding_index,extraction_jobs,knowledge_scan,ops_metrics,source_audience,teams

LOG=logging.getLogger('ruleledger.worker')
NAMESPACE='Ruleledger'


LANES={'connector':('connector',),'ingestion':('parse','discover','extract','draft'),
       'answer':('index','answer','teams'),'governance':('scan','audience','approvals','distribute','deliver'),
       'all':('connector','parse','discover','extract','draft','index','answer','teams','scan','audience','approvals','distribute','deliver')}
MEETING_INTERVAL_SECONDS=60.0
SCAN_INTERVAL_SECONDS=900
AUDIENCE_INTERVAL_SECONDS=300  # who may read uploaded documents follows membership within minutes
ALERT_INTERVAL_SECONDS=300  # approval reminders and escalations  # outdated/disagreement scan per worker; idempotent, so overlap is harmless


@dataclass(frozen=True,slots=True)
class WorkerConfig:
    organization_id: str
    connection_factory: object = field(repr=False)
    adapter_factory: object = field(default=None,repr=False)
    extraction_route: Route | None = None
    extraction_model: object = field(default=None,repr=False)
    answer_routes: dict | None = None
    answer_models: dict | None = field(default=None,repr=False)
    object_store: object = field(default=None,repr=False)
    notification_senders: dict | None = field(default=None,repr=False)  # {'email': EmailSender, 'teams': TeamsActivitySender}
    app_url: str | None = None
    teams_client: object = field(default=None,repr=False)  # BotConnectorClient; Teams answers are not sent without it
    teams_answer_detail: str | None = None  # 'full' or 'link' (see domain.teams_cards)
    teams_tenant_id: str | None = None  # with teams_client: approval cards go to approvers' bot chats
    meeting_reader: object = field(default=None,repr=False)  # ingestion.teams_meetings.MeetingTranscriptReader; None leaves meetings unread
    ocr: object = field(default=None,repr=False)  # ingestion.ocr.TesseractOcr: scans and photos are read; None sends them to review

    def validate(self,lane):
        if lane not in LANES or not isinstance(self.organization_id,str) or not self.organization_id.strip() or not callable(self.connection_factory):
            raise ValueError('Invalid worker configuration')
        stages=LANES[lane]
        if 'connector' in stages and not callable(self.adapter_factory):
            raise ValueError('Connector adapter factory required')
        if 'extract' in stages and (not isinstance(self.extraction_route,Route) or
                getattr(self.extraction_model,'model_id',None)!=self.extraction_route.model_id or not self.extraction_route.max_output_tokens):
            raise ValueError('Approved extraction model required')
        if self.teams_client is not None and (self.teams_answer_detail not in ('full','link') or not self.app_url):
            raise ValueError('Teams replies need an answer detail level and the app URL')
        if 'answer' in stages:
            expected={'embedding','rerank','generate','verify'}
            if not isinstance(self.answer_routes,dict) or not isinstance(self.answer_models,dict) or set(self.answer_routes)!=expected or set(self.answer_models)!=expected:
                raise ValueError('Approved answer models required')
            for stage,route in self.answer_routes.items():
                if not isinstance(route,Route) or route.model_id!=getattr(self.answer_models[stage],'model_id',None) or (stage=='embedding')!=(route.max_output_tokens==0):
                    raise ValueError('Invalid answer model route')
            if self.answer_routes['generate'].model_id==self.answer_routes['verify'].model_id:
                raise ValueError('Independent verifier required')


def postgres_factory(database_url,organization_id):
    """Fresh scoped connection per operation; use a dedicated least-privilege worker role.

    DSN is supplied by trusted deployment code. Never logs it. RLS provisioning
    for all worker tables is a release gate, not assumed here.
    """
    @contextmanager
    def connect():
        import psycopg
        with psycopg.connect(database_url,autocommit=True,connect_timeout=5) as conn:
            role=conn.execute('SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()
            if role is None or any(role):
                raise RuntimeError('Privileged worker database role rejected')
            # A table owner is not a superuser but skips RLS on tables that do not force it; refuse that too.
            if conn.execute('''SELECT EXISTS (SELECT 1 FROM pg_class c WHERE c.relkind='r' AND c.relrowsecurity
                    AND c.relnamespace=to_regnamespace(current_schema()) AND has_table_privilege(c.oid,'SELECT')
                    AND NOT row_security_active(c.oid))''').fetchone()[0]:
                raise RuntimeError('Worker database role bypasses row security')
            conn.execute("SELECT set_config('ruleledger.organization_id',%s,false)",(organization_id,))
            conn.execute("SELECT set_config('statement_timeout','10000',false)")
            yield conn
    return connect


class Worker:
    def __init__(self,config,*,lane='all',clock=monotonic):
        config.validate(lane)
        self.config,self.stages,self.clock,self.lane=config,LANES[lane],clock,lane
        self._emitted={}
        self._retry_at={stage:0 for stage in self.stages}
        self._failures={stage:0 for stage in self.stages}
        self._metrics={stage:{'worked':0,'idle':0,'errors':0} for stage in self.stages}
        self._last_scan=None
        self._last_alerts=None
        self._last_audience=None
        self._last_meetings=None

    def _step(self,stage,connection):
        c=self.config
        org=c.organization_id
        if stage=='connector':
            return connector_scheduler.tick(connection,org,adapter_factory=c.adapter_factory,object_store=c.object_store)
        if stage=='parse':
            return intake.process_one(connection,org,**({'object_store':c.object_store} if c.object_store is not None else {}),
                                      **({'ocr':c.ocr} if c.ocr is not None else {}))
        if stage=='discover':
            return extraction_jobs.discover(connection,org)
        if stage=='extract':
            return extraction_jobs.process_one(connection,org,route=c.extraction_route,model=c.extraction_model)
        if stage=='draft':
            # Edit drafts for documents still stating a replaced rule; same approved model and budget as extraction.
            return document_edits.draft_edits(connection,org,route=c.extraction_route,model=c.extraction_model,limit=2)>0
        if stage=='index':
            # Embeddings for newly published versions, through the approved, metered embedding route.
            return embedding_index.index_governed(connection,org,approved_routes=c.answer_routes,models=c.answer_models)>0
        if stage=='answer':
            return answer_jobs.process_governed(connection,org,approved_routes=c.answer_routes,models=c.answer_models)
        if stage=='teams':
            if c.teams_client is None:
                return False  # no bot configured
            sent=teams.send_replies(connection,org,client=c.teams_client,app_url=c.app_url,detail=c.teams_answer_detail,limit=10)>0
            if c.meeting_reader is not None and (self._last_meetings is None or self.clock()-self._last_meetings>=MEETING_INTERVAL_SECONDS):
                self._last_meetings=self.clock()
                from ruleledger.persistence.teams_meetings import capture_due
                capture_due(connection,c.meeting_reader,organization_id=org,limit=5)  # ended meetings' transcripts, for owner review (ADR-118)
            return sent
        if stage=='scan':
            if self._last_scan is not None and self.clock()-self._last_scan<SCAN_INTERVAL_SECONDS:
                return False
            knowledge_scan.scan_organization(connection,organization_id=org)
            self._last_scan=self.clock()
            return False  # periodic work: do not keep the loop busy
        if stage=='audience':
            if self._last_audience is not None and self.clock()-self._last_audience<AUDIENCE_INTERVAL_SECONDS:
                return False
            source_audience.refresh(connection,org)
            self._last_audience=self.clock()
            return False
        if stage=='approvals':
            # Approval steps: opened, reminder at half time, escalation once passed. Periodic and idempotent; sent by 'deliver'.
            if self._last_alerts is not None and self.clock()-self._last_alerts<ALERT_INTERVAL_SECONDS:
                return False
            approval_chains.process_alerts(connection,org)
            self._last_alerts=self.clock()
            return False
        if stage=='distribute':
            # Change fan-out (subscribers, answer recall); delivery channels are configured separately.
            return changes.fan_out(connection,org,limit=5)>0
        if stage=='deliver':
            if not c.notification_senders or not c.app_url:
                return False  # no channel configured: notifications stay in the app
            done=delivery.deliver_notifications(connection,org,senders=c.notification_senders,app_url=c.app_url,limit=20)
            updates=delivery.deliver_proposal_updates(connection,org,senders=c.notification_senders,app_url=c.app_url,limit=20)
            digests=delivery.send_digests(connection,org,senders=c.notification_senders,app_url=c.app_url,limit=20)
            teams_route=None  # not `teams`: that name is the module the 'teams' stage uses
            if c.teams_client is not None and c.teams_tenant_id:
                from ruleledger.persistence.teams_channels import teams_issuer
                teams_route=dict(client=c.teams_client,issuer=teams_issuer(c.teams_tenant_id),detail=c.teams_answer_detail)
            alerts=approval_delivery.deliver_alerts(connection,org,senders=c.notification_senders,app_url=c.app_url,limit=20,teams=teams_route)
            return bool(done['sent'] or done['suppressed'] or updates['sent'] or updates['suppressed'] or digests or alerts)
        raise ValueError('Unknown worker stage')

    def pass_once(self,stop=None):
        """At most one operation per stage; failures do not starve other stages."""
        progressed=False
        for stage in self.stages:
            if stop is not None and stop.is_set():
                break
            if self.clock()<self._retry_at[stage]:
                continue
            try:
                with self.config.connection_factory() as connection:
                    if not connection.autocommit or connection.info.transaction_status.name!='IDLE':
                        raise RuntimeError('Worker requires idle autocommit connection')
                    worked=bool(self._step(stage,connection))
            except Exception as exc:
                self._failures[stage]=min(6,self._failures[stage]+1)
                self._retry_at[stage]=self.clock()+min(60,2**self._failures[stage])
                self._metrics[stage]['errors']+=1
                # The exception class only: its text or traceback may contain customer data.
                event(LOG,'worker.stage_failed',level=logging.WARNING,organization_id=self.config.organization_id,lane=self.lane,
                      stage=stage,error=type(exc).__name__,attempts=self._failures[stage])
                continue
            self._failures[stage]=0
            self._retry_at[stage]=0
            self._metrics[stage]['worked' if worked else 'idle']+=1
            progressed|=worked
        return progressed

    def metrics(self):
        return {stage:dict(counts) for stage,counts in self._metrics.items()}

    def emit_metrics(self,stream=None):
        """Stage counters since the last emission, and the organization's queue snapshot, as metric lines."""
        org=self.config.organization_id
        values={}
        for stage,counts in self._metrics.items():
            last=self._emitted.get(stage,{})
            for outcome in ('worked','idle','errors'):
                values[f'stage_{stage}_{outcome}']=(counts[outcome]-last.get(outcome,0),'Count')
            self._emitted[stage]=dict(counts)
        emit_metrics(NAMESPACE,{'Organization':org,'Lane':self.lane},values,stream=stream)
        try:
            with self.config.connection_factory() as connection:
                current=ops_metrics.snapshot(connection,org)
        except Exception as exc:
            event(LOG,'worker.metrics_failed',level=logging.WARNING,organization_id=org,lane=self.lane,error=type(exc).__name__)
            return
        emit_metrics(NAMESPACE,{'Organization':org},{k:(v,ops_metrics.UNITS[k]) for k,v in current.items()},stream=stream)

    def run(self,stop,*,idle_seconds=1.0,metrics_seconds=60.0):
        if not 0.1<=idle_seconds<=30:
            raise ValueError('Invalid worker idle interval')
        next_metrics=self.clock()+metrics_seconds if metrics_seconds else None
        while not stop.is_set():
            if not self.pass_once(stop):
                stop.wait(idle_seconds)
            if next_metrics is not None and self.clock()>=next_metrics:
                self.emit_metrics()
                next_metrics=self.clock()+metrics_seconds


def main(argv=None):
    parser=argparse.ArgumentParser(description='Ruleledger explicitly configured background worker')
    parser.add_argument('--factory',required=True,help='Trusted deployment module:function returning WorkerConfig')
    parser.add_argument('--lane',choices=tuple(LANES),required=True)
    parser.add_argument('--once',action='store_true',help='Run one bounded pass and exit')
    parser.add_argument('--metrics-seconds',type=float,default=60.0,help='Metric line interval; 0 turns metrics off')
    args=parser.parse_args(argv)
    configure_logging()
    module,sep,name=args.factory.partition(':')
    if not sep or not module or not name:
        parser.error('Factory must be module:function')
    try:
        config=getattr(import_module(module),name)()
        if not isinstance(config,WorkerConfig):
            raise ValueError('Invalid worker config')
        worker=Worker(config,lane=args.lane)
    except Exception:
        parser.exit(2,'Worker initialization failed\n')
    stop=Event()
    def shutdown(signum,frame):
        stop.set()
    if args.once:
        worker.pass_once(stop)
        return int(any(stage['errors'] for stage in worker.metrics().values()))
    previous={s:signal.signal(s,shutdown) for s in (signal.SIGTERM,signal.SIGINT)}
    try:
        worker.run(stop,metrics_seconds=args.metrics_seconds)
    finally:
        for s,handler in previous.items():
            signal.signal(s,handler)
    return 0


if __name__=='__main__':
    # Resolve the canonical module so factories importing WorkerConfig share its type.
    from ruleledger.worker import main as run_main
    raise SystemExit(run_main())
