#!/usr/bin/env python3
"""Local educational evidence ledger. Python standard library only."""
import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3


def now():
    return datetime.now(timezone.utc)


def digest(path):
    p = Path(path).expanduser().resolve(strict=True)
    if not p.is_file() or p.stat().st_size > 10_000_000:
        raise ValueError('Evidence must be a regular file smaller than 10 MB')
    return str(p), hashlib.sha256(p.read_bytes()).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,79}', value):
        raise ValueError('Use a short pseudonymous identifier with lowercase letters, digits, - or _')
    return value


class Ledger:
    def __init__(self, root):
        root = Path(root).expanduser()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(root, 0o700)
        self.db = sqlite3.connect(root / 'academy.sqlite3')
        os.chmod(root / 'academy.sqlite3', 0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS attempts (
          id TEXT PRIMARY KEY, learner TEXT NOT NULL, concept TEXT NOT NULL,
          session TEXT NOT NULL, at TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS improvements (
          id TEXT PRIMARY KEY, at TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sources (
          id TEXT PRIMARY KEY, path TEXT NOT NULL, sha256 TEXT NOT NULL, checked TEXT NOT NULL);
        ''')

    def attempt(self, data, at=None):
        at = at or now()
        for key in ('id', 'learner', 'concept', 'session'):
            identifier(data[key])
        assistance = data['assistance']
        if type(assistance) is not int or assistance not in range(5):
            raise ValueError('assistance must be an integer from 0 through 4')
        if type(data['correct']) is not bool or type(data['transfer']) is not bool:
            raise ValueError('correct and transfer must be booleans')
        if data.get('origin') != 'learner':
            raise ValueError('Only actual learner attempts belong in learner evidence')
        if not isinstance(data.get('reasoning'), str):
            raise ValueError('reasoning must be the learner reasoning or an empty string')
        path, sha = digest(data['evidence_file'])
        payload = dict(data, evidence_file=path, evidence_sha256=sha)
        state = 'exposed'
        if data['correct']:
            state = 'supported'
            if assistance == 0 and data['transfer'] and data['reasoning'].strip():
                state = 'independent'
                past = self.db.execute(
                    "SELECT at,session FROM attempts WHERE learner=? AND concept=? AND state IN ('independent','durable')",
                    (data['learner'], data['concept'])).fetchall()
                if any(p['session'] != data['session'] and at - datetime.fromisoformat(p['at']) >= timedelta(days=1) for p in past):
                    state = 'durable'
        with self.db:
            self.db.execute('INSERT INTO attempts VALUES (?,?,?,?,?,?,?)',
                            (data['id'], data['learner'], data['concept'], data['session'],
                             at.isoformat(), state, json.dumps(payload, ensure_ascii=False)))
        return {'id': data['id'], 'state': state, 'evidence_sha256': sha}

    def improvement(self, data):
        identifier(data['id'])
        if data.get('state') not in ('observed', 'proposed', 'tested', 'adopted'):
            raise ValueError('Invalid improvement state')
        if not isinstance(data.get('claim'), str) or not data['claim'].strip():
            raise ValueError('An improvement requires a specific claim')
        if not isinstance(data.get('scope'), str) or not data['scope'].strip():
            raise ValueError('An improvement requires a bounded scope')
        path, sha = digest(data['evidence_file'])
        tests = data.get('tests', [])
        if data['state'] in ('tested', 'adopted'):
            if len(tests) < 2 or len({t['case'] for t in tests}) < 2:
                raise ValueError('Two different test cases are required')
            for t in tests:
                for field in ('baseline', 'candidate'):
                    if type(t[field]) not in (int, float) or not 0 <= t[field] <= 100:
                        raise ValueError('Scores must be finite numbers in 0..100')
                if type(t.get('critical_pass')) is not bool:
                    raise ValueError('Each case requires a critical_pass boolean')
            if data['state'] == 'adopted' and (
                any(t['candidate'] < t['baseline'] or not t['critical_pass'] for t in tests)
                or not any(t['candidate'] > t['baseline'] for t in tests)
            ):
                raise ValueError('Adoption requires a measured improvement and no regression or critical failure')
        payload = dict(data, evidence_file=path, evidence_sha256=sha)
        with self.db:
            self.db.execute('INSERT INTO improvements VALUES (?,?,?,?)',
                            (data['id'], now().isoformat(), data['state'], json.dumps(payload, ensure_ascii=False)))
        return {'id': data['id'], 'state': data['state'], 'evidence_sha256': sha}

    def source(self, data):
        identifier(data['id'])
        path, sha = digest(data['path'])
        with self.db:
            self.db.execute('INSERT INTO sources VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET path=excluded.path,sha256=excluded.sha256,checked=excluded.checked',
                            (data['id'], path, sha, now().isoformat()))
        return {'id': data['id'], 'sha256': sha}

    def status(self):
        sources = []
        for row in self.db.execute('SELECT * FROM sources ORDER BY id'):
            item = dict(row)
            try:
                item['changed'] = digest(item['path'])[1] != item['sha256']
            except (OSError, ValueError):
                item['changed'] = True
                item['unavailable'] = True
            sources.append(item)
        improvements = []
        for row in self.db.execute('SELECT * FROM improvements ORDER BY at'):
            data = json.loads(row['payload'])
            try:
                fresh = digest(data['evidence_file'])[1] == data['evidence_sha256']
            except (OSError, ValueError):
                fresh = False
            improvements.append({'id': row['id'], 'state': row['state'], 'claim': data['claim'],
                                 'scope': data['scope'], 'evidence_fresh': fresh,
                                 'reusable': row['state'] == 'adopted' and fresh})
        return {'attempt_count': self.db.execute('SELECT count(*) FROM attempts').fetchone()[0],
                'sources': sources, 'improvements': improvements}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', default=os.environ.get('ACADEMY_STATE_DIR', str(Path.home() / '.local/share/learn-ai-academy')))
    parser.add_argument('command', choices=['status', 'attempt', 'improvement', 'source'])
    parser.add_argument('--json-file', type=Path)
    args = parser.parse_args()
    try:
        ledger = Ledger(args.state_dir)
        if args.command == 'status':
            result = ledger.status()
        else:
            if args.json_file is None:
                parser.error('--json-file is required for writes')
            result = getattr(ledger, args.command)(json.loads(args.json_file.read_text()))
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        parser.exit(2, f'Ledger rejected operation: {exc}\n')


if __name__ == '__main__':
    main()
