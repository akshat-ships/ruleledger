"""Synthetic staging HTTP smoke test. Never emits access tokens or response bodies."""

from datetime import UTC,datetime
import json
from time import monotonic,sleep
from urllib.error import HTTPError
from urllib.request import Request,urlopen

from ruleledger.staging import API_DIR,RULE,WORKSPACE,_enabled


def run():
    _enabled()
    tokens=json.loads((API_DIR/'tokens.json').read_text())
    base='http://127.0.0.1:8000/v1/workspaces/'+WORKSPACE
    def call(path,who,body=None):
        headers={'Authorization':'Bearer '+tokens[who]}
        if body is not None:headers['Content-Type']='application/json'
        req=Request(base+path,headers=headers,data=json.dumps(body).encode() if body is not None else None)
        try:
            with urlopen(req,timeout=15) as res:return json.load(res)
        except HTTPError as exc:
            raise RuntimeError(f'Synthetic HTTP check failed: {exc.code} {path.split("/")[1]}') from None
    def until(fn,predicate):
        deadline=monotonic()+90
        while monotonic()<deadline:
            value=fn()
            if predicate(value):return value
            sleep(1)
        raise RuntimeError('Synthetic staging did not progress')
    with urlopen('http://127.0.0.1:8000/',timeout=5) as response:
        assert b'Ruleledger' in response.read(10000)
    upload={'title':'Synthetic draft','media_type':'text/plain','content':'Unapproved synthetic material.','request_key':'synthetic-upload','authorized':True}
    queued=call('/governance/uploads','owner',upload)
    assert queued['status']=='quarantined' and call('/governance/uploads','owner',upload)==queued
    assert any(r['upload_id']==queued['upload_id'] and 'content' not in r and 'payload' not in r for r in call('/governance/uploads','owner')['uploads'])
    try:
        call('/governance/uploads','employee',upload)
    except RuntimeError as exc:
        assert '404' in str(exc)
    else:
        raise RuntimeError('Employee upload access was not denied')
    proposals=until(lambda:call('/governance/proposals','owner'),lambda r:bool(r['proposals']))['proposals']
    proposal=next(p for p in proposals if p['statement']==RULE)
    inventory=call('/governance/source-revisions','owner')['revisions']
    assert any(r['source_id']==proposal['source_id'] and r['revision_id']==proposal['revision_id'] and r['parse_status']=='parsed' and r['extraction_status']=='ready' for r in inventory)
    try:
        call('/governance/source-revisions','employee')
    except RuntimeError as exc:
        assert '404' in str(exc)
    else:
        raise RuntimeError('Employee inventory access was not denied')
    claim=call('/governance/catalog','owner',{'topic':'People operations','label':'Annual leave carry-forward','applicability':{}})['claim_id']
    candidate=call(f"/governance/proposals/{proposal['proposal_id']}/candidate",'owner',{
        'claim_id':claim,'confirmed_statement':RULE,'valid_from':'2026-01-01T00:00:00Z','reviewer_id':'reviewer','rationale':'Synthetic fixture review'})['candidate_id']
    preview=call(f'/governance/candidates/{candidate}','reviewer')
    approved=call(f'/governance/candidates/{candidate}/decision','reviewer',{'decision_digest':preview['decision_digest'],'approve':True,'rationale':'Synthetic evidence confirmed'})
    assert approved['publication_id']
    body={'request_key':'staging-smoke','question':'What is the annual leave carry-forward cap?','valid_at':'2026-11-26T00:00:00Z','known_at':datetime.now(UTC).isoformat()}
    job=call('/answers','employee',body)['job_id']
    result=until(lambda:call(f'/answers/{job}','employee'),lambda r:r['status'] not in ('queued','running'))
    assert result['status']=='answered' and result['answer']['sentences'][0]['text']==RULE
    assert result['answer']['sentences'][0]['citations'][0]['evidence']
    assert any(j['job_id']==job for j in call('/answers','employee')['jobs'])
    try:
        call(f'/answers/{job}','owner')
    except RuntimeError as exc:
        assert '404' in str(exc)
    else:
        raise RuntimeError('Cross-identity answer access was not denied')
    # The separately provisioned release role must accept only an approved fixture.
    listing=until(lambda:call('/governance/uploads','owner'),lambda r:any(x['title']=='Synthetic release fixture' and x['scan_job_status']=='clean' for x in r['uploads']))
    assert listing['release_enabled']
    fixture=next(r for r in listing['uploads'] if r['title']=='Synthetic release fixture')
    path=f"/governance/uploads/{fixture['upload_id']}"
    receipt=fixture['receipt_id']
    release_body={'receipt_id':receipt,'authorized':True,'reviewer_access':True}
    try:
        call(path+'/release','owner',release_body)
    except RuntimeError as exc:
        assert '404' in str(exc)
    else:
        raise RuntimeError('Unapproved release was not denied')
    call(path+'/assignment','owner',{'reviewer_id':'reviewer','authorized':True})
    assert call(path+f'/reviews/{receipt}','reviewer')['content']=='Synthetic admission workflow only.'
    call(path+f'/reviews/{receipt}/decision','reviewer',{'approved':True,'rationale':'Synthetic fixture only'})
    try:
        call(path+'/release','reviewer',release_body)
    except RuntimeError as exc:
        assert '404' in str(exc)
    else:
        raise RuntimeError('Non-owner release was not denied')
    released=call(path+'/release','owner',release_body)
    assert released['status']=='released' and call(path+'/release','owner',release_body)==released
    until(lambda:call('/governance/source-revisions','owner'),lambda r:any(x['source_id']==released['source_id'] and x['parse_status']=='parsed' for x in r['revisions']))
    # Exercise the same independent per-file requests used by the browser batch.
    from base64 import b64encode
    batch_text={'title':'Synthetic batch text','media_type':'text/plain','content':'Fictional batch document.','request_key':'batch-text','authorized':True}
    batch_binary={'title':'Synthetic batch header fixture','media_type':'application/pdf','payload_base64':b64encode(b'%PDF-1.7\nsynthetic header fixture, not a real PDF').decode(),'request_key':'batch-binary','authorized':True}
    text_result=call('/governance/uploads','owner',batch_text)
    binary_result=call('/governance/uploads/binary','owner',batch_binary)
    assert text_result['upload_id']!=binary_result['upload_id']
    assert call('/governance/uploads/binary','owner',batch_binary)==binary_result
    rows=call('/governance/uploads','owner')['uploads']
    assert all(any(r['upload_id']==item['upload_id'] and r['status']=='quarantined' and r['scan_job_status']!='not_queued' for r in rows) for item in (text_result,binary_result))
    from hashlib import sha256
    from urllib.parse import quote
    payload=b'%PDF-1.7\nfictional multipart header fixture'
    meta={'title':'Synthetic multipart fixture','media_type':'application/pdf','request_key':'staging-multipart','authorized':True,'size_bytes':len(payload),'content_sha256':sha256(payload).hexdigest()}
    path='/governance/uploads/multipart'
    def raw_request(suffix,method,headers=None,data=None):
        req=Request(base+path+suffix,method=method,headers={'Authorization':'Bearer '+tokens['owner'],**(headers or {})},data=data)
        with urlopen(req,timeout=15) as res:return json.load(res)
    started=raw_request('','POST',{'X-Ruleledger-Upload-Metadata':quote(json.dumps(meta),safe='')})
    upload_path='/'+started['upload_id']
    assert started['received_parts']==[]
    received=raw_request(upload_path+'/parts/0','PUT',{'Content-Type':'application/octet-stream','X-Ruleledger-Part-Bytes':str(len(payload)),'X-Ruleledger-Part-SHA256':sha256(payload).hexdigest()},payload)
    assert received['received_parts']==[0]
    assert raw_request(upload_path,'GET')['received_parts']==[0]
    result=raw_request(upload_path+'/complete','POST')
    assert result['status']=='quarantined' and raw_request(upload_path+'/complete','POST')==result
    print('Synthetic staging smoke passed: source, extraction, approval, answer, identity isolation, manual release, batch and multipart admission')


if __name__=='__main__':
    run()
