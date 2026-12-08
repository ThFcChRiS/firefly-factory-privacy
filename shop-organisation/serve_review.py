"""Serve only the owner gallery on loopback behind a capability URL."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets


def serve(gallery, ready):
    content = gallery.read_bytes()
    route = "/" + secrets.token_urlsafe(32) + "/"

    class Gallery(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path != route:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)

    with ThreadingHTTPServer(("127.0.0.1", 0), Gallery) as server:
        temp = ready.with_suffix(".tmp")
        temp.write_text(json.dumps({"port": server.server_port, "route": route}), encoding="ascii")
        temp.replace(ready)
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gallery", type=Path)
    parser.add_argument("ready", type=Path)
    args = parser.parse_args()
    serve(args.gallery, args.ready)
