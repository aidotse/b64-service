# Base64 Image API

A minimal FastAPI service that accepts JPG or PNG uploads and returns Base64.

## Setup with uv

```bash
uv sync
```

## Run

```bash
uv run uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

## API reference

| Method | Path | Input | Purpose |
|---|---|---|---|
| `GET` | `/health` | none | Liveness check |
| `POST` | `/convert` | multipart form, field `file` | Convert an uploaded file |
| `POST` | `/convert-raw` | raw image bytes as the body | Convert a blob sent as the body |
| `POST` | `/convert-url` | JSON `{"url": "..."}` | Download an image by URL and convert it |
| `POST` | `/inspect` | any body | Temporary diagnostics: show what the service received |

All conversion endpoints accept only JPG and PNG, up to 10 MiB.

The examples use a shell variable for the service address:

```bash
API="https://<api-host>"   # or http://127.0.0.1:8000 when running locally
```

Call the HTTPS address directly. Behind Traefik, plain HTTP answers with a `307` redirect instead of the result.

The JavaScript examples use `fetch`, which works in browsers and Node 18+. In Node, read a file into a `Blob` like this:

```js
import { readFile } from "node:fs/promises";

const blob = new Blob([await readFile("image.png")], { type: "image/png" });
```

### `GET /health`

Returns `{"status": "ok"}` when the service is running.

```bash
curl "$API/health"
```

```js
const res = await fetch(`${API}/health`);
console.log(await res.json()); // { status: "ok" }
```

### `POST /convert`

Upload a file as `multipart/form-data` in a field named `file`.

```bash
curl "$API/convert" -F "file=@image.png"
```

Put `@` before the path. Without it, curl sends the file name as text, and the service answers `422 Expected UploadFile`.

```js
const form = new FormData();
form.append("file", blob, "image.png");

const res = await fetch(`${API}/convert`, { method: "POST", body: form });
const { filename, mime_type, base64 } = await res.json();
```

Don't set the `Content-Type` header yourself here. `fetch` adds it, including the multipart boundary.

Response:

```json
{
  "filename": "image.png",
  "mime_type": "image/png",
  "base64": "iVBORw0KGgo..."
}
```

### `POST /convert-raw`

Send the image bytes as the whole request body, with `Content-Type: image/png` or `image/jpeg`.

```bash
curl "$API/convert-raw" \
  -H "Content-Type: image/png" \
  --data-binary @image.png
```

Use `--data-binary`, not `-d`. `-d` strips line breaks from the file, which corrupts the image.

```js
const res = await fetch(`${API}/convert-raw`, {
  method: "POST",
  headers: { "Content-Type": "image/png" },
  body: blob, // the Blob or ArrayBuffer itself
});
const { mime_type, base64 } = await res.json();
```

Send the bytes unchanged. Don't call `blob.text()`, `response.text()`, or `TextDecoder` on them, and don't put them inside a JSON object. Decoding binary as text replaces bytes with `�` (U+FFFD), and the service rejects the result with `400 Body is not a valid image/png`.

Response:

```json
{
  "mime_type": "image/png",
  "base64": "iVBORw0KGgo..."
}
```

### `POST /convert-url`

Send a JSON body with an `http` or `https` URL. The service downloads the image and converts it.

```bash
curl "$API/convert-url" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com/image.png"}'
```

```js
const res = await fetch(`${API}/convert-url`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ url: "https://example.com/image.png" }),
});
const { filename, mime_type, base64 } = await res.json();
```

For an image URL requiring a Bearer access token, include the optional `token` field:

```bash
jq -n --arg url "https://example.com/image.png" --arg token "$ACCESS_TOKEN" \
  '{url: $url, token: $token}' | curl "$API/convert-url" \
  -H "Content-Type: application/json" --data-binary @-
```

The service sends `Authorization: Bearer <token>` to the image host. A token requires an HTTPS URL; requests without a token also support HTTP. Only provide trusted URLs because the token is sent to the specified host. Freshservice API keys may require a different authentication scheme.

How the download behaves:
- **Content type:** the image host must return `image/png` or `image/jpeg`. It may also return `application/octet-stream` or `binary/octet-stream` if the file starts with a PNG or JPEG signature.
- **Redirects:** up to 5 are followed, for example from a Freshservice `/api/v2/attachments/<id>` URL to its storage link. The token is sent only to the original host and is dropped when a redirect leads to a different host.
- **Timeout:** the download times out after 10 seconds.
- **Pre-signed links:** links such as Freshservice `attachment_url` expire quickly, so call the service right after you get the link.

Response:

```json
{
  "filename": "image.png",
  "mime_type": "image/png",
  "base64": "iVBORw0KGgo..."
}
```

### `POST /inspect`

Temporary diagnostics endpoint. Send exactly what your system would send to a conversion endpoint. It reports what arrived and converts nothing.

```bash
curl "$API/inspect" \
  -H "Content-Type: image/png" \
  --data-binary @image.png
```

```js
const res = await fetch(`${API}/inspect`, {
  method: "POST",
  headers: { "Content-Type": "image/png" },
  body: blob,
});
console.log(await res.json());
```

Response for an intact PNG:

```json
{
  "content_type": "image/png",
  "size_bytes": 6342,
  "first_16_bytes_hex": "89504e470d0a1a0a0000000d49484452",
  "looks_like_png": true,
  "looks_like_jpeg": false,
  "contains_utf8_replacement_char": false
}
```

A PNG starts with `89504e47` and a JPEG with `ffd8ff`. If the hex starts with `efbfbd`, or `contains_utf8_replacement_char` is `true`, the sender decoded the image as text before sending it.

### Verify a result

Compare the service output with a local Base64 encoding of the same file:

```bash
curl -s "$API/convert-raw" -H "Content-Type: image/png" --data-binary @image.png > out.json
[ "$(jq -r .base64 out.json)" = "$(base64 -w 0 image.png)" ] && echo MATCH || echo MISMATCH
```

### Errors

Errors return JSON with a `detail` field:

```json
{ "detail": "Only JPG and PNG files are supported" }
```

| Status | Meaning |
|---|---|
| `400` | Missing file name, empty body or download, or bytes that aren't a valid image of the declared type |
| `413` | Image larger than 10 MiB |
| `415` | Not a JPG or PNG; for `/convert-url`, the message includes the content type the host returned |
| `422` | Malformed request, for example a missing `file` field or a missing or invalid `url` |
| `502` | `/convert-url` couldn't download the image (unreachable host, timeout, a non-2xx response, or more than 5 redirects) |

```js
if (!res.ok) {
  const { detail } = await res.json();
  throw new Error(`base64api ${res.status}: ${JSON.stringify(detail)}`);
}
```

## Docker build and run

```bash
docker build -t base64api:latest .
docker run --rm -p 8000:8000 base64api:latest
```

## Kubernetes deploy

1. Update the container image in `k8s-deployment.yaml`:
  - `your-registry/base64api:latest`
2. Apply manifests:

```bash
kubectl apply -f k8s-deployment.yaml
```

3. Access service in-cluster at `base64api` on port `80`.

## OpenShift notes

This setup is compatible with OpenShift restricted SCC:

- No fixed `runAsUser` is set in the pod spec.
- Container runs as non-root.
- Root filesystem is read-only with writable `/tmp` via `emptyDir`.

Deploy on OpenShift:

```bash
oc apply -f k8s-deployment.yaml
oc apply -f openshift-route.yaml
```

Get the public URL:

```bash
oc get route base64api
```

## Basic VM deployment guide (Docker host)

This section shows a simple path from a bare VM to a running service.

### Option A: Ubuntu or Debian

1. Install Docker:

```bash
sudo apt update
sudo apt install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/$(. /etc/os-release && echo "$ID")/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/$(. /etc/os-release && echo "$ID") $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

2. Optional: allow your user to run Docker without sudo:

```bash
sudo usermod -aG docker "$USER"
newgrp docker
```

3. Build and run the API:

```bash
git clone <your-repo-url>
cd base64API
docker build -t base64api:latest .
docker run -d --name base64api -p 8000:8000 --restart unless-stopped base64api:latest
```

4. Verify:

```bash
curl http://127.0.0.1:8000/health
```

### Option B: RHEL, Rocky, Alma, CentOS Stream

1. Install Docker Engine (using Docker CE repo):

```bash
sudo dnf -y install dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
sudo dnf -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

2. Optional: allow your user to run Docker without sudo:

```bash
sudo usermod -aG docker "$USER"
newgrp docker
```

3. Build and run the API:

```bash
git clone <your-repo-url>
cd base64API
docker build -t base64api:latest .
docker run -d --name base64api -p 8000:8000 --restart unless-stopped base64api:latest
```

4. Verify:

```bash
curl http://127.0.0.1:8000/health
```

### External access note

If accessing from another machine, open TCP port 8000 in the VM firewall/security group and use:

```bash
curl http://<vm-ip>:8000/health
```

## Reverse proxy with Traefik and automatic Let's Encrypt TLS

This option puts Traefik in front of the API and automatically manages TLS certificates.

### Prerequisites

1. A public DNS record (for example `api.example.com`) pointing to your VM public IP.
2. Ports `80` and `443` open on the VM firewall/security group.
3. Docker installed and running.

### Example Docker Compose deployment

Use the committed file in this repo:

- `deploy/traefik/docker-compose.yml`

Copy it to your VM (or clone the repo there), then update these values in that file:

- `api.example.com`
- `admin@example.com`

### Start it

```bash
cd deploy/traefik
mkdir -p letsencrypt
touch letsencrypt/acme.json
chmod 600 letsencrypt/acme.json
docker compose up -d
```

If you changed compose settings and need a clean restart:

```bash
docker compose down
docker compose up -d --force-recreate
```

### Test

```bash
curl https://api.example.com/health
```

Replace:

- `api.example.com` with your real DNS name.
- `admin@example.com` with your real email for Let's Encrypt notices.

### Troubleshooting

If Traefik logs show this error:

- `client version 1.24 is too old. Minimum supported API version is 1.40`

Use the updated compose file in `deploy/traefik/docker-compose.yml` and recreate containers:

```bash
cd deploy/traefik
docker compose down
docker compose up -d --force-recreate
docker compose logs -f traefik
```
