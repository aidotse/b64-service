import base64
from fastapi import FastAPI, File, HTTPException, UploadFile

app = FastAPI(title="Image to Base64 API", version="0.1.0")

ALLOWED_TYPES = {"image/jpeg", "image/png"}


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
