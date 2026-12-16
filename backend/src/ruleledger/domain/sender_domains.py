"""Which senders a mail source accepts (M41, ADR-115).

A mailbox connection reads one folder or label that an administrator approved. Owners can narrow it further to mail
from named domains (a client's `client.com`, subdomains included), so unrelated mail in the same folder is never
downloaded. The From header is what the sender wrote: this is a scope filter, not proof of who sent it. Triage's
rules still label mail that failed DMARC as a spoof, and spoofs are never extracted (ADR-068).
"""

import re
from email.utils import getaddresses

MAX_DOMAINS = 50
_DOMAIN = re.compile(r'^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$')


class SenderDomainsInvalid(ValueError):
    pass


def normalize(domains) -> tuple[str, ...]:
    """A clean, sorted list: lower case, no '@', no duplicates. An empty list means every sender."""
    if domains is None:
        return ()
    if not isinstance(domains, (list, tuple)):
        raise SenderDomainsInvalid('List sender domains, like client.com')
    out = sorted({d.strip().lower().lstrip('@').rstrip('.') for d in domains if isinstance(d, str) and d.strip()})
    if len(out) > MAX_DOMAINS:
        raise SenderDomainsInvalid(f'List at most {MAX_DOMAINS} sender domains')
    if not all(_DOMAIN.match(d) for d in out):
        raise SenderDomainsInvalid('A sender domain is not valid. Use the part after @, like client.com')
    return tuple(out)


def allowed(domain: str | None, domains) -> bool:
    """True when there is no filter, or the domain is listed or a subdomain of one listed."""
    if not domains:
        return True
    if not isinstance(domain, str) or not domain:
        return False
    domain = domain.lower().rstrip('.')
    return any(domain == d or domain.endswith('.' + d) for d in domains)


def domain_of(from_header) -> str | None:
    """The domain of a From header with exactly one address; None for anything else."""
    if not isinstance(from_header, str) or not from_header.strip() or len(from_header) > 2000:
        return None
    addresses = [a for _, a in getaddresses([from_header]) if a]
    if len(addresses) != 1 or addresses[0].count('@') != 1:
        return None
    domain = addresses[0].rsplit('@', 1)[1].strip().lower().rstrip('.')
    return domain if _DOMAIN.match(domain) else None
