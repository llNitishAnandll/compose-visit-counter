import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import redis
from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest

r = redis.Redis(
    host=os.environ.get("REDIS_HOST", "redis"),
    port=int(os.environ.get("REDIS_PORT", "6379")),
    socket_timeout=5,
    socket_connect_timeout=5,
)

metrics_registry = CollectorRegistry()
http_requests = Counter(
    "app_http_requests",
    "HTTP requests served by status",
    ["status"],
    registry=metrics_registry,
)
http_errors = Counter(
    "app_http_errors",
    "HTTP error responses by status",
    ["status"],
    registry=metrics_registry,
)
counter_value = Gauge(
    "app_counter",
    "Current Redis counter value",
    registry=metrics_registry,
)
redis_errors = Counter(
    "app_redis_errors",
    "Redis operations that failed",
    registry=metrics_registry,
)


class Handler(BaseHTTPRequestHandler):
    def send_body(self, status, body, content_type="text/plain; charset=utf-8"):
        http_requests.labels(status=str(status)).inc()
        if status >= 400:
            http_errors.labels(status=str(status)).inc()

        encoded_body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded_body)))
        self.end_headers()
        self.wfile.write(encoded_body)

    def do_GET(self):
        path = urlsplit(self.path).path

        if path == "/metrics":
            body = generate_latest(metrics_registry)
            self.send_response(200)
            self.send_header(
                "Content-Type",
                "text/plain; version=0.0.4; charset=utf-8",
            )
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path != "/":
            self.send_body(404, "Not Found\n")
            return

        try:
            count = r.incr("counter")
        except redis.RedisError:
            redis_errors.inc()
            self.send_body(503, "Redis unavailable\n")
            return

        counter_value.set(count)
        self.send_body(200, f"Counter: {count}\n")


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
