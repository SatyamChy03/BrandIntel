# Website Brand Analyzer

A FastAPI service that crawls any website and extracts structured brand intelligence — company name, tagline, brand colors, logo, description, founders, pricing, headquarters, and more — using a hybrid pipeline of deterministic rules and LLM extraction.

---

## Features

- Crawls the homepage and up to 9 priority subpages (`/about`, `/pricing`, `/team`, etc.)
- Extracts brand colors from inline CSS, linked external stylesheets, and logo/favicon pixel analysis
- Handles modern frameworks (Next.js, Tailwind) that compile CSS into external files
- Falls back to Firecrawl for bot-protected stylesheets (Cloudflare-guarded CDNs)
- LLM extraction for semantic fields: description, vision, founders, pricing structure, HQ
- Saves structured brand profiles to disk as JSON
- Browser-based UI at `/`
- SSRF-guarded — all server-side HTTP fetches validate the resolved IP is publicly routable

---

## Tech Stack

| Layer | Technology |
|---|---|
| API | FastAPI + Uvicorn |
| Crawler | Firecrawl |
| Deterministic extraction | BeautifulSoup4, Pillow, httpx |
| LLM extraction | xAI Grok (`grok-3-mini`) or OpenRouter (`gpt-4o-mini`) |
| Data models | Pydantic v2 |
| XML safety | defusedxml |

---

## Prerequisites

- Python 3.11+
- A [Firecrawl](https://firecrawl.dev) API key
- An [xAI](https://x.ai) API key **or** an [OpenRouter](https://openrouter.ai) API key

---

## Setup

### 1. Clone and install dependencies

```bash
git clone <your-repo-url>
cd <repo-directory>
pip install -r requirements.txt
```

### 2. Configure environment variables

Create a `.env` file in the project root:

```env
API_SECRET_KEY=your-secret-token-here
FIRECRAWL_API_KEY=fc-...
XAI_API_KEY=xai-...           # xAI/Grok (preferred)
# OPENROUTER_API_KEY=sk-or-... # OpenRouter fallback if XAI not set
```

| Variable | Required | Description |
|---|---|---|
| `API_SECRET_KEY` | Yes | Bearer token for API authentication |
| `FIRECRAWL_API_KEY` | Yes | Firecrawl API key for crawling |
| `XAI_API_KEY` | Preferred | xAI key — enables Grok LLM extraction |
| `OPENROUTER_API_KEY` | Fallback | Used if `XAI_API_KEY` is not set |
| `XAI_BASE_URL` | No | Override LLM endpoint (default: `https://api.x.ai/v1/chat/completions`) |
| `XAI_MODEL` | No | Override LLM model (default: `grok-3-mini`) |

### 3. Start the server

```bash
uvicorn main:app --reload
```

Server runs at `http://127.0.0.1:8000`. Open the browser UI at that address or use the API directly.

---

## API

### `POST /api/user/website`

Crawls a website and returns structured brand data.

**Authentication:** `Authorization: Bearer <API_SECRET_KEY>`

**Request body:**
```json
{
  "websiteUrl": "https://example.com"
}
```

**curl example:**
```bash
curl -X POST http://127.0.0.1:8000/api/user/website \
  -H "Authorization: Bearer your-secret-token-here" \
  -H "Content-Type: application/json" \
  -d '{"websiteUrl": "https://example.com"}'
```

**PowerShell example:**
```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/user/website `
  -Headers @{ Authorization = "Bearer your-secret-token-here" } `
  -ContentType "application/json" `
  -Body '{"websiteUrl": "https://example.com"}'
```

**Response:**
```json
{
  "website_url": "https://example.com",
  "company_name": "example",
  "tagline": "Financial infrastructure to grow your revenue.",
  "description": "Example provides payment processing and financial infrastructure...",
  "brand_colors": ["#4a666b", "#424770", "#ff6118"],
  "logo_url": "https://example.com/img/logo.png",
  "target_audience": "developers and businesses processing payments",
  "vision": "...",
  "about_us": "...",
  "founders": ["Patrick Collison", "John Collison"],
  "team": ["Patrick Collison", "John Collison"],
  "headquarters": "San Francisco, CA",
  "business_type": "product",
  "price_structure": "Pay-as-you-go; Enterprise custom pricing",
  "crawled_at": "2026-06-03T12:00:00+00:00",
  "saved_to": "brand_profiles/example_com.json"
}
```

**Interactive docs:** `http://127.0.0.1:8000/docs`

---

## Architecture

```
POST /api/user/website
        │
        ▼
   crawl_site()                         scraper/crawler.py
   ├── Firecrawl homepage (markdown + links + rawHtml)
   └── Firecrawl subpages (markdown only, up to 9)
        │
        ├──────────────────────────────────────────────────┐
        ▼                                                  ▼
deterministic extraction                          build_llm_text()
scraper/extractors/deterministic.py               scraper/extractors/text_pipeline.py
├── company_name  (og:site_name → title)          ├── priority-sort pages (/ first)
├── logo_url      (og:image → favicon)            ├── clean markdown (strip images/links)
├── tagline       (twitter:desc → og:desc)        └── deduplicate paragraphs → 15k chars
└── brand_colors  (theme-color →                           │
                   inline CSS →                            ▼
                   external CSS (httpx) →        extract_with_llm()
                   external CSS (Firecrawl) →    scraper/extractors/llm.py
                   PIL logo analysis)            └── Grok/OpenRouter → JSON
        │                                                  │
        └──────────────┬────────────────────────────────────┘
                       ▼
                 merge results
                 scraper/analyzer.py
                 (deterministic values take priority)
                       │
                       ▼
               save_website_url()
               brand_profiles/<domain>.json
```

### Brand color extraction (tiered, cheapest-first)

1. `theme-color` meta tag
2. CSS custom properties (`--primary-color`, `--brand`, etc.) in inline `<style>` blocks
3. Frequency-ranked `color`/`background` values in inline `<style>` blocks
4. Same CSS scanning on **linked external stylesheets** — fetched via httpx
5. Linked external stylesheets fetched via **Firecrawl** (for bot-protected CDNs like Cloudflare)
6. **PIL pixel analysis** on the favicon or `og:image` as a last resort

Stops as soon as 3 colors are found. Steps 4–5 only run if earlier steps yield nothing — minimizing cost.

All server-side fetches pass through an SSRF guard that resolves the hostname and rejects any non-public IP (loopback, private ranges, link-local, CGNAT, etc.).

---

## Storage

Brand profiles are saved to `brand_profiles/<sanitized_domain>.json`. The filename is the domain with non-alphanumeric characters replaced by underscores (e.g. `stripe.com` → `stripe_com.json`).

Each file contains the full `BrandData` object, including a `raw_content` dict of `{ url: markdown }` for every crawled page.

`brand_profiles/` is gitignored.

---

## Running Tests

```bash
pytest tests/
```

```bash
# Single test
pytest tests/test_analyzer.py::test_extract_brand_colors_from_rgb_css -v
```

---

## Project Structure

```
.
├── main.py                          # FastAPI app, auth, single endpoint
├── requirements.txt
├── static/
│   └── index.html                   # Browser UI
├── scraper/
│   ├── analyzer.py                  # Orchestrates crawl → extract → merge
│   ├── crawler.py                   # Firecrawl wrapper, subpage selection
│   ├── models.py                    # BrandData, LLMExtraction (Pydantic)
│   ├── storage.py                   # Save/load brand_profiles/*.json
│   └── extractors/
│       ├── deterministic.py         # Rule-based: colors, name, logo, tagline
│       ├── llm.py                   # LLM API call + retry logic
│       └── text_pipeline.py         # Markdown cleaning, dedup, truncation
├── tests/
│   └── test_analyzer.py
└── brand_profiles/                  # Gitignored — saved brand profiles
```

---

## Security

- **Authentication:** Bearer token compared with `secrets.compare_digest` (timing-safe).
- **SSRF protection:** All httpx fetches (CSS, logos) resolve the target hostname and reject non-public IPs before connecting.
- **XML safety:** Sitemap parsing uses `defusedxml` to prevent entity-expansion attacks.
- **Secrets:** All API keys are loaded from `.env` (gitignored). Never commit `.env`.
