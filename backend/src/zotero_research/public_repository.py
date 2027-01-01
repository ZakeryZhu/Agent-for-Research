"""Shared URL checks and bounded reads for public research copies."""

import re
import time
import unicodedata
from urllib.parse import urlsplit

import httpx

# Index URLs are untrusted. Only retrieve open papers from known repositories.
_REPOS = (
    "arxiv.org",
    "www.arxiv.org",
    "export.arxiv.org",
    "aclanthology.org",
    "proceedings.mlr.press",
    "www.jmlr.org",
    "jmlr.org",
    "proceedings.neurips.cc",
    "papers.nips.cc",
    "openreview.net",
    "openaccess.thecvf.com",
    "journals.plos.org",
    "pmc.ncbi.nlm.nih.gov",
    "www.nature.com",
    "www.frontiersin.org",
    "link.springer.com",
    "www.mdpi.com",
    "hal.science",
    "www.jstage.jst.go.jp",
    "cris.unibo.it",
    "archive-ouverte.unige.ch",
    "eprints.whiterose.ac.uk",
    "www.scielo.br",
    "research.rug.nl",
    "pure.mpg.de",
    "repository.ubn.ru.nl",
    "www.cambridge.org",
    "www.erudit.org",
    "zenodo.org",
    "osf.io",
    "pub.aclweb.org",
    "doras.dcu.ie",
    "www.aclweb.org",
    "direct.mit.edu",
    "www.mitpressjournals.org",
    "www.sfu.ca",
    "www.tandfonline.com",
    "tandfonline.com",
    "www.researchgate.net",
    "researchgate.net",
    "periodicos.ufmg.br",
    "www.sciencedirect.com",
    "journals.sagepub.com",
    "onlinelibrary.wiley.com",
    "academic.oup.com",
)
_SERVICES = ("api.semanticscholar.org", "web.archive.org", "archive.org")


def normal(text):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).casefold())


def repository(url):
    if (
        not isinstance(url, str)
        or len(url) > 1200
        or re.search(r"[\s\\#\x00-\x1f]", url)
    ):
        return False
    try:
        x = urlsplit(url)
        return (
            x.scheme in ("http", "https")
            and x.hostname == x.netloc
            and bool(x.path.strip("/"))
            and (
                x.netloc in _REPOS
                or bool(
                    re.fullmatch(
                        r"(?:[a-z0-9-]+\.){1,4}(?:edu|edu\.cn|ac\.uk|ac\.il|ac\.jp|edu\.au|ac\.kr)",
                        x.netloc,
                    )
                )
            )
            and not re.search(
                r"(?i)(?:token|key|signature|auth|session|password)=", x.query
            )
        )
    except ValueError:
        return False


def get(url, check, cap=24 * 1024 * 1024):
    check()
    parts = urlsplit(url)
    if parts.scheme != "https" or not (repository(url) or parts.netloc in _SERVICES):
        raise ValueError("unsupported_host")
    # No global client, proxy auth, ambient credentials, cookies, or redirect following.
    buf = bytearray()
    deadline = time.monotonic() + 15
    with httpx.stream(
        "GET",
        url,
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(
            8.0
            if parts.netloc == "web.archive.org" and parts.path.startswith("/web/")
            else 5.0,
            connect=3.5,
        ),
    ) as res:
        if res.status_code != 200:
            raise ValueError("public_copy_unavailable")
        for block in res.iter_bytes():
            check()
            if time.monotonic() >= deadline:
                raise ValueError("public_copy_timed_out")
            if len(buf) + len(block) > cap:
                raise ValueError("large_public_copy")
            buf.extend(block)
    return bytes(buf)
