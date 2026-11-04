#!/usr/bin/env python3
"""Control and verify this local Kafka Connect lab using Python stdlib only."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('orders-source', 'orders-sink')


def configurations():
    return {name: json.loads((ROOT / 'connectors' / filename).read_text())
            for name, filename in zip(NAMES, ('source.json', 'sink.json'))}


def api(method, path, body=None) -> Any:
    port = int(os.environ.get('CONNECT_PORT', '18083'))
    if not 1 <= port <= 65535:
        raise ValueError('CONNECT_PORT must be between 1 and 65535')
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        f'http://127.0.0.1:{port}{path}', data=data, method=method,
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=10) as response:
        raw = response.read()
    return json.loads(raw) if raw else None


def compose(*args, timeout=60):
    result = subprocess.run(['docker', 'compose', *args], cwd=ROOT,
                            capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def sql(service, statement):
    database = {'source-db': 'orders', 'sink-db': 'projection'}[service]
    return compose('exec', '-T', service, 'psql', '-U', 'postgres', '-d', database,
                   '-v', 'ON_ERROR_STOP=1', '-Atc', statement)


def wait_for(label, read, timeout=90):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = read()
            if last:
                return last
        except (urllib.error.URLError, ConnectionError) as error:
            last = str(error)
        time.sleep(0.5)
    raise TimeoutError(f'{label}: timed out; last={last!r}. Inspect make status / make logs.')


def wait_state(name, expected='RUNNING'):
    def ready():
        status = api('GET', f'/connectors/{name}/status')
        components = [status['connector'], *status.get('tasks', [])]
        if any(item['state'] == 'FAILED' for item in components):
            raise RuntimeError(f'{name}: FAILED: {json.dumps(status)}')
        return (bool(status.get('tasks')) and
                all(item['state'] == expected for item in components))
    wait_for(f'{name} {expected}', ready)


def register():
    configs = configurations()
    installed = {item['class'] for item in api('GET', '/connector-plugins')}
    required = {config['connector.class'] for config in configs.values()}
    if not required <= installed:
        raise RuntimeError('Missing connector plugins: ' + ', '.join(sorted(required - installed)))
    for name, config in configs.items():
        api('PUT', f'/connectors/{name}/config', config)
    for name in configs:
        wait_state(name)
    return statuses()


def statuses():
    return {name: api('GET', f'/connectors/{name}/status') for name in NAMES}


def rows():
    if not sql('sink-db', "SELECT to_regclass('public.orders_projection');"):
        return []
    return json.loads(sql('sink-db',
        "SELECT COALESCE(json_agg(json_build_array(id,status,amount) ORDER BY id),'[]') "
        'FROM public.orders_projection;'))


def first_event():
    raw = compose('exec', '-T', 'kafka', '/opt/kafka/bin/kafka-console-consumer.sh',
                  '--bootstrap-server', 'kafka:9092', '--topic', 'lab.public.orders',
                  '--from-beginning', '--max-messages', '1', '--timeout-ms', '15000')
    return json.loads(raw)


def positions():
    return {name: api('GET', f'/connectors/{name}/offsets') for name in NAMES}


def checkpoint_contains_transaction(offsets, transaction_id):
    return any(item['offset'].get('txId') == transaction_id
               for item in offsets.get('offsets', []))


def verify():
    register()
    # Normalize only this lab's two fixture IDs so the check can be repeated.
    sql('source-db', "DELETE FROM public.orders WHERE id=105; "
        "INSERT INTO public.orders VALUES (104,'CREATED',12000) "
        "ON CONFLICT(id) DO UPDATE SET status='CREATED',amount=12000;")
    wait_for('initial row', lambda: rows() == [[104, 'CREATED', 12000]])
    snapshot = first_event()['payload']
    if snapshot['op'] != 'r' or snapshot['after']['id'] != 104:
        raise AssertionError('Expected the initial snapshot record for order 104')
    checks = ['snapshot']

    sql('source-db', "INSERT INTO public.orders VALUES (105,'CREATED',5000);")
    wait_for('insert', lambda: rows() == [[104, 'CREATED', 12000], [105, 'CREATED', 5000]])
    checks.append('insert')
    sql('source-db', "UPDATE public.orders SET status='PAID' WHERE id=104;")
    wait_for('update', lambda: rows() == [[104, 'PAID', 12000], [105, 'CREATED', 5000]])
    checks.append('update')
    sql('source-db', 'DELETE FROM public.orders WHERE id=105;')
    wait_for('delete', lambda: rows() == [[104, 'PAID', 12000]])
    checks.append('delete')

    api('PUT', '/connectors/orders-sink/pause')
    try:
        wait_state('orders-sink', 'PAUSED')
        shipped_tx = int(sql('source-db',
            "WITH changed AS (UPDATE public.orders SET status='SHIPPED' WHERE id=104 RETURNING id) "
            'SELECT pg_current_xact_id()::text FROM changed;'))
        wait_for('source checkpoints this exact transaction while sink is paused',
                 lambda: checkpoint_contains_transaction(
                     api('GET', '/connectors/orders-source/offsets'), shipped_tx))
        if rows() != [[104, 'PAID', 12000]]:
            raise AssertionError('Paused sink unexpectedly applied the new row state')
    finally:
        api('PUT', '/connectors/orders-sink/resume')
    wait_state('orders-sink')
    wait_for('sink resumes', lambda: rows() == [[104, 'SHIPPED', 12000]])
    checks.append('sink_pause_resume')

    compose('restart', 'connect')
    wait_for('worker REST after restart', lambda: api('GET', '/'))
    for name in NAMES:
        wait_state(name)
    sql('source-db', "UPDATE public.orders SET status='DELIVERED' WHERE id=104;")
    wait_for('post-restart update', lambda: rows() == [[104, 'DELIVERED', 12000]])
    checks.append('worker_restart')
    offsets = positions()
    return {'result': 'PASS', 'checks': checks, 'rows': rows(),
            'snapshot_operation': snapshot['op'],
            'source_offsets': offsets['orders-source'],
            'sink_offsets': offsets['orders-sink']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('config', 'register', 'status', 'rows',
                                             'events', 'positions', 'verify'))
    args = parser.parse_args()
    actions = {'config': configurations, 'register': register, 'status': statuses,
               'rows': rows, 'events': first_event, 'positions': positions, 'verify': verify}
    try:
        print(json.dumps(actions[args.command](), ensure_ascii=False, indent=2))
    except (RuntimeError, ValueError, KeyError, TimeoutError, urllib.error.URLError,
            subprocess.TimeoutExpired) as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
