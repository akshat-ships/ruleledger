// Same-origin API only. Access tokens are held in memory and never persisted.
export class ApiService {
  constructor(workspace, token, fetcher = globalThis.fetch) {
    if (!workspace.trim() || !token.trim()) throw new Error('Workspace and approved access token required.');
    this.workspace = workspace; this.token = token; this.fetcher = fetcher;
  }
  async request(path, method = 'GET', body) {
    if (!path.startsWith('/') || path.startsWith('//') || path.includes('..')) throw new Error('Invalid API path.');
    const response = await this.fetcher(`/v1/workspaces/${encodeURIComponent(this.workspace)}${path}`, {
      method, headers: {Authorization: `Bearer ${this.token}`, ...(body === undefined ? {} : {'Content-Type':'application/json'})},
      body: body === undefined ? undefined : JSON.stringify(body), credentials:'omit', cache:'no-store', redirect:'error'
    });
    if (!response.ok) throw new Error(({401:'Session expired or invalid.',404:'This item or action is unavailable for your identity.',409:'This action conflicts with current knowledge.',413:'Upload request is too large.',415:'Unsupported upload format.',422:'Check the request fields.',429:'Workspace request or intake limit reached.'})[response.status] || 'Service unavailable. Try again.');
    return response.json();
  }
  ask(body) { return this.request('/answers','POST',body); }
  result(id) { return this.request(`/answers/${encodeURIComponent(id)}`); }
  history() { return this.request('/answers'); }
  proposals() { return this.request('/governance/proposals'); }
  reviewers() { return this.request('/governance/reviewers'); }
  pending() { return this.request('/governance/pending'); }
  preview(id) { return this.request(`/governance/candidates/${encodeURIComponent(id)}`); }
  stage(id,body) { return this.request(`/governance/proposals/${encodeURIComponent(id)}/candidate`,'POST',body); }
  catalog(body) { return this.request('/governance/catalog','POST',body); }
  decide(id,body) { return this.request(`/governance/candidates/${encodeURIComponent(id)}/decision`,'POST',body); }
  health() { return this.request('/governance/connector-health'); }
  microsoftRequests() { return this.request('/governance/microsoft-onboarding'); }
  requestMicrosoft(body) { return this.request('/governance/microsoft-onboarding','POST',body); }
  microsoftAdminReviews() { return this.request('/governance/microsoft-admin-reviews'); }
  decideMicrosoftAdmin(id,body) { return this.request(`/governance/microsoft-admin-reviews/${encodeURIComponent(id)}`,'POST',body); }
  beginMicrosoftConsent(id) { return this.request(`/microsoft-consent/${encodeURIComponent(id)}/sessions`,'POST'); }
  microsoftConsentAvailability(id) { return this.request(`/microsoft-consent/${encodeURIComponent(id)}/availability`); }
  completeMicrosoftConsent(id,session,body) { return this.request(`/microsoft-consent/${encodeURIComponent(id)}/sessions/${encodeURIComponent(session)}/complete`,'POST',body); }
  sources(offset=0) { return this.request(`/governance/source-revisions?offset=${offset}`); }
  uploads() { return this.request('/governance/uploads'); }
  uploadReservations() { return this.request('/governance/upload-reservations'); }
  upload(body) { return this.request('/governance/uploads','POST',body); }
  binaryUpload(body) { return this.request('/governance/uploads/binary','POST',body); }
  async binaryUploadRaw(body,bytes) {
    if(!(bytes instanceof Uint8Array)||!bytes.length||bytes.length>1048576||body.authorized!==true)throw new Error('Invalid binary upload.');
    const digest=new Uint8Array(await crypto.subtle.digest('SHA-256',bytes));
    const content_sha256=Array.from(digest,b=>b.toString(16).padStart(2,'0')).join('');
    const metadata=encodeURIComponent(JSON.stringify({...body,size_bytes:bytes.length,content_sha256}));
    const response=await this.fetcher(`/v1/workspaces/${encodeURIComponent(this.workspace)}/governance/uploads/stream`,{
      method:'POST',headers:{Authorization:`Bearer ${this.token}`,'Content-Type':'application/octet-stream','X-Ruleledger-Upload-Metadata':metadata},body:bytes,credentials:'omit',cache:'no-store',redirect:'error'});
    if(!response.ok)throw new Error(({401:'Session expired or invalid.',404:'Upload unavailable for your identity.',408:'Upload timed out.',409:'Upload key conflict.',413:'Upload too large.',415:'Unsupported upload encoding.',422:'Check file and metadata.',429:'Intake limit reached.'})[response.status]||'Upload unavailable. Try again.');
    return response.json();
  }
  async binaryUploadMultipart(body,bytes) {
    if(!(bytes instanceof Uint8Array)||!bytes.length||bytes.length>1048576||body.authorized!==true)throw new Error('Invalid binary upload.');
    const hash=async data=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data)),b=>b.toString(16).padStart(2,'0')).join('');
    const metadata=encodeURIComponent(JSON.stringify({...body,size_bytes:bytes.length,content_sha256:await hash(bytes)}));
    const base=`/v1/workspaces/${encodeURIComponent(this.workspace)}/governance/uploads/multipart`;
    const send=async(path,method,headers={},data)=>{const response=await this.fetcher(base+path,{method,headers:{Authorization:`Bearer ${this.token}`,...headers},body:data,credentials:'omit',cache:'no-store',redirect:'error'});if(!response.ok)throw new Error('Multipart upload unavailable; retry with the same file and key.');return response.json();};
    const state=await send('','POST',{'X-Ruleledger-Upload-Metadata':metadata});
    if(['quarantined','released'].includes(state.status))return state;
    if(state.status!=='pending'||state.size_bytes!==bytes.length||state.part_size!==262144||!Array.isArray(state.received_parts)||!state.upload_id)throw new Error('Invalid upload state.');
    const path=`/${encodeURIComponent(state.upload_id)}`;
    for(let i=0;i<Math.ceil(bytes.length/state.part_size);i++){
      if(state.received_parts.includes(i))continue;
      const part=bytes.slice(i*state.part_size,(i+1)*state.part_size);
      await send(`${path}/parts/${i}`,'PUT',{'Content-Type':'application/octet-stream','X-Ruleledger-Part-Bytes':String(part.length),'X-Ruleledger-Part-SHA256':await hash(part)},part);
    }
    return send(`${path}/complete`,'POST');
  }
  async downloadReviewOriginal(id,receipt) {
    const path=`/v1/workspaces/${encodeURIComponent(this.workspace)}/governance/uploads/${encodeURIComponent(id)}/reviews/${encodeURIComponent(receipt)}/original`;
    const response=await this.fetcher(path,{headers:{Authorization:`Bearer ${this.token}`},credentials:'omit',cache:'no-store',redirect:'error'});
    if(!response.ok||response.headers.get('content-type')!=='application/octet-stream')throw new Error('Original unavailable.');
    const blob=await response.blob();if(!blob.size||blob.size>1048576)throw new Error('Invalid original size.');return blob;
  }
  assignUpload(id,body) { return this.request(`/governance/uploads/${encodeURIComponent(id)}/assignment`,'POST',body); }
  uploadReviews() { return this.request('/governance/upload-reviews'); }
  uploadPreview(id,receipt) { return this.request(`/governance/uploads/${encodeURIComponent(id)}/reviews/${encodeURIComponent(receipt)}`); }
  uploadDecision(id,receipt,body) { return this.request(`/governance/uploads/${encodeURIComponent(id)}/reviews/${encodeURIComponent(receipt)}/decision`,'POST',body); }
  releaseUpload(id,body) { return this.request(`/governance/uploads/${encodeURIComponent(id)}/release`,'POST',body); }
  escalate(id,body) { return this.request(`/governance/questions/${encodeURIComponent(id)}/escalation`,'POST',body); }
  question(id) { return this.request(`/governance/questions/${encodeURIComponent(id)}`); }
  resolve(id,body) { return this.request(`/governance/questions/${encodeURIComponent(id)}/resolution`,'POST',body); }
}

export class DemoService {
  async microsoftAdminReviews() { return {enabled:false,requests:[]}; }
  async microsoftRequests() { return {requests:[]}; }
  constructor() {
    this.jobs = new Map(); this.proposalRows = [
      {proposal_id:'P-104',kind:'proposed_change',statement:'Employees may carry forward up to 8 days of annual leave.',source_id:'People policy update',revision_id:'2026.11',locator:'Section 4.2',quote:'Unused annual leave carry-forward is capped at 8 days.',effective_date_hint:'2027-01-01'},
      {proposal_id:'P-105',kind:'procedure',statement:'Expense claims must be submitted within 30 days.',source_id:'Expense procedure',revision_id:'2026.11',locator:'Section 2',quote:'Submit expense claims within 30 days of the transaction.',effective_date_hint:'2026-12-01'}];
    this.candidates = new Map([['C-203',{proposed_statement:'Remote work requests require manager approval.',candidate:['remote-work','Remote work requests require manager approval.','2026-12-01T00:00:00Z',null,'owner',null],evidence:[['Remote work policy','2026.11','Section 3']],applicability:{},overlaps:[],decision_digest:'a'.repeat(64)}]]);
    this.questions = new Map(); this.catalogs = new Map(); this.uploadRows=new Map(); this.sequence=0;
  }
  async ask(body) {
    const existing=[...this.jobs.values()].find(j=>j.request_key===body.request_key);
    if(existing) return {job_id:existing.job_id};
    const id=`DEMO-${++this.sequence}`;
    let text=null, citation=null;
    if (/leave|carry.forward|vacation/i.test(body.question)) {
      const old=body.valid_at.slice(0,10)<'2026-07-01'||body.known_at.slice(0,10)<'2026-07-01';
      const days=old?5:6;
      text=`Employees may carry forward up to ${days} days of unused annual leave into the next calendar year.`;
      citation={version_id:old?'leave-v1':'leave-v2',statement:text,evidence:[{source_id:'Annual Leave Policy',revision_id:old?'2026.01':'2026.07',locator:'Section 4.2'}]};
    } else if (/expense|reimburs/i.test(body.question)) {
      text='Expense claims must be submitted within 45 days of the transaction.';
      citation={version_id:'expense-v1',statement:text,evidence:[{source_id:'Expense Procedure',revision_id:'2026.01',locator:'Section 2'}]};
    }
    const status=text?'answered':'needs_review';
    this.jobs.set(id,{...body,job_id:id,created_at:new Date().toISOString(),status,answer:text?{status:'model_verified',sentences:[{text,citations:[citation]}]}:null});
    return {job_id:id};
  }
  async result(id) { const job=this.jobs.get(id); if(!job) throw new Error('Question unavailable.'); return {status:job.status,...(job.answer?{answer:job.answer}:{})}; }
  async history() { return {jobs:[...this.jobs.values()].reverse().map(({answer,...j})=>j)}; }
  async proposals() { return {proposals:[...this.proposalRows]}; }
  async reviewers() { return {reviewers:[{reviewer_id:'policy-reviewer',role:'reviewer'}]}; }
  async pending() { return {candidates:[...this.candidates.keys()],questions:[...this.questions.keys()]}; }
  async preview(id) { const item=this.candidates.get(id); if(!item) throw new Error('Review unavailable.'); return item; }
  async catalog(body) { const id=`claim-${++this.sequence}`;this.catalogs.set(id,body);return {claim_id:id}; }
  async stage(id,body) {
    const p=this.proposalRows.find(row=>row.proposal_id===id); if(!p) throw new Error('Proposal unavailable.');
    const key=`C-${++this.sequence}`;
    this.candidates.set(key,{proposed_statement:body.confirmed_statement,candidate:[body.claim_id,body.confirmed_statement,body.valid_from,body.valid_to,'owner',body.replaces_version_id],evidence:[[p.source_id,p.revision_id,p.locator]],applicability:{},overlaps:[],decision_digest:'b'.repeat(64)});
    this.proposalRows=this.proposalRows.filter(row=>row.proposal_id!==id);return {candidate_id:key};
  }
  async decide(id,body) { const p=await this.preview(id); if(p.decision_digest!==body.decision_digest) throw new Error('Review changed.');this.candidates.delete(id);return {status:body.approve?'approved':'rejected',publication_id:body.approve?`PUB-${++this.sequence}`:null}; }
  async health() { return {connections:[{connection_id:'S-01',provider:'microsoft-drive',status:'active',last_sync_at:'2026-11-26T11:24:00Z',due_resources:0,sync_failures:0,refresh_failures:0,last_error:null},{connection_id:'S-02',provider:'manual-upload',status:'active',last_sync_at:'2026-11-26T10:02:00Z',due_resources:0,sync_failures:0,refresh_failures:0,last_error:null}]}; }
  async sources(offset=0) { return {revisions:offset?[]:[{source_id:'Annual Leave Policy',revision_id:'2026.11',received_at:'2026-11-26T11:24:00Z',parse_status:'parsed',parse_attempts:1,error_code:null,extraction_status:'ready'},{source_id:'Expense Procedure',revision_id:'2026.11',received_at:'2026-11-26T10:02:00Z',parse_status:'needs_review',parse_attempts:1,error_code:'parse_review_required',extraction_status:'awaiting_parse'}],next_offset:null}; }
  async uploads() { return {uploads:[...this.uploadRows.values()].map(({request_key,signature,...row})=>row).reverse()}; }
  async uploadReservations() { return {reservations:[],storage_enabled:false}; }
  async uploadReviews() { return {reviews:[]}; }
  async upload(body) { const size=new TextEncoder().encode(body.content).length;if(body.authorized!==true||!body.title.trim()||!body.content.trim()||!size||size>65536||!['text/plain','text/markdown'].includes(body.media_type))throw new Error('Invalid text submission.');const signature=JSON.stringify(body);const old=this.uploadRows.get(body.request_key);if(old){if(old.signature!==signature)throw new Error('Upload key conflict.');return {upload_id:old.upload_id,status:'quarantined'};}if(this.uploadRows.size>=50)throw new Error('Quarantine limit reached.');const row={upload_id:`UPLOAD-${++this.sequence}`,title:body.title,media_type:body.media_type,size_bytes:size,submitted_at:new Date().toISOString(),status:'quarantined',request_key:body.request_key,signature};this.uploadRows.set(body.request_key,row);return {upload_id:row.upload_id,status:row.status}; }
  async escalate(id,body) { const j=this.jobs.get(id);if(!body.consent||j?.status!=='needs_review')throw new Error('Explicit consent and unresolved question required.');this.questions.set(id,j);return {status:'assigned'}; }
  async question(id) { const j=this.questions.get(id);if(!j)throw new Error('Question unavailable.');return j; }
  async resolve(id) { this.questions.delete(id);return {status:'resolved'}; }
}
