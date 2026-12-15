compose-visit-counter

A two-container app run with Docker Compose: a small Python web app that counts visits, backed by Redis.

I built this to learn multi-container setups, then deliberately broke it four ways and fixed each one. The troubleshooting log below shows how I diagnosed each problem.

Architecture
 your machine ──:8000──► [ web ]  ──"redis:6379"──►  [ redis ]
                         Python app                  database
                                                        │
                                                 redis-data (volume)
web: built from this repo's Dockerfile. Each request to / increments a counter in Redis and returns it.
redis: official redis:7-alpine image. Not published to the host, so only web can reach it, over the Compose network.
Files
File	Purpose
app.py	Web app; connects to Redis using the service name redis
requirements.txt	Python dependency (the Redis client library)
Dockerfile	Builds the web image
docker-compose.yml	Runs both services, plus the network, volume and healthcheck
Run it
bash
docker compose up -d --build
docker compose ps
curl localhost:8000      # Counter: 1, 2, 3...
Stop it
bash
docker compose down        # keeps the data volume
docker compose down -v     # also deletes the data
Design choices
Service-name DNS: the app reaches Redis at host redis, not localhost. Compose provides DNS on its network.
Redis not published: there's no ports: on Redis, so it's only reachable from inside the Compose network.
Persistence: Redis runs with --appendonly yes (every write is logged to disk) and stores its data in the named volume redis-data, mounted at /data.
Healthcheck and startup order: web waits until Redis passes redis-cli ping (depends_on: condition: service_healthy), not just until its container has started.
Layer caching: requirements.txt is copied and installed before app.py, so changing the code doesn't force a slow reinstall of dependencies.
Troubleshooting log

I broke this setup four ways and diagnosed each one from the symptoms.

1. Site won't load: wrong port mapping

Symptom: curl localhost:8000 failed to return the page, even though both containers showed as running.

Investigation:

bash
docker compose ps
# PORTS: 0.0.0.0:8000->5000/tcp

I then checked app.py and found the server listens on port 8000 inside the container.

Cause: the mapping 8000:5000 forwarded traffic to port 5000, where nothing was listening.

Fix:

yaml
    ports:
      - "8000:8000"

Lesson: in ports: "HOST:CONTAINER", the right side must match the port the app actually listens on.

2. "Redis unavailable": localhost inside a container

Symptom:

HTTP/1.0 503 Redis unavailable

The app was up and answering, but it couldn't reach Redis.

Investigation: I opened a shell inside the web container and compared the two names:

bash
docker compose exec web sh
ping -c 2 localhost   # → ::1          (the web container itself)
ping -c 2 redis       # → 172.19.0.2   (the Redis container)

Cause: REDIS_HOST: localhost pointed the app at its own container. Each container has its own network stack, so localhost means "me".

Fix:

yaml
    environment:
      REDIS_HOST: redis

Lesson: to reach another container, use its service name. Compose's DNS resolves it to the current IP, which can change on restart, so never hardcode IPs.

3. Data lost on restart: volume on the wrong path

Symptom: the count went 2, 3, 4, then reset to 1 after docker compose down / up.

Investigation: I looked inside the Redis container:

bash
docker compose exec redis sh
ls -la /data            # fresh appendonlydir, created just now
ls -la /var/lib/redis   # old appendonlydir + dump.rdb from hours earlier

The timestamps showed Redis was writing to /data, while the volume held only the old data.

Cause: the volume was mounted on /var/lib/redis (where Redis stores data when installed directly on Linux), but the official Redis Docker image saves to /data. New writes went into the container's temporary layer, which is deleted on down.

Fix:

yaml
    volumes:
      - redis-data:/data

After the fix, the count jumped back to its old value. The data had been safe in the volume all along, just not mounted where Redis looks.

Lesson: a volume only protects data if it's mounted on the folder the app actually writes to. Check the image's docs rather than assuming.

4. Errors right after startup: "started" isn't "ready"

Symptom: the first requests after every restart failed, then it "fixed itself":

bash
for i in $(seq 1 20); do curl -s -o /dev/null -w "%{http_code}\n" localhost:8000; sleep 1; done
# 000, 503, 503, 503, 200, 200...

(Redis startup was slowed with sleep 15 to simulate loading a large dataset.)

Investigation: the up output showed web starting 0.2 seconds after Redis:

✔ Container redis-1  Started  0.4s
✔ Container web-1    Started  0.6s

Cause: the short form depends_on: - redis only waits for the Redis container to start, not for Redis to be ready to accept connections.

Fix: wait for the healthcheck instead:

yaml
    depends_on:
      redis:
        condition: service_healthy

Result:

✔ Container redis-1  Healthy  16.0s
✔ Container web-1    Started  16.1s
# 000, 200, 200, 200...  (no more 503s)

Lesson: a container being up doesn't mean the app inside is ready. Use a healthcheck to define "ready" and condition: service_healthy to wait for it. Kubernetes has the same idea as readiness probes.

Tools I used to debug
Command	What it told me
docker compose ps	Container status, health and port mappings
docker compose logs <service>	What the app was doing or complaining about
docker compose exec <service> sh	A shell inside a container, to look around
ping / ls inside containers	Which hosts resolve where, and where files actually live
curl -i	The exact HTTP status code and message
docker volume ls / inspect	Which volumes exist and where they're stored
What I learned
A Dockerfile builds one image. Compose builds, networks and runs several.
Ready-made images (like Redis) are pulled. Only my own app needs a Dockerfile.
pip install redis installs the client library (like a database driver), not the database.
One container = one job. The app and the database are separate services.
Containers are disposable: anything not on a volume is lost when the container is removed.
Most failures were configuration, not code: ports, hostnames, paths and startup order.