// Only opaque session metadata is temporarily retained across the provider redirect.
export const CONSENT_KEY='ruleledger.microsoft.pending';
export const CALLBACK_PATH='/microsoft-callback.html';
const uuid=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i;

export function prepareConsentRedirect(result,workspace,request,origin,storage,now=Date.now()){
  if(typeof workspace!=='string'||!workspace.trim()||workspace.length>512||!uuid.test(request)||!uuid.test(result?.session_id))throw new Error('Invalid consent session.');
  const url=new URL(result.authorization_url);
  if(url.origin!=='https://login.microsoftonline.com'||url.username||url.password||url.hash||
      !/^\/[a-f0-9-]{36}\/oauth2\/v2\.0\/authorize$/i.test(url.pathname)||
      url.searchParams.get('redirect_uri')!==origin+CALLBACK_PATH||url.searchParams.get('response_type')!=='code'||
      !url.searchParams.get('state'))throw new Error('Invalid Microsoft consent destination.');
  storage.setItem(CONSENT_KEY,JSON.stringify({workspace,request,session:result.session_id,expires:now+600000}));
  return url.href;
}

export function takeConsentCallback(search,storage,now=Date.now()){
  const raw=storage.getItem(CONSENT_KEY);
  storage.removeItem(CONSENT_KEY);
  const params=new URLSearchParams(search);
  let pending;
  try{pending=JSON.parse(raw);}catch{throw new Error('Consent session unavailable. Restart from Ruleledger.');}
  if(!pending||typeof pending.workspace!=='string'||!pending.workspace.trim()||pending.workspace.length>512||
      !uuid.test(pending.request)||!uuid.test(pending.session)||!Number.isFinite(pending.expires)||pending.expires<=now||
      params.has('error')||params.getAll('state').length!==1||params.getAll('code').length!==1)
    throw new Error('Consent session unavailable. Restart from Ruleledger.');
  const state=params.get('state'),code=params.get('code');
  if(!state||state.length>1024||!code||code.length>16384)throw new Error('Consent response unavailable.');
  return {workspace:pending.workspace,request:pending.request,session:pending.session,response:{state,code}};
}
