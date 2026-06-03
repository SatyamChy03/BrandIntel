import os
import secrets

from dotenv import load_dotenv
load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, HttpUrl

from scraper import analyze_website, save_website_url

app = FastAPI(title="Website Brand Analyzer")
app.mount("/static", StaticFiles(directory="static"), name="static")


class WebsiteRequest(BaseModel):
    websiteUrl: HttpUrl


def verify_token(authorization: str = Header(...)):
    expected = os.environ.get("API_SECRET_KEY", "")
    if not expected:
        raise HTTPException(status_code=500, detail="API_SECRET_KEY not configured")
    token = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/")
def index():
    return FileResponse("static/index.html")


@app.post("/api/user/website")
def post_user_website(body: WebsiteRequest, _: None = Depends(verify_token)):
    url = str(body.websiteUrl)
    brand = analyze_website(url)
    saved_path = save_website_url(url, brand)
    result = brand.model_dump(mode="json")
    result["saved_to"] = str(saved_path)
    return result
