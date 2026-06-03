from pydantic import BaseModel, Field, model_validator
from typing import Optional, Any
from datetime import datetime, timezone


class LLMExtraction(BaseModel):
    company_name: Optional[str] = None
    description: Optional[str] = None
    vision: Optional[str] = None
    about_us: Optional[str] = None
    business_type: Optional[str] = None
    target_audience: Optional[str] = None
    headquarters: Optional[str] = None
    price_structure: Optional[str] = None
    founders: list[str] = Field(default_factory=list)
    team: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def coerce_null_lists(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in ("founders", "team"):
                if data.get(key) is None:
                    data[key] = []
        return data


class BrandData(BaseModel):
    website_url: str
    company_name: str
    tagline: Optional[str] = None
    description: Optional[str] = None
    brand_colors: list[str] = Field(default_factory=list)
    logo_url: Optional[str] = None
    target_audience: Optional[str] = None
    vision: Optional[str] = None
    about_us: Optional[str] = None
    founders: list[str] = Field(default_factory=list)
    team: list[str] = Field(default_factory=list)
    headquarters: Optional[str] = None
    business_type: Optional[str] = None
    price_structure: Optional[str] = None
    raw_content: dict[str, str] = Field(default_factory=dict)
    crawled_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
