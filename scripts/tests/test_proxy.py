"""Verify download semantics through the actual local HTTP proxy."""
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import unittest
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).parents[1]))
from serve_ui import Handler


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = b'title\nexample\n'
        self.send_response(200)
        self.send_header('Content-Type', 'text/csv')
        self.send_header('Content-Disposition', 'attachment; filename="tasks.csv"')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Proxy(Handler):
    def log_message(self, *args):
        pass


class DownloadTests(unittest.TestCase):
    def test_download_headers_and_body_survive_the_proxy(self):
        upstream = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        proxy = ThreadingHTTPServer(('127.0.0.1', 0), partial(
            Proxy, api_target=f'http://127.0.0.1:{upstream.server_port}'))
        threads = []
        try:
            for server in [upstream, proxy]:
                thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
                thread.start()
                threads.append(thread)
            with urlopen(f'http://127.0.0.1:{proxy.server_port}/api/export-csv', timeout=2) as response:
                self.assertEqual(response.headers['Content-Disposition'], 'attachment; filename="tasks.csv"')
                self.assertEqual(response.headers['Content-Type'], 'text/csv')
                self.assertEqual(response.read(), b'title\nexample\n')
        finally:
            for server in [proxy, upstream]:
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=2)
