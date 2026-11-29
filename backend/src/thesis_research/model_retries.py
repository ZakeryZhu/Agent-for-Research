"""Bounded transport recovery and diagnostics without request/credential data."""
import httpx
from openai import APIConnectionError


# Five retries in addition to the initial request. The SDK keeps max_retries=0
# so each physical attempt is visible to the task's time/call/usage accounting.
CONNECTION_RETRY_DELAYS = (1, 2, 4, 8, 16)
HTTP_TRANSPORT_ERRORS = (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError)
CONNECTION_ERRORS = (APIConnectionError, ConnectionError, TimeoutError, *HTTP_TRANSPORT_ERRORS)


def connection_diagnostics(error):
    """Keep causal types and numeric OS codes, never exception text or URLs."""
    chain, seen = [], set()
    current = error
    while current is not None and id(current) not in seen and len(chain) < 6:
        seen.add(id(current))
        entry = {'type': type(current).__name__[:80]}
        for field in ('errno', 'winerror'):
            value = getattr(current, field, None)
            if type(value) is int:
                entry[field] = value
        chain.append(entry)
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return {'connection_error_chain': chain}
