#!/usr/bin/env python3
"""Owned external HTTP boundary. Scenario state is keyed by unique source + project."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from urllib.parse import parse_qs, urlparse

attempts = {}
lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == '/health':
            self.reply(200, {'status': 'ok'})
            return
        if url.path != '/catalog':
            self.reply(404, {})
            return
        source = parse_qs(url.query).get('source', [''])[0]
        scenario = source.split('-', 1)[0]
        project = self.headers.get('X-Project-ID', '')
        with lock:
            key = (project, source)
            attempts[key] = attempt = attempts.get(key, 0) + 1
        started = time.monotonic()
        status = 200
        if scenario in ['slow', 'navigate', 'double']:
            time.sleep(3)
        if scenario == 'timeout':
            time.sleep(6)
        if scenario.startswith('http'):
            status = int(scenario[4:])
        if scenario.startswith('retry') and attempt == 1:
            status = int(scenario[5:])
        title = {'unicode': '日本語 🚀 café', 'html': '<b>安全</b>', 'quotes': '引用 " と ,',
                 'multiline': '第一行\n第二行', 'long': '長' * 150}.get(scenario, '外部タスク')
        data = [{'id': 'remote-1', 'title': title, 'description': source,
                 'status': scenario if scenario in ['doing', 'done'] else 'todo',
                 'priority': scenario if scenario in ['low', 'high'] else 'medium'}]
        if scenario == 'empty':
            data = []
        if scenario == 'many':
            data = [{**data[0], 'id': str(i), 'title': f'外部 {i:03}'} for i in range(40)]
        if scenario == 'shape':
            data = {'items': data}
        if scenario == 'duplicate':
            data = data * 2
        if scenario == 'oversize':
            data = [{'id': 'big', 'title': 'X' * 110000}]
        print(json.dumps({'source': source, 'project_id': project, 'attempt': attempt,
                          'status': status, 'elapsed': round(time.monotonic()-started, 3)}), flush=True)
        self.reply(status, data, invalid=scenario == 'json')

    def reply(self, status, data, invalid=False):
        raw = b'{broken' if invalid else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()
