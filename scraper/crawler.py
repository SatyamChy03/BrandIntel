import os
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
from defusedxml.ElementTree import fromstring as _safe_xml_fromstring
from defusedxml.common import DefusedXmlException
from firecrawl import Firecrawl

_PRIORITY_PATHS = [
    "/", "/about", "/about-us", "/pricing", "/plans",
    "/services", "/contact", "/team", "/our-team", "/product", "/features",
    "/leadership", "/founders", "/who-we-are", "/company",
    "/api/pricing", "/pricing/chatgpt", "/pricing/teams",
]

_SKIP_PATH_PREFIXES = (
    "/blog/", "/index/", "/news/", "/press/", "/articles/", "/stories/",
    "/policies/", "/legal/", "/terms/", "/privacy/", "/cookie",
    "/sitemap", "/rss", "/feed/", "/cdn-cgi/",
    "/case-studies/", "/customers/", "/events/", "/careers/jobs/",
)

_PRIORITY_KEYWORDS = [
    "pricing", "price", "plan", "cost",
    "about", "team", "founder", "leadership", "executive",
    "contact", "company", "who-we-are",
]


@dataclass
class CrawlResults:
    markdown: dict[str, str] = field(default_factory=dict)  # URL → markdown (LLM)
    metadata: dict = field(default_factory=dict)             # homepage metadata (deterministic)
    homepage_html: str = ""                                  # homepage raw HTML (CSS color extraction only)
    css_fetcher: object = None                               # callable(url)->css text via Firecrawl (bot-block fallback)


class CrawlerError(Exception):
    pass


def _url_priority_key(url: str) -> tuple[int, int]:
    path = urlparse(url).path.lower().rstrip("/") or "/"
    for i, candidate in enumerate(_PRIORITY_PATHS):
        if path == candidate:
            return (i, 0)
        if candidate != "/" and path.startswith(candidate + "/"):
            return (i, 1)
    for j, kw in enumerate(_PRIORITY_KEYWORDS):
        if kw in path:
            return (len(_PRIORITY_PATHS), j)
    return (len(_PRIORITY_PATHS), len(_PRIORITY_KEYWORDS))


def _is_useful_page(url: str) -> bool:
    path = urlparse(url).path.lower()
    return not any(path.startswith(p) for p in _SKIP_PATH_PREFIXES)


def _parse_sitemap(xml_text: str, netloc: str) -> list[str]:
    """Parse a sitemap.xml — ignores sitemap index sub-sitemaps."""
    urls: list[str] = []
    try:
        root = _safe_xml_fromstring(xml_text)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        for loc in root.findall("sm:url/sm:loc", ns):
            url = (loc.text or "").strip()
            if url and urlparse(url).netloc == netloc:
                urls.append(url)
    except (ET.ParseError, DefusedXmlException):
        pass
    return urls


def _seed_from_sitemap(base_url: str, netloc: str) -> list[str]:
    sitemap_url = base_url.rstrip("/") + "/sitemap.xml"
    try:
        r = httpx.get(sitemap_url, timeout=10, follow_redirects=True,
                      headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200:
            return _parse_sitemap(r.text, netloc)
    except httpx.HTTPError:
        pass
    return []


def crawl_site(url: str, max_pages: int = 10) -> CrawlResults:
    api_key = os.environ.get("FIRECRAWL_API_KEY")
    if not api_key:
        raise CrawlerError("FIRECRAWL_API_KEY not set")

    app = Firecrawl(api_key=api_key)
    seed = url.rstrip("/")
    parsed_base = urlparse(seed)
    netloc = parsed_base.netloc
    base_url = f"{parsed_base.scheme}://{netloc}"

    # --- Homepage: markdown + metadata + links + rawHtml (all in one call = 1 credit) ---
    try:
        result = app.scrape(seed, formats=["markdown", "links", "rawHtml"])
        if not result.markdown:
            raise CrawlerError(f"Firecrawl returned empty content for: {url}")
    except CrawlerError:
        raise
    except Exception as exc:
        raise CrawlerError(f"Firecrawl failed for homepage {url}: {exc}") from exc

    def _fetch_css(css_url: str) -> str | None:
        """Fetch a stylesheet through Firecrawl (bypasses bot protection that blocks httpx)."""
        try:
            return app.scrape(css_url, formats=["rawHtml"]).raw_html or None
        except Exception:
            return None

    crawl = CrawlResults(
        markdown={seed: result.markdown},
        metadata=result.metadata_dict or {},
        homepage_html=result.raw_html or "",
        css_fetcher=_fetch_css,
    )

    # --- Collect subpage candidates ---
    candidates: list[str] = []
    for link in (result.links or []):
        parsed = urlparse(link)
        if parsed.netloc == netloc:
            clean = parsed._replace(fragment="", query="").geturl().rstrip("/")
            if clean and clean not in candidates:
                candidates.append(clean)
    for link in _seed_from_sitemap(base_url, netloc):
        if link not in candidates:
            candidates.append(link)

    # --- Select top-priority subpages ---
    seen = {seed}
    to_fetch: list[str] = []
    for c in sorted(set(candidates) - seen, key=_url_priority_key):
        if not _is_useful_page(c):
            continue
        to_fetch.append(c)
        if len(to_fetch) >= max_pages - 1:
            break

    # --- Fetch subpages (markdown only) ---
    for suburl in to_fetch:
        try:
            sub = app.scrape(suburl, formats=["markdown"])
            if sub.markdown:
                crawl.markdown[suburl] = sub.markdown
        except Exception as exc:
            warnings.warn(f"Firecrawl failed for {suburl}: {exc}")

    if not crawl.markdown:
        raise CrawlerError(f"Could not fetch any pages from: {url}")

    return crawl
