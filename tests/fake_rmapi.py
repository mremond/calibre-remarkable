"""A program that stands in for rmapi, to see what the plugin runs and answers.

make_fake_rmapi writes a Python script. For each call it logs the arguments,
standard input, the connection file variable, the size of any file argument and
the environment, then answers the first rule whose argument pattern matches
(fnmatch per argument, the program's own name left out). The answers are texts
copied from real rmapi v0.0.35 runs (tests/fixtures/rmapi).
"""
import json
import os
import stat
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'rmapi'

SCRIPT = '''import fnmatch, json, os, sys, time
spec = json.load(open({spec!r}))
args = sys.argv[1:]
stdin = '' if sys.stdin.isatty() else sys.stdin.read()
files = {{a: os.path.getsize(a) for a in args if os.path.isfile(a)}}
with open({log!r}, 'a') as log:
    log.write(json.dumps({{'args': args, 'stdin': stdin, 'files': files,
                          'config': os.environ.get('RMAPI_CONFIG'),
                          'env': dict(os.environ)}}) + '\\n')
for rule in spec['rules']:
    pattern = rule['args']
    if len(pattern) == len(args) and all(fnmatch.fnmatchcase(a, p) for a, p in zip(args, pattern)):
        if rule.get('write_config') and os.environ.get('RMAPI_CONFIG'):
            with open(os.environ['RMAPI_CONFIG'], 'w') as f:
                f.write('devicetoken: fake-device-token\\nusertoken: fake-user-token\\n')
        time.sleep(rule.get('sleep', 0))
        sys.stdout.write(rule.get('stdout', ''))
        sys.stderr.write(rule.get('stderr', ''))
        sys.exit(rule.get('rc', 0))
sys.stderr.write('fake rmapi: no rule for ' + json.dumps(args))
sys.exit(99)
'''


def fixture(name):
    return (FIXTURES / name).read_text(encoding='utf-8')


class FakeRmapi:
    def __init__(self, directory, rules):
        self.program = str(Path(directory) / 'rmapi')
        self.log = Path(directory) / 'calls.jsonl'
        spec = Path(directory) / 'rules.json'
        spec.write_text(json.dumps({'rules': rules}))
        body = Path(directory) / 'fake_rmapi_body.py'
        body.write_text(SCRIPT.format(spec=str(spec), log=str(self.log)))
        # A shell wrapper, because a #! line cannot hold a path with spaces.
        Path(self.program).write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, body))
        os.chmod(self.program, os.stat(self.program).st_mode | stat.S_IXUSR)

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]


def rule(args, stdout='', stderr='', rc=0, **extra):
    return dict(args=args, stdout=stdout, stderr=stderr, rc=rc, **extra)
