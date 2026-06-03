from scraper.extractors.deterministic import (
    extract_company_name,
    extract_logo_url,
    extract_tagline,
    extract_brand_colors,
)
from scraper.extractors.llm import _truncate_smart
from scraper.models import BrandData, LLMExtraction
from scraper.storage import _sanitize_domain

SAMPLE_METADATA = {
    "og:site_name": "Acme Corp",
    "og_site_name": "Acme Corp",
    "og:image": "https://acme.com/logo.png",
    "og_image": "https://acme.com/logo.png",
    "og:description": "We build great things.",
    "twitter:description": "Acme Corp — building the future.",
    "description": "Fallback description.",
    "theme-color": "#1a73e8",
    "title": "Acme Corp | Homepage",
}


def test_brand_data_defaults():
    b = BrandData(website_url="https://example.com", company_name="Example")
    assert b.brand_colors == []
    assert b.founders == []
    assert b.crawled_at is not None


def test_extract_company_name_og_site_name():
    assert extract_company_name(SAMPLE_METADATA) == "Acme Corp"


def test_extract_company_name_from_title():
    meta = {"title": "Acme Corp | Homepage"}
    assert extract_company_name(meta) == "Acme Corp"


def test_extract_company_name_plain_title():
    meta = {"title": "Acme Corp"}
    assert extract_company_name(meta) == "Acme Corp"


def test_extract_logo_url_og_image():
    assert extract_logo_url(SAMPLE_METADATA) == "https://acme.com/logo.png"


def test_extract_logo_url_favicon_fallback():
    meta = {"favicon": "https://acme.com/favicon.png"}
    assert extract_logo_url(meta) == "https://acme.com/favicon.png"


def test_extract_tagline_twitter_first():
    result = extract_tagline(SAMPLE_METADATA)
    assert result == "Acme Corp — building the future."


def test_extract_tagline_og_description_fallback():
    meta = {"og:description": "We build great things."}
    assert extract_tagline(meta) == "We build great things."


def test_extract_brand_colors_theme_color():
    colors = extract_brand_colors({"theme-color": "#1a73e8"}, logo_url=None)
    assert "#1a73e8" in colors


def test_extract_brand_colors_skips_white():
    colors = extract_brand_colors({"theme-color": "#ffffff"}, logo_url=None)
    assert "#ffffff" not in colors


def test_extract_brand_colors_from_rgb_css():
    # Modern CSS (Tailwind/Next.js) emits rgb()/rgba(), not hex.
    html = """<style>
      .btn { background-color: rgb(26, 115, 232); color: rgb(255, 255, 255); }
      .hero { color: rgba(255, 87, 34, 0.9); border: 1px solid rgb(0,0,0); }
    </style>"""
    colors = extract_brand_colors({}, logo_url=None, homepage_html=html)
    assert "#1a73e8" in colors   # rgb(26, 115, 232)
    assert "#ff5722" in colors   # rgba(255, 87, 34, 0.9)
    assert "#ffffff" not in colors  # boring white filtered
    assert "#000000" not in colors  # boring black filtered


def test_extract_brand_colors_from_css_var_rgb():
    html = "<style>:root{--primary-color: rgb(125, 60, 200); --bg: #fff;}</style>"
    colors = extract_brand_colors({}, logo_url=None, homepage_html=html)
    assert "#7d3cc8" in colors


def test_is_safe_fetch_url_blocks_private_and_local():
    from scraper.extractors.deterministic import _is_safe_fetch_url
    # Loopback, link-local (cloud metadata), private ranges, and non-http schemes are blocked.
    assert _is_safe_fetch_url("http://127.0.0.1/x") is False
    assert _is_safe_fetch_url("http://localhost/x") is False
    assert _is_safe_fetch_url("http://169.254.169.254/latest/meta-data/") is False
    assert _is_safe_fetch_url("http://10.0.0.5/app.css") is False
    assert _is_safe_fetch_url("http://192.168.1.10/app.css") is False
    assert _is_safe_fetch_url("http://[::1]/x") is False
    assert _is_safe_fetch_url("http://100.64.0.1/x") is False   # CGNAT
    assert _is_safe_fetch_url("http://[fc00::1]/x") is False     # IPv6 unique-local
    assert _is_safe_fetch_url("file:///etc/passwd") is False
    assert _is_safe_fetch_url("ftp://8.8.8.8/x") is False
    assert _is_safe_fetch_url("") is False


def test_is_safe_fetch_url_allows_public():
    from scraper.extractors.deterministic import _is_safe_fetch_url
    assert _is_safe_fetch_url("http://8.8.8.8/app.css") is True
    assert _is_safe_fetch_url("https://1.1.1.1/style.css") is True
    # NAT64 (RFC 6052) is reserved but publicly routable — must not be blocked.
    assert _is_safe_fetch_url("http://[64:ff9b::c689:96a1]/app.css") is True


def test_stylesheet_links_resolves_relative_and_absolute():
    from scraper.extractors.deterministic import _stylesheet_links
    html = '''
      <link rel="stylesheet" href="/_next/static/app.css">
      <link href="https://cdn.example.com/theme.css" rel="stylesheet">
      <link rel="icon" href="/favicon.ico">
      <link rel="preload" href="/_next/font.woff2" as="font">
    '''
    links = _stylesheet_links(html, "https://example.com/")
    assert "https://example.com/_next/static/app.css" in links
    assert "https://cdn.example.com/theme.css" in links
    assert all(not l.endswith(".ico") and not l.endswith(".woff2") for l in links)


def test_truncate_smart_short():
    text = "hello world"
    assert _truncate_smart(text, 8000) == text


def test_truncate_smart_long():
    text = "A" * 10_000
    result = _truncate_smart(text, 8_000)
    assert len(result) <= 8_200
    assert "..." in result


def test_sanitize_domain():
    assert _sanitize_domain("https://www.hireft.com/pricing") == "hireft_com"
    assert _sanitize_domain("https://my-startup.io") == "my_startup_io"


def test_llm_extraction_tolerates_nulls():
    raw = {"description": None, "founders": [], "team": []}
    obj = LLMExtraction.model_validate(raw)
    assert obj.description is None
    assert obj.founders == []


def test_llm_extraction_has_company_name():
    raw = {"company_name": "Acme Corp", "description": "We build things.", "founders": [], "team": []}
    obj = LLMExtraction.model_validate(raw)
    assert obj.company_name == "Acme Corp"


def test_llm_extraction_coerces_null_lists():
    obj = LLMExtraction.model_validate({"company_name": "X", "founders": None, "team": None})
    assert obj.founders == []
    assert obj.team == []


from scraper.extractors.text_pipeline import (
    clean_markdown,
    deduplicate_paragraphs,
    priority_sort_pages,
    build_llm_text,
)

SAMPLE_MARKDOWN = """# Welcome to Acme

We build great software for enterprise teams.

Trusted by 500+ companies worldwide.

![logo](https://acme.com/logo.png)

[Get started](https://acme.com/signup)
"""


def test_clean_markdown_removes_images_and_link_urls():
    cleaned = clean_markdown(SAMPLE_MARKDOWN)
    assert "![logo]" not in cleaned
    assert "https://acme.com/logo.png" not in cleaned
    assert "Get started" in cleaned
    assert "https://acme.com/signup" not in cleaned
    assert "We build great software" in cleaned


def test_deduplicate_paragraphs_removes_seen():
    seen: set[str] = set()
    page1 = "We build great software for enterprise teams.\n\nTrusted by 500+ companies."
    page2 = "We build great software for enterprise teams.\n\nNew unique content here."
    result1 = deduplicate_paragraphs(page1, seen)
    result2 = deduplicate_paragraphs(page2, seen)
    assert "We build great software" in result1
    assert "We build great software" not in result2
    assert "New unique content here." in result2


def test_priority_sort_pages_orders_correctly():
    pages = {
        "https://x.com/blog/post-1": "blog content",
        "https://x.com/": "homepage content",
        "https://x.com/pricing": "pricing content",
        "https://x.com/about": "about content",
    }
    ordered = priority_sort_pages(pages)
    urls = [u for u, _ in ordered]
    assert urls[0] == "https://x.com/"
    assert urls[1] in ("https://x.com/about", "https://x.com/pricing")


def test_build_llm_text_respects_ceiling():
    big_md = "X " * 200 + "\n\n"
    pages = {f"https://x.com/page{i}": big_md for i in range(20)}
    result = build_llm_text(pages, max_chars=15_000)
    assert len(result) <= 15_200


import xml.etree.ElementTree as ET
from scraper.crawler import _parse_sitemap, _url_priority_key

SAMPLE_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://acme.com/</loc></url>
  <url><loc>https://acme.com/about</loc></url>
  <url><loc>https://other.com/page</loc></url>
</urlset>"""


def test_parse_sitemap_returns_same_domain_urls():
    urls = _parse_sitemap(SAMPLE_SITEMAP, "acme.com")
    assert "https://acme.com/" in urls
    assert "https://acme.com/about" in urls
    assert "https://other.com/page" not in urls


SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://acme.com/sitemap.xml/blog/</loc></sitemap>
  <sitemap><loc>https://acme.com/sitemap.xml/pages/</loc></sitemap>
</sitemapindex>"""


def test_parse_sitemap_ignores_sitemap_index_entries():
    assert _parse_sitemap(SITEMAP_INDEX, "acme.com") == []


def test_url_priority_key_homepage_first():
    assert _url_priority_key("https://x.com/") < _url_priority_key("https://x.com/blog/post")
    assert _url_priority_key("https://x.com/about") < _url_priority_key("https://x.com/random-page")


from scraper.extractors.llm import _clean_for_llm


def test_clean_for_llm_deduplicates_lines():
    text = "Great product for engineers.\nGreat product for engineers.\nSomething new and different here today."
    result = _clean_for_llm(text, max_chars=12_000)
    assert result.count("Great product for engineers.") == 1
    assert "Something new" in result


def test_clean_for_llm_respects_max_chars():
    text = "word " * 5000
    result = _clean_for_llm(text, max_chars=100)
    assert len(result) <= 110
