import base64
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from pydantic import AnyHttpUrl, BaseModel

app = FastAPI(title="Image to Base64 API", version="0.1.0")

ALLOWED_TYPES = {"image/jpeg", "image/png"}
SIGNATURES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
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


@app.post("/convert-raw")
async def convert_image_raw(request: Request) -> dict[str, str]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Content-Type must be image/png or image/jpeg",
        )

    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_IMAGE_SIZE:
        raise HTTPException(status_code=413, detail="Image exceeds 10 MiB limit")

    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_IMAGE_SIZE:
            raise HTTPException(status_code=413, detail="Image exceeds 10 MiB limit")

    if not data:
        raise HTTPException(status_code=400, detail="Request body is empty")

    # Text-decoded binary (e.g. UTF-8 in JSON) destroys these leading bytes.
    if not data.startswith(SIGNATURES[content_type]):
        raise HTTPException(
            status_code=400,
            detail=f"Body is not a valid {content_type}; send raw bytes, not text-decoded data",
        )

    return {
        "mime_type": content_type,
        "base64": base64.b64encode(data).decode("utf-8"),
    }


@app.post("/inspect")
async def inspect_request(request: Request) -> dict[str, object]:
    body = await request.body()
    if len(body) > MAX_IMAGE_SIZE:
        raise HTTPException(status_code=413, detail="Body exceeds 10 MiB limit")

    return {
        "content_type": request.headers.get("content-type"),
        "size_bytes": len(body),
        "first_16_bytes_hex": body[:16].hex(),
        "looks_like_png": body.startswith(SIGNATURES["image/png"]),
        "looks_like_jpeg": body.startswith(SIGNATURES["image/jpeg"]),
        "contains_utf8_replacement_char": b"\xef\xbf\xbd" in body,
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
