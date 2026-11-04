"""CLI contracts and opt-in tests against the real Compose pipeline."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'scripts/lab.py'
SOURCE_CLASS = 'io.debezium.connector.postgresql.PostgresConnector'
SINK_CLASS = 'io.debezium.connector.jdbc.JdbcSinkConnector'


def run_cli(*args, port=None):
    env = dict(os.environ)
    if port:
        env['CONNECT_PORT'] = str(port)
    return subprocess.run([sys.executable, str(CLI), *args], cwd=ROOT,
                          env=env, capture_output=True, text=True, timeout=300)


@contextmanager
def controlled_connect(plugins, status):
    """Use a real HTTP boundary to inject otherwise rare REST failures."""
    writes = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def respond(self, body):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == '/connector-plugins':
                self.respond([{'class': c} for c in plugins])
            else:
                self.respond(status)

        def do_PUT(self):
            body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
            writes.append((self.path, json.loads(body)))
            self.respond({'name': self.path.split('/')[2]})

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, writes
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


class CliContracts(unittest.TestCase):
    def test_config_describes_the_actual_source_and_sink(self):
        result = run_cli('config')
        self.assertEqual(result.returncode, 0, result.stderr)
        configs = json.loads(result.stdout)
        self.assertEqual(configs['orders-source']['connector.class'], SOURCE_CLASS)
        self.assertEqual(configs['orders-source']['publication.autocreate.mode'], 'disabled')
        sink = configs['orders-sink']
        self.assertEqual(sink['connector.class'], SINK_CLASS)
        self.assertEqual(sink['primary.key.mode'], 'record_key')
        self.assertEqual(sink['insert.mode'], 'upsert')
        self.assertEqual(sink['delete.enabled'], 'true')
        self.assertEqual(sink['collection.name.format'], 'orders_projection')
        self.assertNotIn('transforms', sink)  # This sink accepts the native envelope.

    def test_checkpoint_rejects_an_unrelated_earlier_flush(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('connect_lab', CLI)
        assert spec is not None and spec.loader is not None
        lab = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lab)
        self.assertTrue(hasattr(lab, 'checkpoint_contains_transaction'))
        old = {'offsets': [{'offset': {'txId': 41}}]}
        current = {'offsets': [{'offset': {'txId': 42}}]}
        self.assertFalse(lab.checkpoint_contains_transaction(old, 42))
        self.assertFalse(lab.checkpoint_contains_transaction({'offsets': []}, 42))
        self.assertTrue(lab.checkpoint_contains_transaction(current, 42))

    def test_missing_plugin_is_rejected_before_connector_writes(self):
        with controlled_connect([], {}) as (port, writes):
            result = run_cli('register', port=port)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Missing connector plugins', result.stderr)
        self.assertEqual(writes, [])

    def test_failed_task_is_not_reported_as_running(self):
        failed = {'connector': {'state': 'RUNNING'},
                  'tasks': [{'id': 0, 'state': 'FAILED', 'trace': 'injected DB error'}]}
        with controlled_connect([SOURCE_CLASS, SINK_CLASS], failed) as (port, writes):
            result = run_cli('register', port=port)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('FAILED', result.stderr)
        self.assertIn('injected DB error', result.stderr)
        self.assertTrue(writes)


@unittest.skipUnless(os.environ.get('PIPELINE_TESTS') == '1', 'opt-in real Docker pipeline')
class RealPipeline(unittest.TestCase):
    def test_snapshot_changes_pause_and_restart(self):
        result = run_cli('verify')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['result'], 'PASS')
        self.assertEqual(report['checks'], ['snapshot', 'insert', 'update', 'delete',
                                          'sink_pause_resume', 'worker_restart'])
        self.assertEqual(report['rows'], [[104, 'DELIVERED', 12000]])
        self.assertTrue(report['source_offsets']['offsets'])
        self.assertTrue(report['sink_offsets']['offsets'])


if __name__ == '__main__':
    unittest.main()
