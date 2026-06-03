import ipaddress
import re
import socket
from collections import Counter
from urllib.parse import urljoin, urlparse

import httpx

NEAR_WHITE = re.compile(r'^#(f{6}|f{3}|ee{3}|fff\w*)$', re.I)
NEAR_BLACK = re.compile(r'^#(0{6}|0{3}|1{6}|111\w*)$', re.I)

# A CSS color literal: hex (3/4/6/8 digit), or rgb()/rgba()/hsl()/hsla() functional notation.
# Modern build pipelines (Tailwind, Next.js, CSS-in-JS) emit rgb()/hsl(), not hex, so matching
# only hex misses virtually all brand colors on compiled sites.
_COLOR_VALUE = r'#[0-9a-fA-F]{3,8}|(?:rgb|hsl)a?\([^)]*\)'

# CSS custom properties like --primary-color: <color> or --brand: <color>
_CSS_VAR_RE = re.compile(
    r'--[\w-]*(?:color|brand|accent|primary|secondary|highlight)[\w-]*\s*:\s*(' + _COLOR_VALUE + r')',
    re.I,
)
# Fallback: any color value assigned to a color/background/border property in a CSS block.
_CSS_COLOR_RE = re.compile(r'(?:color|background|border)[^;{]*:\s*(' + _COLOR_VALUE + r')', re.I)


def _expand_short_hex(h: str) -> str:
    return h[0]*2 + h[1]*2 + h[2]*2 if len(h) == 3 else h


def _parse_color_to_hex(raw: str) -> str | None:
    """Normalize any CSS color literal (hex, rgb/rgba, hsl/hsla) to '#rrggbb'.

    Returns None for unparseable values and for fully transparent colors (alpha == 0),
    which carry no visible brand signal.
    """
    raw = raw.strip().lower()

    if raw.startswith("#"):
        h = raw[1:]
        if len(h) in (4, 8):          # drop alpha channel
            h = h[: len(h) - len(h) // 4]
        if len(h) == 3:
            h = _expand_short_hex(h)
        if len(h) == 6 and all(c in "0123456789abcdef" for c in h):
            return "#" + h
        return None

    m = re.match(r'(rgb|hsl)a?\(([^)]*)\)', raw)
    if not m:
        return None
    kind, body = m.group(1), m.group(2)
    parts = [p.strip() for p in re.split(r'[,\s/]+', body) if p.strip()]
    if len(parts) < 3:
        return None
    # A 4th component is alpha; treat fully transparent as no signal.
    if len(parts) >= 4:
        try:
            alpha = float(parts[3].rstrip("%"))
            if alpha == 0:
                return None
        except ValueError:
            pass

    try:
        if kind == "rgb":
            rgb = [_channel_to_255(p) for p in parts[:3]]
        else:
            h = float(parts[0].rstrip("deg")) % 360
            s = float(parts[1].rstrip("%")) / 100
            light = float(parts[2].rstrip("%")) / 100
            rgb = _hsl_to_rgb(h, s, light)
    except ValueError:
        return None
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _channel_to_255(p: str) -> int:
    """Parse an rgb channel: '255', '50%', or '127.5' -> clamped 0-255 int."""
    if p.endswith("%"):
        val = float(p[:-1]) / 100 * 255
    else:
        val = float(p)
    return max(0, min(255, round(val)))


def _hsl_to_rgb(h: float, s: float, light: float) -> tuple[int, int, int]:
    c = (1 - abs(2 * light - 1)) * s
    x = c * (1 - abs((h / 60) % 2 - 1))
    m = light - c / 2
    r, g, b = {
        0: (c, x, 0), 1: (x, c, 0), 2: (0, c, x),
        3: (0, x, c), 4: (x, 0, c), 5: (c, 0, x),
    }[int(h // 60) % 6]
    return (round((r + m) * 255), round((g + m) * 255), round((b + m) * 255))


def _is_boring(hex_color: str) -> bool:
    c = hex_color.lower()
    full = "#" + _expand_short_hex(c[1:])
    return bool(NEAR_WHITE.match(full) or NEAR_BLACK.match(full))


def _strip_name_suffix(text: str) -> str:
    for sep in (" | ", " - ", " — ", " :: "):
        if sep in text:
            return text.split(sep)[0].strip()
    return text.strip()


def extract_company_name(metadata: dict) -> str | None:
    name = metadata.get("og_site_name") or metadata.get("og:site_name")
    if name:
        return _strip_name_suffix(name)

    title = (
        metadata.get("title")
        or metadata.get("og_title") or metadata.get("og:title")
    )
    if title:
        return _strip_name_suffix(title)

    return None


def extract_logo_url(metadata: dict) -> str | None:
    return (
        metadata.get("og_image") or metadata.get("og:image")
        or metadata.get("favicon")
        or None
    )


def extract_tagline(metadata: dict) -> str | None:
    return (
        metadata.get("twitter:description")
        or metadata.get("og_description") or metadata.get("og:description")
        or metadata.get("description")
        or None
    )


def _is_safe_fetch_url(url: str) -> bool:
    """SSRF guard: only allow http(s) URLs that resolve to public IP addresses.

    Asset URLs (stylesheets, logos) come from attacker-controlled scraped pages, so a
    malicious site could point them at internal hosts (cloud metadata, localhost,
    private ranges). Reject anything that resolves to a non-public address.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or None,
                                   proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, ValueError):
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        # is_global is the positive signal for a publicly-routable address. It excludes
        # private, loopback, link-local (cloud metadata), CGNAT and unique-local ranges,
        # while still allowing legitimately-routable NAT64 (which is_reserved would block).
        if not ip.is_global:
            return False
    return True


def _pil_colors_from_url(url: str) -> list[str]:
    """Return up to 3 non-boring dominant hex colors from an image URL. Skips SVGs."""
    if not url or url.lower().endswith(".svg") or not _is_safe_fetch_url(url):
        return []
    try:
        from PIL import Image
        import io
        resp = httpx.get(url, timeout=8, follow_redirects=False,
                         headers={"User-Agent": "Mozilla/5.0"})
        img = Image.open(io.BytesIO(resp.content)).convert("RGB").resize((50, 50))
        pixel_counts: Counter = Counter(img.getdata())
        colors = []
        for (r, g, b), _ in pixel_counts.most_common(10):
            hex_val = f"#{r:02x}{g:02x}{b:02x}"
            if not _is_boring(hex_val):
                colors.append(hex_val)
            if len(colors) >= 3:
                break
        return colors
    except Exception:
        return []


# <link ...> tags, parsed for rel="stylesheet" + href below.
_LINK_TAG_RE = re.compile(r'<link\b[^>]*>', re.I)
_REL_RE = re.compile(r'\brel\s*=\s*["\']?([^"\'>\s]+)', re.I)
_HREF_RE = re.compile(r'\bhref\s*=\s*["\']([^"\']+)["\']', re.I)

# Cap external CSS work so a page with dozens of chunked stylesheets stays bounded.
_MAX_CSS_FILES = 8
_MAX_CSS_BYTES = 2_000_000
_MAX_FIRECRAWL_CSS = 4  # bot-protected sites only; each fetch costs a Firecrawl credit

_CSS_FETCH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/css,*/*;q=0.1",
}


def _stylesheet_links(html: str, base_url: str | None) -> list[str]:
    """Resolve absolute URLs of all <link rel="stylesheet"> hrefs in the HTML."""
    if not html:
        return []
    links: list[str] = []
    for tag in _LINK_TAG_RE.finditer(html):
        t = tag.group(0)
        rel = _REL_RE.search(t)
        if not rel or "stylesheet" not in rel.group(1).lower():
            continue
        href = _HREF_RE.search(t)
        if not href:
            continue
        url = urljoin(base_url, href.group(1)) if base_url else href.group(1)
        if url not in links:
            links.append(url)
    return links


def _looks_like_css(text: str) -> bool:
    """True if text is plausibly CSS rather than an HTML error/block page.

    CSS never begins with '<'; bot-block pages (403 HTML) do. This is more reliable
    than trusting the Content-Type header, which CDNs often mislabel.
    """
    return bool(text) and not text.lstrip()[:1] == "<"


def _fetch_css_httpx(url: str) -> str | None:
    if not _is_safe_fetch_url(url):
        return None
    try:
        resp = httpx.get(url, timeout=8, follow_redirects=False, headers=_CSS_FETCH_HEADERS)
        if resp.status_code == 200 and _looks_like_css(resp.text):
            return resp.text
    except Exception:
        pass
    return None


def _external_css_corpus(html: str, base_url: str | None, css_fetcher=None) -> str:
    """Fetch linked stylesheets and return their concatenated text (bounded).

    Modern sites (Next.js, Tailwind) link their compiled CSS externally rather than
    inlining it, so the homepage HTML alone carries no brand colors. httpx is tried
    first (free); for stylesheets that httpx can't retrieve (e.g. Cloudflare-blocked
    assets), an optional ``css_fetcher`` (Firecrawl-backed) is used as a capped fallback.
    """
    corpus = ""
    firecrawl_used = 0
    for url in _stylesheet_links(html, base_url)[:_MAX_CSS_FILES]:
        text = _fetch_css_httpx(url)
        if text is None and css_fetcher is not None and firecrawl_used < _MAX_FIRECRAWL_CSS:
            text = css_fetcher(url)
            if text and _looks_like_css(text):
                firecrawl_used += 1
            else:
                text = None
        if text:
            corpus += "\n" + text
        if len(corpus) >= _MAX_CSS_BYTES:
            break
    return corpus


def _css_colors_from_html(html: str) -> list[str]:
    """Extract non-boring brand colors from CSS in raw HTML."""
    if not html:
        return []
    # First pass: CSS custom properties with brand/color names (highest signal)
    brand_colors: list[str] = []
    for m in _CSS_VAR_RE.finditer(html):
        hex_val = _parse_color_to_hex(m.group(1))
        if hex_val and not _is_boring(hex_val) and hex_val not in brand_colors:
            brand_colors.append(hex_val)
        if len(brand_colors) >= 3:
            return brand_colors

    if brand_colors:
        return brand_colors

    # Second pass: frequency-rank all CSS color/background values
    counter: Counter = Counter()
    for m in _CSS_COLOR_RE.finditer(html):
        hex_val = _parse_color_to_hex(m.group(1))
        if hex_val and not _is_boring(hex_val):
            counter[hex_val] += 1

    return [color for color, _ in counter.most_common(3)]


def extract_brand_colors(
    metadata: dict,
    logo_url: str | None,
    homepage_html: str = "",
    page_url: str | None = None,
    css_fetcher=None,
) -> list[str]:
    """Extract up to 3 brand colors, escalating sources only as needed.

    Sources are tried cheapest-first and the search stops once 3 colors are found,
    so external stylesheets are only fetched when inline CSS comes up short, and the
    Firecrawl fallback (inside ``_external_css_corpus``) only fires when httpx is blocked.
    """
    colors: list[str] = []

    def _add(candidates: list[str]) -> bool:
        for c in candidates:
            if c not in colors:
                colors.append(c)
            if len(colors) >= 3:
                return True
        return False

    # 1. Explicit theme-color meta tag
    theme = (metadata.get("theme-color") or "").strip()
    hex_val = _parse_color_to_hex(theme) if theme else None
    if hex_val and not _is_boring(hex_val):
        colors.append(hex_val)

    # 2. CSS colors inlined in the homepage HTML (covers sites that inline their styles).
    if _add(_css_colors_from_html(homepage_html)):
        return colors[:3]

    # 3. CSS colors from linked external stylesheets (covers Next.js/Tailwind sites that
    #    link compiled CSS). httpx first; Firecrawl fallback for bot-blocked assets.
    if _stylesheet_links(homepage_html, page_url):
        external = _external_css_corpus(homepage_html, page_url, css_fetcher)
        if _add(_css_colors_from_html(external)):
            return colors[:3]

    # 4. PIL analysis on favicon (logo signal) or og_image as last resort
    favicon = metadata.get("favicon") or ""
    pil_source = favicon if (favicon and not favicon.lower().endswith(".svg")) else (logo_url or "")
    _add(_pil_colors_from_url(pil_source))

    return colors[:4]
