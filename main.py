import base64
import logging
from pathlib import Path
from urllib.parse import unquote

import httpx
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AnyHttpUrl, BaseModel, SecretStr, field_validator

logger = logging.getLogger("base64api")

app = FastAPI(title="Image to Base64 API", version="0.1.0")

ALLOWED_TYPES = {"image/jpeg", "image/png"}
SIGNATURES = {"image/png": b"\x89PNG\r\n\x1a\n", "image/jpeg": b"\xff\xd8\xff"}
# binary/octet-stream is the S3 default when no type is set on upload.
GENERIC_BINARY_TYPES = {"application/octet-stream", "binary/octet-stream"}
MAX_IMAGE_SIZE = 10 * 1024 * 1024
MAX_REDIRECTS = 5


class ImageUrlRequest(BaseModel):
    url: AnyHttpUrl
    token: SecretStr | None = None

    @field_validator("token")
    @classmethod
    def validate_token(cls, token: SecretStr | None) -> SecretStr | None:
        if token is not None and (
            not token.get_secret_value()
            or any(not 33 <= ord(char) <= 126 for char in token.get_secret_value())
        ):
            raise ValueError("Token must contain only printable ASCII characters without spaces")
        return token


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "-"


# Query strings are dropped because pre-signed URLs carry their signature there.
def url_without_query(url: httpx.URL) -> str:
    return f"{url.scheme}://{url.host}{url.path}"


def log_payload(request: Request, endpoint: str, content_type: str, data: bytes, **extra: str) -> None:
    details = " ".join(f"{key}={value!r}" for key, value in extra.items())
    logger.info(
        "%s client=%s ua=%r content_type=%r size=%d head=%s %s",
        endpoint,
        client_ip(request),
        request.headers.get("user-agent"),
        content_type,
        len(data),
        data[:16].hex(),
        details,
    )


@app.exception_handler(HTTPException)
async def log_http_exception(request: Request, exc: HTTPException):
    logger.warning(
        "%s %s rejected client=%s status=%d detail=%r",
        request.method,
        request.url.path,
        client_ip(request),
        exc.status_code,
        exc.detail,
    )
    return await http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def log_validation_error(request: Request, exc: RequestValidationError):
    if request.url.path == "/convert-url":
        errors = [
            {key: error[key] for key in ("type", "loc", "msg") if key in error}
            for error in exc.errors()
        ]
        logger.warning(
            "%s %s invalid request client=%s errors=%s",
            request.method, request.url.path, client_ip(request), errors,
        )
        return JSONResponse(status_code=422, content={"detail": errors})
    logger.warning(
        "%s %s invalid request client=%s content_type=%r errors=%.500s",
        request.method,
        request.url.path,
        client_ip(request),
        request.headers.get("content-type"),
        exc.errors(),
    )
    return await request_validation_exception_handler(request, exc)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/convert")
async def convert_image(request: Request, file: UploadFile = File(...)) -> dict[str, str]:
    data = await file.read()
    content_type = (file.content_type or "").lower()
    log_payload(request, "convert", content_type, data, filename=file.filename or "")

    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing file name")

    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Only JPG and PNG files are supported",
        )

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

    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > MAX_IMAGE_SIZE:
        raise HTTPException(status_code=413, detail="Image exceeds 10 MiB limit")

    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_IMAGE_SIZE:
            raise HTTPException(status_code=413, detail="Image exceeds 10 MiB limit")

    log_payload(request, "convert-raw", content_type, bytes(data))

    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Content-Type must be image/png or image/jpeg",
        )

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

    log_payload(request, "inspect", request.headers.get("content-type", ""), body)
    return {
        "content_type": request.headers.get("content-type"),
        "size_bytes": len(body),
        "first_16_bytes_hex": body[:16].hex(),
        "looks_like_png": body.startswith(SIGNATURES["image/png"]),
        "looks_like_jpeg": body.startswith(SIGNATURES["image/jpeg"]),
        "contains_utf8_replacement_char": b"\xef\xbf\xbd" in body,
    }


@app.post("/convert-url")
async def convert_image_url(request: Request, payload: ImageUrlRequest) -> dict[str, str]:
    image_url = str(payload.url)
    if payload.token is not None and payload.url.scheme != "https":
        raise HTTPException(status_code=400, detail="A token requires an HTTPS image URL")
    headers = {"Authorization": f"Bearer {payload.token.get_secret_value()}"} if payload.token else {}
    logger.info(
        "convert-url client=%s ua=%r url=%r token=%s",
        client_ip(request),
        request.headers.get("user-agent"),
        image_url,
        "yes" if payload.token else "no",
    )

    try:
        # httpx drops the Authorization header when a redirect leaves the original origin.
        async with httpx.AsyncClient(
            timeout=10.0, follow_redirects=True, max_redirects=MAX_REDIRECTS
        ) as client:
            async with client.stream("GET", image_url, headers=headers) as response:
                if response.history:
                    hops = " -> ".join(
                        f"{hop.status_code} {url_without_query(hop.url)}" for hop in response.history
                    )
                    logger.info("convert-url redirected %s -> %s", hops, url_without_query(response.url))
                final_url = response.url
                response.raise_for_status()

                content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                if content_type not in ALLOWED_TYPES | GENERIC_BINARY_TYPES:
                    raise HTTPException(
                        status_code=415,
                        detail=f"URL must point to a JPG or PNG image (got {content_type or 'no content type'})",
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
        logger.warning("convert-url download failed url=%r error=%r", image_url, error)
        raise HTTPException(status_code=502, detail="Unable to download image URL") from error

    data = b"".join(chunks)
    log_payload(request, "convert-url", content_type, data, url=image_url)
    if not data:
        raise HTTPException(status_code=400, detail="Downloaded image is empty")

    if content_type in GENERIC_BINARY_TYPES:
        detected = next((mime for mime, sig in SIGNATURES.items() if data.startswith(sig)), None)
        if detected is None:
            raise HTTPException(
                status_code=415,
                detail=f"URL must point to a JPG or PNG image (got {content_type} that is neither)",
            )
        content_type = detected

    filename = unquote(Path(final_url.path).name) or "image"
    return {
        "filename": filename,
        "mime_type": content_type,
        "base64": base64.b64encode(data).decode("utf-8"),
    }
