import test from 'node:test';
import assert from 'node:assert/strict';
import {ApiService,DemoService} from './service.mjs';

const question={request_key:'one',question:'How many annual leave days can I carry forward?',valid_at:'2026-11-26T00:00:00Z',known_at:'2026-11-26T00:00:00Z',context:{}};

test('demo temporal questions, idempotency, and abstention',async()=>{
  const service=new DemoService();
  const {job_id}=await service.ask(question);
  assert.equal((await service.ask(question)).job_id,job_id);
  assert.match((await service.result(job_id)).answer.sentences[0].text,/6 days/);
  const old=await service.ask({...question,request_key:'two',valid_at:'2026-05-01T00:00:00Z'});
  assert.match((await service.result(old.job_id)).answer.sentences[0].text,/5 days/);
  const unknown=await service.ask({...question,request_key:'three',question:'Unrelated question'});
  assert.equal((await service.result(unknown.job_id)).status,'needs_review');
  assert.equal((await service.history()).jobs.length,3);
  await assert.rejects(service.escalate(unknown.job_id,{consent:false}));
  await service.escalate(unknown.job_id,{consent:true,reviewer_id:'policy-reviewer'});
  assert.deepEqual((await service.pending()).questions,[unknown.job_id]);
});

test('demo proposal to independent review',async()=>{
  const service=new DemoService();
  const {claim_id}=await service.catalog({topic:'People operations',label:'Leave carry forward',applicability:{}});
  const {candidate_id}=await service.stage('P-104',{claim_id,confirmed_statement:'8 days',valid_from:'2027-01-01T00:00:00Z',reviewer_id:'policy-reviewer',rationale:'Review'});
  assert.equal((await service.proposals()).proposals.length,1);
  const preview=await service.preview(candidate_id);
  await assert.rejects(service.decide(candidate_id,{decision_digest:'stale',approve:true,rationale:'Review'}));
  assert.equal((await service.decide(candidate_id,{decision_digest:preview.decision_digest,approve:true,rationale:'Reviewed'})).status,'approved');
  assert.ok(!(await service.pending()).candidates.includes(candidate_id));
});

test('real API adapter only uses same origin with explicit token and no redirect',async()=>{
  const calls=[];
  const service=new ApiService('people ops','synthetic-token',async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>({job_id:'j'})};});
  assert.equal((await service.ask(question)).job_id,'j');
  assert.equal(calls[0].url,'/v1/workspaces/people%20ops/answers');
  assert.equal(calls[0].options.headers.Authorization,'Bearer synthetic-token');
  assert.equal(calls[0].options.redirect,'error');
  assert.equal(calls[0].options.cache,'no-store');
  await assert.rejects(service.request('//other.example'));
  assert.equal(calls.length,1);
});

test('source inventory uses paginated same-origin endpoint and synthetic rows',async()=>{
  const calls=[];
  const api=new ApiService('admissions','synthetic-token',async(url)=>{calls.push(url);return {ok:true,json:async()=>({revisions:[],next_offset:null})};});
  await api.sources(50);
  assert.deepEqual(calls,['/v1/workspaces/admissions/governance/source-revisions?offset=50']);
  const demo=await new DemoService().sources();
  assert.ok(demo.revisions.some(r=>r.parse_status==='needs_review'));
  assert.ok(demo.revisions.some(r=>r.extraction_status==='ready'));
});

test('quarantine submissions are idempotent and do not enter source inventory',async()=>{
  const demo=new DemoService();
  const body={title:'Draft',media_type:'text/plain',content:'Synthetic draft',request_key:'u1',authorized:true};
  const result=await demo.upload(body);
  assert.deepEqual(await demo.upload(body),result);
  await assert.rejects(demo.upload({...body,content:'different'}));
  await assert.rejects(demo.upload({...body,authorized:false}));
  const rows=(await demo.uploads()).uploads;
  assert.equal(rows.length,1);
  assert.equal(rows[0].status,'quarantined');
  assert.ok(!('content' in rows[0])&&!('signature' in rows[0]));
  assert.ok(!(await demo.sources()).revisions.some(r=>r.source_id===result.upload_id));
});
