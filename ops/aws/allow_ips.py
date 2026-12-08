"""Turn the window's comma-separated IPv4 addresses into Terraform's CIDR list (ADR-111).

Only plain public IPv4 addresses, 1 to 9 of them, each as a /32; anything else is refused.
"""

import ipaddress
import json
import sys


def cidrs(text: str) -> list:
    addresses = [part.strip() for part in text.split(',') if part.strip()]
    if not 1 <= len(addresses) <= 9:
        raise ValueError('List 1 to 9 addresses')
    out = []
    for value in addresses:
        address = ipaddress.IPv4Address(value)  # refuses ranges, IPv6 and names
        if not address.is_global:
            raise ValueError(f'{value} is not a public address')
        out.append(f'{address}/32')
    return sorted(set(out))


if __name__ == '__main__':
    try:
        print(json.dumps(cidrs(sys.argv[1] if len(sys.argv) > 1 else '')))
    except ValueError as exc:
        sys.exit(str(exc))
