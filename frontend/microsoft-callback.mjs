import {ApiService} from './service.mjs';
import {takeConsentCallback,CALLBACK_PATH} from './microsoft-consent.mjs';

// Clear the provider's sensitive query immediately, before any API operation.
const search=location.search;
history.replaceState(null,'',CALLBACK_PATH);
const status=document.getElementById('status'),token=document.getElementById('token'),complete=document.getElementById('complete');
let pending=null;
try{
  pending=takeConsentCallback(search,sessionStorage);
  status.textContent='Authenticate as the same workspace employee to record consent.';
  token.disabled=complete.disabled=false;
}catch{status.textContent='Consent session unavailable. Restart from Ruleledger.';}
complete.addEventListener('click',async()=>{
  if(!pending||!token.value.trim())return;
  complete.disabled=token.disabled=true;
  const attempt=pending;pending=null;
  try{
    const api=new ApiService(attempt.workspace,token.value);
    token.value='';
    const result=await api.completeMicrosoftConsent(attempt.request,attempt.session,attempt.response);
    if(result.status!=='consent_recorded')throw new Error('Unavailable');
    status.textContent='Consent recorded. Connection activation is a separate step.';
  }catch{status.textContent='Consent could not be recorded. Return to Ruleledger and start a new consent session.';}
  finally{token.value='';attempt.response.code='';attempt.response.state='';}
});
