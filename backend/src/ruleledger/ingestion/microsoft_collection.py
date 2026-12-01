"""Read-only evidence that the explicitly selected drive can be accessed.

Success is not proof that the app lacks broader grants. The approved deployment
must independently attest the selected permissions and exact resource assignment.
"""

from urllib.parse import urlsplit
from datetime import datetime, timezone

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_transport import MicrosoftGraphReader, https_request
from ruleledger.persistence.microsoft_consent import Registration, current_cohort
from ruleledger.persistence.connector_activation import ActivationProof


def verify_selected_collection(registration,*,token_source,enabled=False,request=https_request):
    if enabled is not True or not isinstance(registration,Registration) or getattr(token_source,'tenant_id',None)!=registration.tenant_id:
        raise ConnectorRejected('Selected collection verification unavailable')
    if registration.identity_issuer!=f'https://login.microsoftonline.com/{registration.tenant_id}/v2.0':
        raise ConnectorRejected('Selected collection issuer mismatch')
    try:
        reader=MicrosoftGraphReader(drive_id=registration.collection_id,token_source=token_source,
                                    download_hosts=frozenset(),enabled=True,request=request)
        path=f'/v1.0/drives/{registration.collection_id}/root/delta'
        response=reader.get_json('https://graph.microsoft.com'+path+'?token=latest')
        link=response.get('@odata.deltaLink')
        if response.get('value')!=[] or response.get('@odata.nextLink') or not isinstance(link,str) or len(link)>8192:
            raise ValueError()
        url=urlsplit(link)
        if (url.scheme,url.netloc,url.path)!=('https','graph.microsoft.com',path) or not url.query or url.fragment:
            raise ValueError()
        # Never use the probe checkpoint for the initial backfill: it would skip older documents.
        return True
    except Exception:
        raise ConnectorRejected('Selected collection verification unavailable') from None


def activation_verifier(registration,*,connection_factory,token_source,verify_policy,enabled=False,request=https_request):
    """Produce a Gate A verifier only from an explicitly approved deployment policy.

    ``verify_policy`` is the trusted external consent/selected-grant verifier, not
    the Graph probe or a client checkbox. A live implementation is not supplied.
    """
    if enabled is not True or not isinstance(registration,Registration) or not callable(connection_factory) or not callable(verify_policy):
        raise ConnectorRejected('Activation verifier disabled')
    reg=registration
    def verify(org,workspace,request_id,collection):
        if (org,workspace,request_id,collection)!=(reg.organization_id,reg.workspace_id,reg.request_id,reg.collection_id):
            raise ConnectorRejected('Activation verifier scope mismatch')
        if verify_policy(reg) is not True:
            raise ConnectorRejected('Approved resource policy unavailable')
        verify_selected_collection(reg,token_source=token_source,enabled=True,request=request)
        with connection_factory() as conn,conn.transaction(),conn.cursor() as cur:
            employees=current_cohort(cur,reg)
        return ActivationProof(org,workspace,request_id,collection,reg.tenant_id,reg.registration_id,
                               reg.identity_issuer,employees,datetime.now(timezone.utc))
    return verify
