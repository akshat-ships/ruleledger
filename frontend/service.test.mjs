import test from 'node:test';
import assert from 'node:assert/strict';
import {ApiService,DemoService} from './service.mjs';
import {UploadBatch,MAX_BATCH_FILES,MAX_BATCH_BYTES} from './bulk.mjs';
import {prepareConsentRedirect,takeConsentCallback,CONSENT_KEY} from './microsoft-consent.mjs';

const question={request_key:'one',question:'How many annual leave days can I carry forward?',valid_at:'2026-11-26T00:00:00Z',known_at:'2026-11-26T00:00:00Z',context:{}};

test('consent redirect retains only session metadata and callback is one-shot',()=>{
  const data=new Map(),storage={setItem:(k,v)=>data.set(k,v),getItem:k=>data.get(k),removeItem:k=>data.delete(k)};
  const request='11111111-1111-4111-8111-111111111111',session='22222222-2222-4222-8222-222222222222',tenant='33333333-3333-4333-8333-333333333333';
  const origin='https://ruleledger.example';
  const url=`https://login.microsoftonline.com/${tenant}/oauth2/v2.0/authorize?response_type=code&redirect_uri=${encodeURIComponent(origin+'/microsoft-callback.html')}&state=synthetic-state`;
  assert.throws(()=>prepareConsentRedirect({session_id:session,authorization_url:url.replace('login.microsoftonline.com','other.example')},'finance',request,origin,storage,0));
  assert.equal(prepareConsentRedirect({session_id:session,authorization_url:url},'finance',request,origin,storage,0),url);
  assert.deepEqual(JSON.parse(data.get(CONSENT_KEY)),{workspace:'finance',request,session,expires:600000});
  assert.deepEqual(takeConsentCallback('?state=synthetic-state&code=synthetic-code',storage,1),{workspace:'finance',request,session,response:{state:'synthetic-state',code:'synthetic-code'}});
  assert.throws(()=>takeConsentCallback('?state=synthetic-state&code=synthetic-code',storage,1));
  prepareConsentRedirect({session_id:session,authorization_url:url},'finance',request,origin,storage,0);
  assert.throws(()=>takeConsentCallback('?state=a&state=b&code=c',storage,1));
  assert.equal(data.size,0);
});

test('employee consent uses authenticated same-origin API and code only in POST body',async()=>{
  const calls=[];const api=new ApiService('finance','synthetic-token',async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>({available:true,status:'consent_recorded'})};});
  await api.microsoftConsentAvailability('request');await api.beginMicrosoftConsent('request');
  await api.completeMicrosoftConsent('request','session',{state:'state',code:'code'});
  assert.equal(calls[0].url,'/v1/workspaces/finance/microsoft-consent/request/availability');
  assert.equal(calls[1].options.method,'POST');
  assert.equal(calls[2].url,'/v1/workspaces/finance/microsoft-consent/request/sessions/session/complete');
  assert.deepEqual(JSON.parse(calls[2].options.body),{state:'state',code:'code'});
  assert.equal(calls[2].options.redirect,'error');
});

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

test('connector admin review is same-origin and demo authority is disabled',async()=>{
  const calls=[];const api=new ApiService('admissions','synthetic-token',async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>({status:'awaiting_broker_validation'})};});
  const body={approved:true,consent_verified:true,collection_verified:true,identity_mapping_verified:true};
  await api.microsoftAdminReviews();await api.decideMicrosoftAdmin('r1',body);
  assert.equal(calls[0].url,'/v1/workspaces/admissions/governance/microsoft-admin-reviews');
  assert.equal(calls[1].url,calls[0].url+'/r1');assert.deepEqual(JSON.parse(calls[1].options.body),body);
  assert.equal((await new DemoService().microsoftAdminReviews()).enabled,false);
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

const fixtureFile=(name,bytes)=>({name,size:bytes.length,arrayBuffer:async()=>Uint8Array.from(bytes).buffer});
const textFile=(name,text)=>fixtureFile(name,new TextEncoder().encode(text));

test('bulk upload preserves exact per-file identity across partial failure and retry',async()=>{
  let sequence=0;
  const batch=new UploadBatch([textFile('first.txt','Fictional policy'),fixtureFile('second.pdf',[37,80,68,70,45,0,255]),textFile('unsupported.exe','fixture')],{binaryEnabled:true,keyFactory:()=>`batch-${++sequence}`});
  const calls=[];let fail=true;
  const service={upload:async body=>{calls.push(body);return {upload_id:'u1',status:'quarantined'};},binaryUploadMultipart:async (body,bytes)=>{calls.push({...body,bytes});if(fail)throw Error('connection lost');return {upload_id:'u2',status:'quarantined'};}};
  await assert.rejects(batch.submit(service));assert.equal(calls.length,0);
  await batch.submit(service,{authorized:true});
  assert.deepEqual(batch.rows.map(r=>r.status),['submitted','failed','invalid']);
  fail=false;await batch.submit(service,{authorized:true});
  assert.deepEqual(batch.rows.map(r=>r.status),['submitted','submitted','invalid']);
  assert.equal(calls.length,3);assert.equal(calls[1].request_key,calls[2].request_key);
  assert.deepEqual(Buffer.from(calls[2].bytes),Buffer.from([37,80,68,70,45,0,255]));
});

test('raw upload carries exact binary body and integrity metadata',async()=>{
  const bytes=Uint8Array.from([37,80,68,70,45,0,255]);
  const calls=[];
  const api=new ApiService('people ops','synthetic-token',async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>({upload_id:'u',status:'quarantined'})};});
  await api.binaryUploadRaw({title:'Policy — नमस्ते',media_type:'application/pdf',request_key:'raw-1',authorized:true},bytes);
  const {url,options}=calls[0];const meta=JSON.parse(decodeURIComponent(options.headers['X-Ruleledger-Upload-Metadata']));
  assert.equal(url,'/v1/workspaces/people%20ops/governance/uploads/stream');
  assert.deepEqual(options.body,bytes);assert.equal(options.headers['Content-Type'],'application/octet-stream');
  assert.equal(meta.size_bytes,bytes.length);assert.equal(meta.title,'Policy — नमस्ते');
  assert.match(meta.content_sha256,/^[a-f0-9]{64}$/);assert.equal(options.redirect,'error');
});

test('multipart client skips acknowledged parts and completes exact original',async()=>{
  const bytes=new Uint8Array(262145);bytes[262144]=42;
  const calls=[];const api=new ApiService('admissions','synthetic-token',async(url,options)=>{calls.push({url,options});return {ok:true,json:async()=>calls.length===1?{upload_id:'u1',status:'pending',size_bytes:bytes.length,part_size:262144,received_parts:[0]}:calls.length===2?{status:'pending',received_parts:[0,1]}:{upload_id:'u1',status:'quarantined'}};});
  const result=await api.binaryUploadMultipart({title:'Fixture',media_type:'application/pdf',request_key:'parts',authorized:true},bytes);
  assert.equal(result.status,'quarantined');assert.equal(calls.length,3);
  assert.match(calls[1].url,/\/parts\/1$/);assert.equal(calls[1].options.method,'PUT');assert.deepEqual(calls[1].options.body,Uint8Array.of(42));
  assert.match(calls[2].url,/\/complete$/);
});

test('bulk limits, binary feature gate and pause between files',async()=>{
  const file=textFile('a.txt','fixture');
  assert.throws(()=>new UploadBatch(Array(MAX_BATCH_FILES+1).fill(file)));
  assert.throws(()=>new UploadBatch([{name:'a.pdf',size:MAX_BATCH_BYTES+1}]));
  const disabled=new UploadBatch([fixtureFile('a.pdf',[37,80,68,70,45])],{keyFactory:()=> 'key'});
  assert.equal(disabled.rows[0].status,'invalid');
  let sequence=0,active=true;
  const batch=new UploadBatch([file,textFile('b.md','fixture two')],{keyFactory:()=>`k-${++sequence}`});
  const service={upload:async()=>{active=false;return {upload_id:'u',status:'quarantined'};}};
  await batch.submit(service,{authorized:true,shouldContinue:()=>active});
  assert.deepEqual(batch.rows.map(r=>r.status),['submitted','pending']);
  active=true;await batch.submit(service,{authorized:true,shouldContinue:()=>active});
  assert.deepEqual(batch.rows.map(r=>r.status),['submitted','submitted']);
});

test('communication formats use the reviewed binary path',()=>{
  const files=['mail.eml','call.vtt','call.srt','chat.json','policy.html'].map(name=>textFile(name,'fixture'));
  const batch=new UploadBatch(files,{binaryEnabled:true,keyFactory:()=> 'key'});
  assert.deepEqual(batch.rows.map(r=>[r.type,r.binary,r.status]),[['message/rfc822',true,'pending'],['text/vtt',true,'pending'],
    ['application/x-subrip',true,'pending'],['application/json',true,'pending'],['text/html',true,'pending']]);
  assert.equal(new UploadBatch([textFile('mail.eml','x')],{keyFactory:()=> 'key'}).rows[0].status,'invalid');
});
