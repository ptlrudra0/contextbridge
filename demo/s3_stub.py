#!/usr/bin/env python3
"""A tiny S3-compatible stub, for demoing and testing sync without AWS.

It implements just what ContextBridge uses: PUT object, GET object, HEAD object
and ListObjectsV2. Objects live in memory and vanish when the process exits.

    python3 demo/s3_stub.py --port 9000

    export CONTEXTBRIDGE_S3_BUCKET=demo
    export CONTEXTBRIDGE_S3_ENDPOINT=http://127.0.0.1:9000
    export CONTEXTBRIDGE_S3_REGION=us-east-1
    export AWS_ACCESS_KEY_ID=demo
    export AWS_SECRET_ACCESS_KEY=demo

This is not AWS. It exists so the sync code can be run end to end on a machine
with no account and no network, and so the tests exercise the real boto3 client
path over HTTP.
"""

from __future__ import annotations

import argparse
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

OBJECTS: dict[str, bytes] = {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        return

    def _key(self) -> str:
        return urlparse(self.path).path

    def do_PUT(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        OBJECTS[self._key()] = self.rfile.read(length)
        self.send_response(200)
        self.send_header("ETag", '"stub"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):  # noqa: N802
        body = OBJECTS.get(self._key())
        if body is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Last-Modified", "Sun, 20 Dec 2026 12:00:00 GMT")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        if "list-type" in parse_qs(parsed.query):
            prefix = parse_qs(parsed.query).get("prefix", [""])[0]
            keys = [k for k in OBJECTS if k.lstrip("/").split("/", 1)[-1].startswith(prefix)]
            contents = "".join(
                f"<Contents><Key>{k.lstrip('/').split('/', 1)[-1]}</Key>"
                f"<Size>{len(OBJECTS[k])}</Size>"
                "<LastModified>2026-12-20T12:00:00.000Z</LastModified>"
                "<ETag>&quot;stub&quot;</ETag></Contents>"
                for k in keys
            )
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<Name>stub</Name><Prefix>{prefix}</Prefix>"
                f"<KeyCount>{len(keys)}</KeyCount><MaxKeys>1000</MaxKeys>"
                f"<IsTruncated>false</IsTruncated>{contents}</ListBucketResult>"
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = OBJECTS.get(parsed.path)
        if body is None:
            err = (
                '<?xml version="1.0" encoding="UTF-8"?><Error><Code>NoSuchKey</Code>'
                "<Message>not found</Message></Error>"
            ).encode()
            self.send_response(404)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(err)))
            self.end_headers()
            self.wfile.write(err)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def make_server(port: int = 0) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve_in_background(port: int = 0) -> tuple[ThreadingHTTPServer, int]:
    server = make_server(port)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="minimal S3 stub for ContextBridge demos")
    ap.add_argument("--port", type=int, default=9000)
    args = ap.parse_args()
    srv = make_server(args.port)
    print(f"S3 stub listening on http://127.0.0.1:{srv.server_address[1]}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
