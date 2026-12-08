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

## Endpoints

- `GET /health`
- `POST /convert` (multipart form field name: `file`)
- `POST /convert-raw` (raw image bytes as the request body)
- `POST /convert-url` (JSON body containing a public JPG or PNG URL)

## Example request

```bash
curl -X POST "http://127.0.0.1:8000/convert" \
  -F "file=@/absolute/path/to/image.jpg"
```

Important: use `@` before the file path in `-F`. Without `@`, curl sends plain text instead of a file upload.

## Convert from raw bytes

Send the image bytes directly as the body, with the matching `Content-Type`:

```bash
curl "https://<api-host>/convert-raw" \
  -H "Content-Type: image/png" \
  --data-binary @image.png
```

Binary must not be embedded in a JSON string or otherwise decoded as text; that corrupts the bytes and the request is rejected with `400`.

## Convert from image URL

Send a public JPG or PNG URL when the caller cannot upload a file directly:

```bash
curl -X POST "http://127.0.0.1:8000/convert-url" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com/image.jpg"}'
```

The endpoint accepts `http` and `https` URLs, follows no redirects, and limits downloaded images to 10 MiB.

For a deployment behind the Traefik HTTPS redirect, call the HTTPS URL directly:

```bash
curl "https://<api-host>/convert-url" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com/image.jpg"}'
```

## Example response

```json
{
  "filename": "image.jpg",
  "mime_type": "image/jpeg",
  "base64": "..."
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
