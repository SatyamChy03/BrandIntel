import json
import re
from pathlib import Path
from urllib.parse import urlparse

from scraper.models import BrandData

DATA_DIR = Path(__file__).parent.parent / "brand_profiles"


def _sanitize_domain(url: str) -> str:
    netloc = urlparse(url).netloc or url
    netloc = re.sub(r"^www\.", "", netloc)
    return re.sub(r"[^a-zA-Z0-9]", "_", netloc)


def save_website_url(url: str, data: BrandData) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    filename = _sanitize_domain(url) + ".json"
    filepath = DATA_DIR / filename
    payload = data.model_dump(mode="json")
    filepath.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return filepath
