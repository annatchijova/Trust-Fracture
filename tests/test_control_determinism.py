"""Reproduce Level 5 seals across fresh processes and reversed catalogs."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

FIXTURES = Path(__file__).with_name('fixtures')
VERIFIER = Path(__file__).resolve().parents[1] / 'scripts' / 'verify_finding.py'


def test_comparison_seal_survives_reordered_catalogs_and_hash_seeds(tmp_path: Path) -> None:
    digests = []
    for run in range(2):
        env = dict(os.environ, PYTHONHASHSEED=str(run + 1))
        databases = []
        for variant in ('before', 'after'):
            catalog = json.loads((FIXTURES / f'control_comparison_{variant}.json').read_text())
            if run:
                catalog['nodes'].reverse()
                catalog['relationships'].reverse()
            source = tmp_path / f'{variant}-{run}.json'
            source.write_text(json.dumps(catalog))
            database = tmp_path / f'{variant}-{run}.rl'
            loaded = subprocess.run([sys.executable, '-m', 'trust_fracture.cli', 'load', str(source), '--database', str(database)], env=env, capture_output=True, text=True)
            assert loaded.returncode == 0, loaded.stderr
            databases.append(database)
        output = tmp_path / f'comparison-{run}.json'
        compared = subprocess.run([sys.executable, '-m', 'trust_fracture.cli', 'compare-configurations', '--before', str(databases[0]), '--after', str(databases[1]), '--source', 'source', '--target', 'target', '--actor', 'tool', '--operation', 'operation', '--control', 'control-main', '--control', 'control-bypass', '--comparison-id', 'reproducible', '--max-hops', '4', '--out', str(output)], env=env, capture_output=True, text=True)
        assert compared.returncode == 0, compared.stderr
        document = json.loads(output.read_text())
        digests.append((document['digest'], document['payload']['before']['digest'], document['payload']['after']['digest']))
        for name, envelope in [('outer', document), ('before', document['payload']['before']), ('after', document['payload']['after'])]:
            artifact = tmp_path / f'{name}-{run}.json'
            artifact.write_text(json.dumps(envelope))
            verified = subprocess.run([sys.executable, '-I', '-S', str(VERIFIER), str(artifact)], capture_output=True, text=True)
            assert verified.returncode == 0, verified.stderr
    assert digests[0] == digests[1]
