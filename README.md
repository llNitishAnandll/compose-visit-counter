markdown
# compose-visit-counter

A two-container app run with Docker Compose: a Python web app that counts visits, backed by Redis.

## Architecture

your machine ──:8000──► [ web ] ──"redis:6379"──► [ redis ]
Python app database
│
redis-data (volume)

- **web**: built from this repo's `Dockerfile`. Each request to `/` increments a counter in Redis and returns it.
- **redis**: official `redis:7-alpine` image. **Not** exposed to the host, only reachable by `web` on the Compose network.

## Files
| File | Purpose |
|---|---|
| `app.py` | Web app; connects to Redis using the service name `redis` |
| `requirements.txt` | Python dependency (the Redis client library) |
| `Dockerfile` | Builds the `web` image |
| `docker-compose.yml` | Runs both services, network, volume and healthcheck |

## Run it
```bash
docker compose up -d --build
docker compose ps
curl localhost:8000      # Counter: 1, 2, 3...
```

## Stop it
```bash
docker compose down        # keeps the data volume
docker compose down -v     # also deletes the data
```

## Design choices
- **Service-name DNS:** the app reaches Redis at host `redis`, not `localhost`. Compose provides DNS on its network.
- **Redis not published:** no `ports:` on Redis, so it's only reachable from inside the Compose network.
- **Persistence:** Redis runs with `--appendonly yes` and stores data in the named volume `redis-data`, so the count survives `down`/`up`.
- **Healthcheck + startup order:** `web` waits for Redis to pass `redis-cli ping` (`depends_on: condition: service_healthy`), not just for its container to start.
- **Layer caching:** `requirements.txt` is copied and installed before `app.py`, so code changes don't reinstall dependencies.

## What I learned
- A Dockerfile builds one image. Compose builds, networks and runs several.
- Ready-made images (Redis) are pulled. Only my own app needs a Dockerfile.
- `pip install redis` installs the client library, not the database.
- One container = one process. App and database are separate services.
