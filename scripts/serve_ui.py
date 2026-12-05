#!/usr/bin/env python3
"""Serve the Angular production build and proxy /api to the isolated API."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, api_target, **kwargs):
        self.api_target = api_target
        super().__init__(*args, **kwargs)

    def proxy(self):
        length = int(self.headers.get('Content-Length', '0'))
        data = self.rfile.read(length) if length else None
        headers = {name: self.headers[name] for name in ['Content-Type', 'Accept'] if name in self.headers}
        request = Request(self.api_target + self.path, data=data, headers=headers, method=self.command)
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as error:
            response = error
        except URLError:
            self.send_error(502, 'API unavailable')
            return
        with response:
            body = response.read()
            self.send_response(response.status)
            self.send_header('Content-Type', response.headers.get('Content-Type', 'application/json'))
            if response.headers.get('Content-Disposition'):
                self.send_header('Content-Disposition', response.headers['Content-Disposition'])
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

    def do_GET(self):
        if urlsplit(self.path).path.startswith('/api/'):
            return self.proxy()
        # Real assets use the normal file handler; HTML navigation falls back to the SPA entry.
        path = Path(self.translate_path(self.path))
        if path.is_file():
            return super().do_GET()
        if 'text/html' in self.headers.get('Accept', '') or urlsplit(self.path).path == '/':
            self.path = '/index.html'
            return super().do_GET()
        self.send_error(404)

    def do_HEAD(self):
        if urlsplit(self.path).path.startswith('/api/'):
            return self.proxy()
        return super().do_HEAD()

    def do_POST(self):
        if urlsplit(self.path).path.startswith('/api/'):
            return self.proxy()
        self.send_error(405)

    do_PUT = do_POST
    do_DELETE = do_POST


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--api-target', required=True)
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    if not (args.directory / 'index.html').is_file():
        parser.error('Angular build index.html not found')
    handler = partial(Handler, directory=str(args.directory), api_target=args.api_target)
    with ThreadingHTTPServer(('127.0.0.1', args.port), handler) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
