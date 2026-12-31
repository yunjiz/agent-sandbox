"""Stands in for the model server, so the tests run without one: python tests/fake-model.py

The scripted agent never asks a model anything. The tests only check that one is there.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        found = self.path == "/v1/models"
        body = json.dumps({"object": "list", "data": [{"id": "fake", "object": "model"}]} if found else {}).encode()
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    # Sandboxes reach it through the model proxy, which does not come from 127.0.0.1.
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
