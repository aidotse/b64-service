import base64
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from pydantic import AnyHttpUrl, BaseModel

app = FastAPI(title="Image to Base64 API", version="0.1.0")

ALLOWED_TYPES = {"image/jpeg", "image/png"}
MAX_IMAGE_SIZE = 10 * 1024 * 1024


class ImageUrlRequest(BaseModel):
    url: AnyHttpUrl


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/convert")
async def convert_image(file: UploadFile = File(...)) -> dict[str, str]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing file name")

    content_type = (file.content_type or "").lower()
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Only JPG and PNG files are supported",
        )

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    encoded = base64.b64encode(data).decode("utf-8")
    return {
        "filename": file.filename,
        "mime_type": content_type,
        "base64": encoded,
    }


@app.post("/convert-url")
async def convert_image_url(request: ImageUrlRequest) -> dict[str, str]:
    image_url = str(request.url)

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            async with client.stream("GET", image_url) as response:
                response.raise_for_status()

                content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                if content_type not in ALLOWED_TYPES:
                    raise HTTPException(
                        status_code=415,
                        detail="URL must point to a JPG or PNG image",
                    )

                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_IMAGE_SIZE:
                    raise HTTPException(status_code=413, detail="Image exceeds 10 MiB limit")

                chunks = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_IMAGE_SIZE:
                        raise HTTPException(status_code=413, detail="Image exceeds 10 MiB limit")
                    chunks.append(chunk)
    except HTTPException:
        raise
    except httpx.HTTPStatusError as error:
        raise HTTPException(
            status_code=502,
            detail=f"Image host returned HTTP {error.response.status_code}",
        ) from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail="Unable to download image URL") from error

    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=400, detail="Downloaded image is empty")

    filename = unquote(Path(urlparse(image_url).path).name) or "image"
    return {
        "filename": filename,
        "mime_type": content_type,
        "base64": base64.b64encode(data).decode("utf-8"),
    }
