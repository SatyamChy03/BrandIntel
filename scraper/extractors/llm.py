import json
import os
import re
import time
import warnings

import httpx

from scraper.models import LLMExtraction

_XAI_BASE_URL        = "https://api.x.ai/v1/chat/completions"
_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_MODEL       = "grok-3-mini"
_OPENROUTER_MODEL    = "openai/gpt-4o-mini"
MAX_INPUT_CHARS    = 15_000
MAX_TOKENS         = 1000
MAX_RETRIES = 2        # retry up to 2 times (3 total attempts)
RETRY_DELAY = 1.5      # seconds — doubles each attempt (1.5s, 3s)
REQUEST_TIMEOUT = 30   # seconds per attempt

# These status codes mean something is wrong with our request — no point retrying
_NO_RETRY_CODES = {400, 401, 403, 422}

SYSTEM_PROMPT = (
    "Brand extractor. Input: scraped website text. Output: one minified JSON object, no whitespace, no markdown.\n"
    "Keys (all optional, null if absent, never invent):\n"
    "company_name(str),description(2 sentences max),vision(1 sentence max),"
    "about_us(1 sentence max),business_type(product|service|hybrid),"
    "target_audience(10 words max),"
    "headquarters(city+country — the COMPANY's main office or registered address only; "
    "look for explicit labels like 'HQ', 'headquarters', 'our office', 'based in', 'incorporated in', or a company address in footer/contact/about; "
    "IGNORE individual team-member cities, service areas, or delivery regions; return null if not explicitly stated),"
    "price_structure(str: describe actual tiers and prices shown on the site; e.g. 'Free; Plus $20/mo; Pro $200/mo; Enterprise custom pricing' — "
    "if fully free say 'Free'; list real dollar amounts when visible; null only if no pricing info found anywhere),"
    "founders([str] full names — look in About, Our Story, Team, Leadership sections),team([str] key executive full names)\n"
    'Example: {"company_name":"Acme","description":"...","vision":null,"about_us":null,'
    '"business_type":"product","target_audience":"engineers at startups",'
    '"headquarters":"San Francisco, CA","price_structure":"Free; Pro $12/mo; Enterprise custom","founders":["Jane Doe"],"team":["Jane Doe","John Smith"]}'
)

USER_PROMPT_TEMPLATE = "URL:{url}\n{text}"

_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```")


def _truncate_smart(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    front = int(max_chars * 0.6)
    back = max_chars - front
    return text[:front] + " ... " + text[-back:]


def _clean_for_llm(text: str, max_chars: int = MAX_INPUT_CHARS) -> str:
    lines = [l.strip() for l in text.splitlines() if len(l.strip()) > 20]
    seen: set[str] = set()
    deduped = []
    for line in lines:
        if line not in seen:
            seen.add(line)
            deduped.append(line)
    joined = " ".join(deduped)
    return _truncate_smart(joined, max_chars)


def _parse_llm_response(raw_text: str) -> LLMExtraction:
    fence_match = _FENCE_RE.search(raw_text)
    if fence_match:
        raw_text = fence_match.group(1).strip()
    raw_dict = json.loads(raw_text)
    return LLMExtraction.model_validate(raw_dict)


def extract_with_llm(url: str, combined_text: str) -> LLMExtraction:
    # Prefer XAI; fall back to OpenRouter if only that key is present
    api_key  = os.environ.get("XAI_API_KEY") or os.environ.get("OPENROUTER_API_KEY")
    if os.environ.get("XAI_API_KEY"):
        base_url = os.environ.get("XAI_BASE_URL", _XAI_BASE_URL)
        model    = os.environ.get("XAI_MODEL", _DEFAULT_MODEL)
    else:
        base_url = os.environ.get("XAI_BASE_URL", _OPENROUTER_BASE_URL)
        model    = os.environ.get("XAI_MODEL", _OPENROUTER_MODEL)

    if not api_key:
        warnings.warn("No LLM API key set (XAI_API_KEY or OPENROUTER_API_KEY) — skipping LLM extraction.")
        return LLMExtraction()

    text = _clean_for_llm(combined_text, MAX_INPUT_CHARS)
    user_msg = USER_PROMPT_TEMPLATE.format(url=url, text=text)
    payload = {
        "model": model,
        "max_tokens": MAX_TOKENS,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    last_error: Exception | None = None

    for attempt in range(MAX_RETRIES + 1):
        try:
            response = httpx.post(
                base_url,
                headers=headers,
                json=payload,
                timeout=REQUEST_TIMEOUT,
            )

            # Non-retryable: bad API key, malformed request
            if response.status_code in _NO_RETRY_CODES:
                warnings.warn(
                    f"LLM API returned {response.status_code} — not retrying. "
                    f"Check your XAI_API_KEY and request format."
                )
                return LLMExtraction()

            response.raise_for_status()
            raw_text = response.json()["choices"][0]["message"]["content"].strip()
            return _parse_llm_response(raw_text)

        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                delay = RETRY_DELAY * (2 ** attempt)
                warnings.warn(
                    f"LLM request failed (attempt {attempt + 1}/{MAX_RETRIES + 1}): {exc}. "
                    f"Retrying in {delay:.0f}s..."
                )
                time.sleep(delay)

        except httpx.HTTPStatusError as exc:
            last_error = exc
            # 429 rate limit and 5xx server errors are retryable
            if exc.response.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                delay = RETRY_DELAY * (2 ** attempt)
                warnings.warn(
                    f"LLM API error {exc.response.status_code} (attempt {attempt + 1}/{MAX_RETRIES + 1}). "
                    f"Retrying in {delay:.0f}s..."
                )
                time.sleep(delay)
            else:
                warnings.warn(f"LLM API error {exc.response.status_code} — not retrying.")
                return LLMExtraction()

        except (json.JSONDecodeError, KeyError, ValueError) as exc:
            # Bad response format — retrying won't help if it's consistent
            last_error = exc
            if attempt < MAX_RETRIES:
                delay = RETRY_DELAY * (2 ** attempt)
                warnings.warn(
                    f"LLM response parsing failed (attempt {attempt + 1}/{MAX_RETRIES + 1}): {exc}. "
                    f"Retrying in {delay:.0f}s..."
                )
                time.sleep(delay)

        except Exception as exc:
            warnings.warn(f"LLM extraction unexpected error: {exc}")
            return LLMExtraction()

    warnings.warn(f"LLM extraction failed after {MAX_RETRIES + 1} attempts: {last_error}")
    return LLMExtraction()
