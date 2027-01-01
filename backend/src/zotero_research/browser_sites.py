"""Shared website matching for browser routing and full-text checks."""

import re
from urllib.parse import urlsplit

SITES = {"cnki.net": "知网", "webofscience.com": "Web of Science"}
PUBLIC_SITES = {
    "wikipedia.org": "维基百科",
    "researchgate.net": "ResearchGate",
    "arxiv.org": "arXiv",
}


def host_matches(host, domain):
    return host == domain or host.endswith("." + domain)


def site_domain(url):
    host = (urlsplit(url).hostname or "").lower()
    return next(
        (domain for domain in (*SITES, *PUBLIC_SITES) if host_matches(host, domain)),
        host.removeprefix("www."),
    )


def requested_domains(question):
    found = []
    for pattern, domain in (
        (r"知网|(?<![a-z])CNKI(?![a-z])", "cnki.net"),
        (r"(?<![a-z])WoS(?![a-z])|Web\s+of\s+Science", "webofscience.com"),
        (
            r"(?<![a-z])(?:Taylor|Tylor)\s*(?:&|and)?\s*Francis(?![a-z])|(?<![a-z])tandfonline(?![a-z])",
            "tandfonline.com",
        ),
        (r"(?:华中科技大学|华科)图书馆", "lib.hust.edu.cn"),
        (r"维基百科|\bWikipedia\b", "wikipedia.org"),
        (r"(?<![a-z])researchgate(?![a-z])", "researchgate.net"),
        (r"(?<![a-z])arxiv(?![a-z])", "arxiv.org"),
    ):
        for match in re.finditer(pattern, question, re.I):
            if re.search(
                r"(?:不要|不用|不在|无需)(?:在|去)?\s*$",
                question[max(0, match.start() - 6) : match.start()],
            ):
                continue
            found.append(domain)
            break
    for url in re.findall(r"https://[^\s<>\]）)]+", question):
        domain = site_domain(url.rstrip("。，；,;"))
        if domain:
            found.append(domain)
    return list(dict.fromkeys(found))
