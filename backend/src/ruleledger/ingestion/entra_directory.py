"""Read the people (and chosen groups) of one Microsoft Entra tenant with the app's own token (M37, ADR-113).

Application permissions, granted once by a tenant administrator: `User.Read.All` (people, their department, job
title and manager) and `GroupMember.Read.All` (members of the groups an administrator picks for workspace roles).
Read only; nothing is written to Microsoft. Only members of the tenant are returned: guests (`userType` Guest) are
left out, as they are for Teams channels. Every page continuation must stay on the same Graph path, and sizes are
capped so a misconfigured tenant cannot exhaust the service.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import quote, urlsplit

from ruleledger.ingestion.connector_contract import ConnectorRejected
from ruleledger.ingestion.microsoft_conversations import GRAPH, guid
from ruleledger.ingestion.microsoft_drive import GraphError
from ruleledger.ingestion.microsoft_transport import ScopedGraphReader, https_request

USER_FIELDS = 'id,displayName,givenName,surname,mail,userPrincipalName,department,jobTitle,accountEnabled,userType'
PAGE = 100
MAX_PAGES = 600          # 60,000 people
MAX_GROUP_PAGES = 200    # 20,000 members per group
MAX_SEARCH = 25


class DirectoryUnavailable(ConnectorRejected):
    """Microsoft refused or could not answer; the message is a fixed text safe to show an administrator."""


@dataclass(frozen=True, slots=True)
class DirectoryUser:
    object_id: str
    user_name: str
    display_name: str | None
    given_name: str | None
    family_name: str | None
    email: str | None
    department: str | None
    job_title: str | None
    manager_id: str | None
    enabled: bool


def _clean(value, limit):
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())
    return value[:limit] if value else None


def _refusal(exc: GraphError, what: str) -> DirectoryUnavailable:
    if exc.status in (401, 403):
        return DirectoryUnavailable(f'Microsoft refused to list {what}: grant the app {"User.Read.All" if what == "people" else "GroupMember.Read.All"} '
                                    'as an application permission, with admin consent')
    if exc.status == 404:
        return DirectoryUnavailable(f'Microsoft could not find those {what}')
    if exc.status == 429:
        return DirectoryUnavailable('Microsoft is limiting requests; the next sync will try again')
    return DirectoryUnavailable('Microsoft did not answer; the next sync will try again')


class EntraDirectory:
    """Users and selected groups of one tenant. Nothing calls Microsoft on construction."""

    def __init__(self, *, tenant_id, token_source, enabled=False, request=https_request):
        if enabled is not True or getattr(token_source, 'tenant_id', None) != guid(tenant_id):
            raise ConnectorRejected('Directory reading disabled or tenant mismatch')
        self.tenant_id = guid(tenant_id)
        self._reader = ScopedGraphReader(prefixes=('/v1.0/users', '/v1.0/groups'), token_source=token_source, enabled=True, request=request)

    def _pages(self, url, path, limit, what):
        for _ in range(limit):
            try:
                page = self._reader.get_json(url)
            except GraphError as exc:
                raise _refusal(exc, what) from None
            if not isinstance(page, dict) or not isinstance(page.get('value'), list):
                raise DirectoryUnavailable('Microsoft sent an unexpected answer')
            yield page['value']
            url = page.get('@odata.nextLink')
            if url is None:
                return
            p = urlsplit(url) if isinstance(url, str) else None
            if p is None or (p.scheme, p.netloc, p.path) != ('https', 'graph.microsoft.com', path):
                raise DirectoryUnavailable('Microsoft sent a continuation outside the directory')
        raise DirectoryUnavailable(f'Too many {what} for one sync')

    def users(self) -> list[DirectoryUser]:
        """Every member account in the tenant (enabled or not), with its manager's object ID."""
        url = f'{GRAPH}/v1.0/users?$select={USER_FIELDS}&$expand=manager($select=id)&$top={PAGE}'
        found: dict[str, DirectoryUser] = {}
        for batch in self._pages(url, '/v1.0/users', MAX_PAGES, 'people'):
            for item in batch:
                if not isinstance(item, dict) or item.get('userType', 'Member') != 'Member':
                    continue  # guests and anything that is not a person in this tenant
                try:
                    object_id = guid(item.get('id'))
                except ConnectorRejected:
                    continue
                user_name = _clean(item.get('userPrincipalName'), 256)
                if user_name is None or '#EXT#' in user_name:
                    continue
                manager = item.get('manager') if isinstance(item.get('manager'), dict) else None
                try:
                    manager_id = guid(manager.get('id')) if manager else None
                except ConnectorRejected:
                    manager_id = None
                email = _clean(item.get('mail'), 320)
                found[object_id] = DirectoryUser(
                    object_id=object_id, user_name=user_name, display_name=_clean(item.get('displayName'), 256),
                    given_name=_clean(item.get('givenName'), 128), family_name=_clean(item.get('surname'), 128),
                    email=email if email and '@' in email else None, department=_clean(item.get('department'), 128),
                    job_title=_clean(item.get('jobTitle'), 128), manager_id=manager_id if manager_id != object_id else None,
                    enabled=item.get('accountEnabled') is not False)
        return list(found.values())

    def group(self, group_id) -> dict:
        group_id = guid(group_id)
        try:
            data = self._reader.get_json(f'{GRAPH}/v1.0/groups/{group_id}?$select=id,displayName')
        except GraphError as exc:
            raise _refusal(exc, 'groups') from None
        name = _clean(data.get('displayName'), 256) if isinstance(data, dict) else None
        if not isinstance(data, dict) or data.get('id') != group_id or name is None:
            raise DirectoryUnavailable('Microsoft sent an unexpected group')
        return {'id': group_id, 'name': name}

    def group_members(self, group_id) -> set[str]:
        """Object IDs of the group's user members, including members of nested groups."""
        group_id = guid(group_id)
        path = f'/v1.0/groups/{group_id}/transitiveMembers/microsoft.graph.user'
        members = set()
        for batch in self._pages(f'{GRAPH}{path}?$select=id&$top={PAGE}', path, MAX_GROUP_PAGES, 'group members'):
            for item in batch:
                try:
                    members.add(guid(item.get('id') if isinstance(item, dict) else None))
                except ConnectorRejected:
                    continue
        return members

    def search_groups(self, text) -> list[dict]:
        """Groups whose name starts with `text` (an administrator choosing which groups to bring in)."""
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 100 or re.search(r'[\x00-\x1f]', text):
            raise ConnectorRejected('Search text must be 1 to 100 characters')
        term = quote(text.strip().replace("'", "''"), safe='')
        url = f"{GRAPH}/v1.0/groups?$select=id,displayName,description&$filter=startswith(displayName,'{term}')&$top={MAX_SEARCH}"
        try:
            page = self._reader.get_json(url)
        except GraphError as exc:
            raise _refusal(exc, 'groups') from None
        out = []
        for item in page.get('value', []) if isinstance(page, dict) else []:
            try:
                out.append({'id': guid(item.get('id')), 'name': _clean(item.get('displayName'), 256) or '(no name)',
                            'description': _clean(item.get('description'), 300)})
            except (ConnectorRejected, AttributeError):
                continue
        return out[:MAX_SEARCH]
