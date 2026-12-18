# compose-visit-counter

A visit-counter app run with Docker Compose: a small Python web app backed by Redis, with Nginx in front as a reverse proxy.

I built this to learn multi-container setups, then extended it step by step:

1. The app and Redis with Docker Compose, then four deliberate break/fix rounds
2. Nginx as a reverse proxy in front of the app
3. HTTPS with a self-signed certificate
4. Load balancing across several copies of the app
5. Blue-green deployment, switching between two app versions with zero downtime

## Architecture

```
                         ┌──► web-blue  (counter-web:1.0) ──┐
 you ──HTTPS :8443──► Nginx                                  ├──► redis ──► redis-data (volume)
     ──HTTP  :8080──►  │  └──► web-green (counter-web:2.0) ──┘
     (redirects to HTTPS)

 Nginx sends traffic to ONE colour at a time.
```

- **nginx**: the only service reachable from the host. Terminates HTTPS, redirects HTTP to HTTPS, and forwards requests to the live app.
- **web-blue / web-green**: two versions of the app, built as tagged images. Neither publishes a port, so they're only reachable through Nginx.
- **redis**: official `redis:7-alpine`, with AOF persistence on a named volume. Not published to the host.

## Files

| File | Purpose |
|---|---|
| `app.py` | Web app. Increments a counter in Redis and shows which version answered |
| `requirements.txt` | Python dependency (the Redis client library) |
| `Dockerfile` | Builds the app image |
| `docker-compose.yml` | Runs Nginx, both app versions and Redis |
| `nginx/conf.d/default.conf` | Nginx config: HTTP redirect, HTTPS, and which colour is live |
| `nginx/certs/server.crt` | Self-signed certificate (public) |
| `nginx/certs/server.key` | Private key. **Not committed.** Listed in `.gitignore` |

## Run it

The two app versions run from pre-built image tags, so build them first:

```bash
docker build -t counter-web:1.0 .
# change app.py for the new version, then:
docker build -t counter-web:2.0 .
```

Create a self-signed certificate (once):

```bash
mkdir -p nginx/certs
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout nginx/certs/server.key \
  -out nginx/certs/server.crt \
  -subj "/CN=localhost"
```

Start everything:

```bash
docker compose up -d
docker compose ps
curl -k https://localhost:8443     # the live version
curl -I http://localhost:8080      # 301 redirect to HTTPS
```

`-k` is needed because the certificate is self-signed, so curl can't verify who issued it. Browsers show a warning for the same reason. A real site would use a certificate from a trusted authority such as Let's Encrypt or AWS Certificate Manager.

## Stop it

```bash
docker compose down        # keeps the data volume
docker compose down -v     # also deletes the data
```

---

## Step 1: Nginx as a reverse proxy

Before, the app was published directly on port 8000. Now Nginx takes all the traffic and forwards it to the app, which has no published port.

```nginx
location / {
    proxy_pass http://web-blue:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

- `proxy_pass` uses the **service name**, not `localhost`. Inside the Nginx container, `localhost` is Nginx itself.
- The `proxy_set_header` lines pass the original visitor's details to the app. Without them, every request would look like it came from Nginx.
- A `502 Bad Gateway` means Nginx is working, but the app behind it didn't answer, for example because it was still starting up.

## Step 2: HTTPS

```nginx
server {
    listen 80;
    return 301 https://$host:8443$request_uri;
}

server {
    listen 443 ssl;
    ssl_certificate     /etc/nginx/certs/server.crt;
    ssl_certificate_key /etc/nginx/certs/server.key;
    ...
}
```

- **TLS termination:** Nginx handles the encryption. Inside the Docker network, traffic to the app stays plain HTTP, so the app needs no changes.
- Port 80 only redirects. The HTTPS port is published as `8443:443`, so the redirect includes `:8443`.
- The certificate is public. The private key is secret and must never be committed to Git.

## Step 3: Load balancing

```bash
docker compose up -d --scale web=3
```

- Docker's DNS gives one service name **several IP addresses**, one per copy. Nginx rotates requests between them.
- This only works because the app doesn't publish a port. Three copies can't all bind the same host port.
- The copies are **stateless**: all data lives in Redis, so it doesn't matter which copy answers, and the count stays in order.

## Step 4: Blue-green deployment

Two versions run side by side. Nginx sends all traffic to one of them. To release, switch Nginx to the other. To roll back, switch it back.

```yaml
web-blue:
  image: counter-web:1.0
  environment:
    - APP_VERSION=blue

web-green:
  image: counter-web:2.0
  environment:
    - APP_VERSION=green
```

Each colour runs a **pre-built image tag** rather than `build: .`. With `build: .`, the next rebuild would update both colours from whatever `app.py` currently says, and the old version would no longer be available to roll back to.

### Releasing

```bash
# 1. Test green privately, while users still see blue
docker compose exec nginx wget -qO- http://web-green:8000

# 2. Switch
sed -i 's#web-blue:8000#web-green:8000#' nginx/conf.d/default.conf
docker compose exec nginx nginx -t          # validate the config
docker compose exec nginx nginx -s reload   # apply it
```

### Rolling back

```bash
sed -i 's#web-green:8000#web-blue:8000#' nginx/conf.d/default.conf
docker compose exec nginx nginx -t
docker compose exec nginx nginx -s reload
```

### Result

With a request every half-second during both switches:

```
version: blue
version: blue
version: green    ← switched
version: green
...
version: blue     ← rolled back
version: blue
```

Every request got an answer, with no errors or gaps.

**Why `reload` and not `restart`:** a restart stops Nginx and starts it again, so for a few seconds nothing is listening and requests fail. A reload lets the old workers finish their requests while new workers start with the new config.

---

## Troubleshooting log

### 1. Site won't load: wrong port mapping

**Symptom:** the page didn't load, though both containers were running.

**Investigation:** `docker compose ps` showed `8000->5000/tcp`, but `app.py` listens on port **8000**.

**Fix:** `ports: - "8000:8000"`. The right side must match the port the app listens on.

### 2. "Redis unavailable": `localhost` inside a container

**Symptom:** `HTTP 503 Redis unavailable`.

**Investigation:**
```bash
docker compose exec web sh
ping -c 2 localhost   # → ::1          (the web container itself)
ping -c 2 redis       # → 172.19.0.2   (the Redis container)
```

**Fix:** `REDIS_HOST: redis`. Inside a container, `localhost` means that container, so other containers are reached by service name.

### 3. Data lost on restart: volume on the wrong path

**Symptom:** the count reset to 1 after `down` and `up`.

**Investigation:** inside the Redis container, `/data` had fresh files and `/var/lib/redis` had only old ones.

**Fix:** `redis-data:/data`. The official Redis image saves to `/data`, unlike Redis installed directly on Linux, which uses `/var/lib/redis`.

### 4. Errors right after startup: "started" isn't "ready"

**Symptom:** `503` for the first few seconds after every restart.

**Investigation:** the app started 0.2 seconds after Redis's container, before Redis was accepting connections.

**Fix:** `depends_on: redis: condition: service_healthy`, using Redis's healthcheck.

### 5. Nginx mount error: "not a directory"

**Symptom:** Nginx failed to start: `Are you trying to mount a directory onto a file?`

**Investigation:** the Compose file pointed at a misspelt folder. Docker couldn't find the file, so it created an empty **folder**, owned by root, with that name.

**Fix:** corrected the path, deleted the folder with `sudo`, and recreated the container. With a bind mount, the file must exist before `docker compose up`.

### 6. Scaled copies getting no traffic

**Symptom:** after `--scale web=3`, every request still went to `web-1`.

**Investigation:** `nslookup web` inside Nginx returned three IPs, but Nginx had started before the new copies existed. It looks up names once, at startup.

**Fix:** restarted Nginx so it looked the name up again. Real setups use something that watches for changes, such as Kubernetes Services, AWS target groups, or Nginx's `resolver` setting.

### 7. Blue-green switch had no effect

**Symptom:** after changing `proxy_pass` to green and reloading, traffic stayed on blue.

**Investigation:**
```bash
grep proxy_pass nginx/default.conf                                       # web-green
docker compose exec nginx grep proxy_pass /etc/nginx/conf.d/default.conf # web-blue
```
The file on the host had changed, but the container still saw the old one.

**Cause:** `sed -i` writes a new file and swaps it in. A single-file bind mount stays attached to the original file, so the container never saw the change.

**Fix:** mounted the **folder** instead (`./nginx/conf.d:/etc/nginx/conf.d:ro`), so replaced files show up inside the container.

---

## Tools I used to debug

| Command | What it told me |
|---|---|
| `docker compose ps` | Container status, health, port mappings and image tags |
| `docker compose logs <service>` | Which copy handled each request, and errors |
| `docker compose exec <service> sh` | A shell inside a container |
| `nslookup`, `ping`, `ls` inside containers | Name resolution and where files actually live |
| `nginx -t` / `nginx -T` | Whether the config is valid, and what Nginx has actually loaded |
| `curl -i`, `curl -I`, `curl -k` | Status codes, redirects, and HTTPS with a self-signed certificate |

## What I learned

- A **Dockerfile** builds one image. **Compose** builds, networks and runs several.
- Containers find each other by **service name**. `localhost` means the container itself.
- Containers are disposable. Anything not on a volume is lost when the container is removed.
- "Started" isn't "ready". Healthchecks define ready.
- A **reverse proxy** hides the app behind one front door, which is where HTTPS and load balancing happen.
- **Stateless** app copies can be scaled freely because the data lives elsewhere.
- **Deploy image tags, not folders.** Tagged images are frozen versions, which is what makes rollback possible.
- **Blue-green** gives zero-downtime releases and instant rollback.
- If a config will change while the container runs, **mount the folder**, not the single file.
- Check what a container actually loaded, not just the file on the host.