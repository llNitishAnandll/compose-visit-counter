import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import redis

r = redis.Redis(
    host=os.environ.get("REDIS_HOST", "redis"),
    port=int(os.environ.get("REDIS_PORT", "6379")),
    socket_timeout=5,
    socket_connect_timeout=5,
)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path != "/":
            self.send_error(404)
            return
        try:
            count = r.incr("counter")
        except redis.RedisError:
            self.send_error(503, "Redis unavailable")
            return
        body = f"Counter: {count}\n".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
