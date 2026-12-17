"""Metadata-only, transactional organization budget enforcement."""

from uuid import uuid4

from ruleledger.ai.governance import BudgetDenied, QuotaReached, RateLimited


class UsageLedger:
    def __init__(self, connection, organization_id):
        self.connection, self.organization_id = connection,organization_id

    def _idle(self):
        if not self.connection.autocommit or self.connection.info.transaction_status.name!='IDLE':
            raise RuntimeError('Usage ledger requires idle autocommit connection')

    def reserve(self, stage, route):
        self._idle()
        db,org = self.connection,self.organization_id
        ticket = str(uuid4())
        with db.transaction():
            policy = db.execute('SELECT monthly_limit,calls_per_minute FROM inference_budgets WHERE organization_id=%s FOR UPDATE',(org,)).fetchone()
            if policy is None:
                raise BudgetDenied('Inference budget not configured')
            now = db.execute('SELECT clock_timestamp()').fetchone()[0]
            used,calls = db.execute("""SELECT COALESCE(sum(charged),0),count(*) FILTER (WHERE created_at>=date_trunc('minute',%s::timestamptz))
                FROM inference_usage WHERE organization_id=%s AND created_at>=date_trunc('month',%s::timestamptz AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'""",(now,org,now)).fetchone()
            if used+route.reservation>policy[0]:
                raise QuotaReached('Monthly AI limit reached')
            if calls>=policy[1]:
                raise RateLimited('AI calls per minute limit reached')
            db.execute("""INSERT INTO inference_usage (organization_id,id,created_at,stage,model_id,reserved,charged,status)
                VALUES (%s,%s,%s,%s,%s,%s,%s,'reserved')""",(org,ticket,now,stage,route.model_id,route.reservation,route.reservation))
        return ticket

    def uncertain(self,ticket):
        self._idle()
        self.connection.execute("UPDATE inference_usage SET status='uncertain' WHERE organization_id=%s AND id=%s AND status='reserved'",(self.organization_id,ticket))

    def complete(self,ticket,route,inputs,outputs):
        self._idle()
        cost = route.cost(inputs,outputs)
        overrun = inputs>route.max_input_tokens or outputs>route.max_output_tokens or cost>route.reservation
        db,org = self.connection,self.organization_id
        with db.transaction():
            db.execute('SELECT 1 FROM inference_budgets WHERE organization_id=%s FOR UPDATE',(org,))
            row = db.execute("""UPDATE inference_usage SET status=%s,charged=%s,input_tokens=%s,output_tokens=%s
                WHERE organization_id=%s AND id=%s AND status='reserved' AND model_id=%s AND reserved=%s RETURNING id""",
                ('overrun' if overrun else 'completed',max(cost,route.reservation) if overrun else cost,inputs,outputs,org,ticket,route.model_id,route.reservation)).fetchone()
            if row is None:
                raise RuntimeError('Usage reservation unavailable')
        return overrun
