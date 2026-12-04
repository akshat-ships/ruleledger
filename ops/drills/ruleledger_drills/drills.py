"""Load, worker-crash and backup/restore drills against a real local stack (stack.py)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import itertools
import json
import random
import signal
import statistics
import subprocess
import threading
import time
from uuid import uuid4

from ruleledger_drills.runtime import ORG

TERMINAL = ('answered', 'needs_review', 'failed', 'purged', 'unavailable')


def questions(suite):
    """Answerable cases from the suite, with the statement the answer must contain."""
    out = []
    for case in suite['cases']:
        if 'rule' not in case['expect'] or case.get('known_at'):
            continue
        rule = suite['rules'][case['expect']['rule']]
        valid_at = f"{case['as_of']}T12:00:00Z" if case.get('as_of') else datetime.now(UTC).isoformat()
        out.append({'question': case['question'], 'valid_at': valid_at, 'context': case.get('context', {}),
                    'expected': rule['versions'][case['expect']['version']]['statement']})
    return out


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(round(p / 100 * (len(ordered) - 1))))], 3)


class Asker:
    """Submits a question as one person and waits for the result over HTTP."""

    def __init__(self, stack, person):
        self.stack, self.person = stack, person

    def submit(self, q):
        body = {'request_key': str(uuid4()), 'question': q['question'], 'valid_at': q['valid_at'],
                'known_at': datetime.now(UTC).isoformat(), 'context': q['context']}
        return self.stack.call('/answers', self.person, body)

    def wait(self, job_id, deadline):
        while time.monotonic() < deadline:
            status, result = self.stack.call(f'/answers/{job_id}', self.person)
            if status != 200:
                return status, None
            if result['status'] in TERMINAL:
                return status, result
            time.sleep(0.1)
        return None, None

    def ask(self, q, *, timeout=120):
        started = time.monotonic()
        status, job = self.submit(q)
        if status != 202:
            return {'http': status, 'seconds': time.monotonic() - started}
        status, result = self.wait(job['job_id'], started + timeout)
        outcome = {'http': status, 'seconds': time.monotonic() - started, 'job_id': job['job_id']}
        if result is not None:
            text = ' '.join(s['text'] for s in result.get('answer', {}).get('sentences', []))
            outcome.update(status=result['status'], correct=result['status'] == 'answered' and q['expected'] in text)
        return outcome


def _sampler(stack, stop, samples):
    with stack.admin() as db:
        while not stop.is_set():
            samples.append(db.execute('SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()').fetchone()[0])
            stop.wait(1.0)


def load(stack, *, users=20, seconds=60, documents=40, answer_workers=2):
    """Many people asking at once while the ingestion worker parses and extracts documents."""
    stack.start_api()
    for i in range(answer_workers):
        stack.start_worker(f'answer{i}', 'answer')
    stack.start_worker('ingestion', 'ingestion')
    stack.add_documents(documents)
    pool, people = questions(stack.suite), itertools.cycle(stack.employees)
    outcomes, deadline, stop, samples = [], time.monotonic() + seconds, threading.Event(), []
    sampler = threading.Thread(target=_sampler, args=(stack, stop, samples), daemon=True)
    sampler.start()

    def user(person):
        asker, rng, mine = Asker(stack, person), random.Random(person), []
        while time.monotonic() < deadline:
            mine.append(asker.ask(rng.choice(pool)))
        return mine

    started = time.monotonic()
    with ThreadPoolExecutor(users) as executor:
        for result in executor.map(user, [next(people) for _ in range(users)]):
            outcomes.extend(result)
    elapsed = time.monotonic() - started
    stop.set()
    with stack.admin() as db:
        ingestion = dict(db.execute("SELECT status,count(*) FROM ingestion_jobs GROUP BY 1").fetchall())
        extraction = dict(db.execute("SELECT status,count(*) FROM extraction_jobs GROUP BY 1").fetchall())
        proposals = db.execute('SELECT count(*) FROM extraction_proposals').fetchone()[0]
    stack.shutdown()
    seconds_ok = [o['seconds'] for o in outcomes if o.get('status') == 'answered']
    http = {}
    for o in outcomes:
        http[str(o['http'])] = http.get(str(o['http']), 0) + 1
    report = {
        'drill': 'load', 'users': users, 'answer_workers': answer_workers, 'seconds': round(elapsed, 1), 'model_delay': stack.model_delay,
        'questions': len(outcomes), 'answered': sum(o.get('status') == 'answered' for o in outcomes),
        'wrong': sum(o.get('status') == 'answered' and not o['correct'] for o in outcomes),
        'not_answered': sum(o.get('status') not in (None, 'answered') for o in outcomes),
        'unfinished': sum(o['http'] == 202 or (o['http'] == 200 and 'status' not in o) or o['http'] is None for o in outcomes),
        'http': http, 'answers_per_minute': round(len(seconds_ok) / elapsed * 60, 1),
        'latency_p50': percentile(seconds_ok, 50), 'latency_p95': percentile(seconds_ok, 95), 'latency_p99': percentile(seconds_ok, 99),
        'latency_max': round(max(seconds_ok), 3) if seconds_ok else None,
        'db_connections_max': max(samples) if samples else None,
        'ingestion_jobs': ingestion, 'extraction_jobs': extraction, 'extraction_proposals': proposals,
    }
    report.update(observability(stack))
    failures = [f"{k} = {report[k]}" for k in ('wrong', 'not_answered', 'unfinished') if report[k]]
    failures += [f'HTTP {code}: {n}' for code, n in http.items() if code != '200']
    failures += [f"logs: {problem}" for problem in report['log_problems']]
    report.update(passed=not failures, failures=failures)
    return report


def observability(stack):
    """What the processes logged: the latest metric snapshot, failures, and any content that should never be there."""
    lines = stack.log_lines()
    content = [q['question'] for q in questions(stack.suite)] + [v['statement'] for r in stack.suite['rules'].values() for v in r['versions']]
    snapshots = [doc for _, doc, _ in lines if doc and 'answers_queued' in doc]
    events = {}
    for _, doc, _ in lines:
        if doc and 'event' in doc:
            events[doc['event']] = events.get(doc['event'], 0) + 1
    problems = []
    if not snapshots:
        problems.append('no metric snapshot from the workers')
    if not events.get('http.request'):
        problems.append('no API access events')
    for name in ('worker.stage_failed', 'worker.metrics_failed'):
        if events.get(name):
            problems.append(f'{name}: {events[name]}')
    leaked = sorted({source for source, _, raw in lines for text in content if text in raw})
    if leaked:
        problems.append(f'question or rule text in logs: {leaked}')
    unstructured = sum(doc is None for _, doc, _ in lines)
    if unstructured:
        problems.append(f'{unstructured} log lines are not JSON')
    return {'log_events': events, 'last_snapshot': {k: v for k, v in (snapshots[-1] if snapshots else {}).items() if k != '_aws'},
            'log_problems': problems}


def _job_states(stack, ids):
    with stack.admin() as db:
        return {r[0]: (r[1], r[2]) for r in db.execute('SELECT id,status,attempts FROM answer_jobs WHERE id = ANY(%s)', (ids,)).fetchall()}


def crash(stack, *, jobs=12):
    """A graceful stop loses nothing; a killed worker's in-flight question is retried after its lease expires."""
    stack.start_api()
    stack.start_worker('w1', 'answer')
    pool, report = questions(stack.suite), {'drill': 'crash', 'model_delay': stack.model_delay}
    asked = []
    for i in range(jobs):
        q = pool[i % len(pool)]
        status, job = Asker(stack, stack.employees[i % len(stack.employees)]).submit(q)
        asked.append((job['job_id'], q, stack.employees[i % len(stack.employees)]))
    ids = [a[0] for a in asked]

    def wait_for(predicate, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            states = _job_states(stack, ids)
            if predicate(states):
                return states
            time.sleep(0.2)
        raise RuntimeError('Drill condition not reached')

    # 1. Graceful stop (SIGTERM, as ECS does): the current question finishes, nothing is left running.
    wait_for(lambda s: any(v[0] == 'running' for v in s.values()), 30)
    t = time.monotonic()
    report['graceful_exit_code'] = stack.stop('w1', signal.SIGTERM)
    report['graceful_stop_seconds'] = round(time.monotonic() - t, 2)
    states = _job_states(stack, ids)
    report['running_after_graceful_stop'] = sum(v[0] == 'running' for v in states.values())

    # 2. Hard kill mid-question: the lease keeps the question until it expires, then another worker takes it.
    stack.start_worker('w2', 'answer')
    before = {k for k, v in _job_states(stack, ids).items() if v[0] == 'running'}
    running = wait_for(lambda s: any(v[0] == 'running' and k not in before for k, v in s.items()), 30)
    stuck = [k for k, v in running.items() if v[0] == 'running']
    killed_at = time.monotonic()
    stack.stop('w2', signal.SIGKILL)
    stack.start_worker('w3', 'answer')
    wait_for(lambda s: all(v[0] in TERMINAL for k, v in s.items() if k not in stuck), 120)
    report['others_done_after_kill_seconds'] = round(time.monotonic() - killed_at, 1)
    final = wait_for(lambda s: all(v[0] in TERMINAL for v in s.values()), 420)
    report['stuck_recovered_after_kill_seconds'] = round(time.monotonic() - killed_at, 1)
    report['killed_in_flight'] = len(stuck)
    report['statuses'] = {s: sum(v[0] == s for v in final.values()) for s in {v[0] for v in final.values()}}
    report['attempts_of_killed'] = [final[k][1] for k in stuck]
    # Every question has exactly one stored answer, and it is right.
    wrong = 0
    for job_id, q, person in asked:
        status, result = stack.call(f'/answers/{job_id}', person)
        text = ' '.join(s['text'] for s in (result or {}).get('answer', {}).get('sentences', []))
        wrong += not (result and result['status'] == 'answered' and q['expected'] in text)
    report['wrong_or_missing'] = wrong
    with stack.admin() as db:
        report['answer_jobs_rows'] = db.execute('SELECT count(*) FROM answer_jobs WHERE id = ANY(%s)', (ids,)).fetchone()[0]
    stack.shutdown()
    failures = []
    if report['running_after_graceful_stop']:
        failures.append('a graceful stop left a question running')
    if wrong:
        failures.append(f'{wrong} questions without a correct answer')
    if report['answer_jobs_rows'] != len(ids):
        failures.append('duplicate or missing jobs')
    report.update(passed=not failures, failures=failures)
    return report


def _counts(db):
    tables = [r[0] for r in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1").fetchall()]
    return {t: db.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in tables}  # nosec B608 - names from the catalog


def backup(stack, *, users=4, seconds_before=15, seconds_after=10):
    """Dump during traffic, restore to a new database, verify it, and serve answers from it."""
    from ruleledger.persistence import audit_export
    from ruleledger_drills.stack import Stack, _url, create_database, role_urls
    stack.start_api()
    stack.start_worker('answer', 'answer')
    pool, stop, report = questions(stack.suite), threading.Event(), {'drill': 'backup'}

    def traffic(person):
        asker = Asker(stack, person)
        while not stop.is_set():
            asker.ask(random.choice(pool), timeout=30)

    threads = [threading.Thread(target=traffic, args=(p,), daemon=True) for p in stack.employees[:users]]
    for t in threads:
        t.start()
    time.sleep(seconds_before)
    dump = stack.dir / 'drill.dump'
    with stack.admin() as db:  # everything answered by now must be in the backup, unchanged
        answered_before = dict(db.execute("SELECT id,result::text FROM answer_jobs WHERE status='answered'").fetchall())
        dump_started = db.execute('SELECT clock_timestamp()').fetchone()[0]
    t = time.monotonic()
    with open(dump, 'wb') as out:  # streamed, so the tools can run inside the database container
        subprocess.run(_pg_tool('pg_dump') + ['--format=custom', '--dbname', _url(stack.admin_url, stack.dbname)], check=True, stdout=out)
    report['dump_seconds'] = round(time.monotonic() - t, 2)
    report['dump_bytes'] = dump.stat().st_size
    time.sleep(seconds_after)
    stop.set()
    for t in threads:
        t.join(40)
    stack.shutdown()
    with stack.admin() as db:
        report['jobs_after_dump_started'] = db.execute('SELECT count(*) FROM answer_jobs WHERE created_at >= %s', (dump_started,)).fetchone()[0]
        source_counts = _counts(db)
        source_policies = db.execute('SELECT count(*) FROM pg_policies').fetchone()[0]
        source_grants = db.execute("SELECT count(*) FROM information_schema.role_table_grants WHERE grantee LIKE 'rl_staging_%%'").fetchone()[0]
        until = dump_started
        audit_source = audit_export.records(db, organization_id=ORG, since=datetime(2000, 1, 1, tzinfo=UTC), until=until)

    restored_name = stack.dbname + '_restore'
    create_database(stack.admin_url, restored_name)
    t = time.monotonic()
    with open(dump, 'rb') as source:
        subprocess.run(_pg_tool('pg_restore') + ['--exit-on-error', '--dbname', _url(stack.admin_url, restored_name)], check=True, stdin=source)
    report['restore_seconds'] = round(time.monotonic() - t, 2)
    import psycopg
    with psycopg.connect(_url(stack.admin_url, restored_name), autocommit=True) as db:
        restored_counts = _counts(db)
        report['policies_equal'] = db.execute('SELECT count(*) FROM pg_policies').fetchone()[0] == source_policies
        report['grants_equal'] = db.execute("SELECT count(*) FROM information_schema.role_table_grants WHERE grantee LIKE 'rl_staging_%%'").fetchone()[0] == source_grants
        restored_answers = dict(db.execute("SELECT id,result::text FROM answer_jobs WHERE status='answered' AND id = ANY(%s)", (list(answered_before),)).fetchall())
        report['answers_before_dump'] = len(answered_before)
        report['answers_identical'] = bool(answered_before) and restored_answers == answered_before
        audit_restored = audit_export.records(db, organization_id=ORG, since=datetime(2000, 1, 1, tzinfo=UTC), until=until)
        report['audit_records'] = len(audit_source)
        report['audit_identical'] = bool(audit_source) and audit_restored == audit_source  # empty on both sides proves nothing
        path = stack.dir / 'audit.jsonl'
        audit_export.write(audit_restored, path, organization_id=ORG, since=datetime(2000, 1, 1, tzinfo=UTC), until=until)
        report['audit_chain_verified'] = audit_export.verify(path) == len(audit_restored)
    # Tables only grow or stay equal between the dump snapshot and the end of traffic; none may be larger in the restore.
    report['tables_larger_in_restore'] = sorted(t for t, n in restored_counts.items() if n > source_counts.get(t, 0))

    # Serve from the restored database with the same restricted roles.
    restored = Stack(stack.admin_url, dbname=restored_name, port=stack.port + 1, model_delay=stack.model_delay, employees=len(stack.employees))
    restored.suite = stack.suite
    restored.write_runtime(role_urls(stack.admin_url, restored_name, {r: _swap(u, restored_name) for r, u in _staging_urls(stack).items()}))
    t = time.monotonic()
    restored.start_api()
    restored.start_worker('answer', 'answer')
    first = Asker(restored, restored.employees[0]).ask(pool[0], timeout=60)
    report['serve_from_restore_seconds'] = round(time.monotonic() - t, 2)
    report['answer_from_restore_correct'] = bool(first.get('correct'))
    restored.shutdown()
    failures = [k for k in ('policies_equal', 'grants_equal', 'answers_identical', 'audit_identical', 'audit_chain_verified', 'answer_from_restore_correct')
                if not report[k]]
    if report['tables_larger_in_restore']:
        failures.append('tables_larger_in_restore')
    report.update(passed=not failures, failures=failures)
    return report


def _pg_tool(name):
    """pg_dump/pg_restore must match the server's major version. RULELEDGER_DRILL_PG_EXEC runs them elsewhere,
    e.g. "docker exec -i <container>" to use the database container's own tools (as CI does)."""
    import os
    import shlex
    return shlex.split(os.environ.get('RULELEDGER_DRILL_PG_EXEC', '')) + [name]


def _staging_urls(stack):
    """Role URLs keyed by staging role name, as role_urls expects."""
    from ruleledger_drills.stack import ROLE_KEYS
    return {role: stack.urls[key] for key, role in ROLE_KEYS.items()}


def _swap(url, dbname):
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    info = conninfo_to_dict(url)
    info['dbname'] = dbname
    return make_conninfo(**info)


def write_report(report, out):
    out.mkdir(parents=True, exist_ok=True)
    (out / f"drill-{report['drill']}.json").write_text(json.dumps(report, indent=2, default=str) + '\n')
    return report
