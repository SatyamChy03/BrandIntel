from urllib.parse import urlparse

from scraper.crawler import crawl_site
from scraper.extractors.deterministic import (
    extract_brand_colors,
    extract_company_name,
    extract_logo_url,
    extract_tagline,
)
from scraper.extractors.llm import extract_with_llm
from scraper.extractors.text_pipeline import build_llm_text
from scraper.models import BrandData


def _domain_to_name(url: str) -> str:
    netloc = urlparse(url).netloc or url
    netloc = netloc.removeprefix("www.")
    return netloc.split(".")[0].capitalize()


def analyze_website(url: str) -> BrandData:
    crawl = crawl_site(url)
    meta = crawl.metadata

    company_name_det = extract_company_name(meta)
    tagline_det = extract_tagline(meta)
    logo_url = extract_logo_url(meta)
    brand_colors = extract_brand_colors(
        meta, logo_url, crawl.homepage_html, page_url=url, css_fetcher=crawl.css_fetcher
    )

    combined_text = build_llm_text(crawl.markdown)
    llm = extract_with_llm(url, combined_text)

    return BrandData(
        website_url=url,
        company_name=company_name_det or llm.company_name or _domain_to_name(url),
        tagline=tagline_det,
        description=llm.description,
        brand_colors=brand_colors,
        logo_url=logo_url,
        target_audience=llm.target_audience,
        vision=llm.vision,
        about_us=llm.about_us,
        founders=llm.founders,
        team=llm.team,
        headquarters=llm.headquarters,
        business_type=llm.business_type,
        price_structure=llm.price_structure,
        raw_content=crawl.markdown,
    )
