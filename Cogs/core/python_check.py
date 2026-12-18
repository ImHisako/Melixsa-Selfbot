"""Check startup requirements without loading Melixsa or its configuration."""

import sys


if __name__ == "__main__":
    if sys.version_info[0] != 3 or sys.version_info < (3, 10):
        sys.exit(1)

    from importlib.util import find_spec

    required = (
        "pyrogram", "websockets", "requests", "pyfiglet", "aiohttp",
        "dns", "phonenumbers", "whois", "PIL",
    )
    if any(find_spec(module) is None for module in required):
        sys.exit(3)
