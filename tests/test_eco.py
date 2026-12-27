import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from farmnow import statviews

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / 'config/eco.json').read_text(encoding='utf-8'))


def test_eco_snapshot():
    counts = Counter()
    soy = {}
    assert len(CFG['crops']) == 92
    for year, source in CFG['sources'].items():
        assert source['page'].startswith('https://www.enviagro.go.kr/portal/reference/reference_view.do?')
        assert re.fullmatch('[0-9a-f]{64}', source['xlsx_sha256'])
    for name, sha in CFG['crops'].items():
        raw = (ROOT / 'static/eco' / (sha[:16] + '.json')).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == sha
        data = json.loads(raw)
        assert data['crop'] == name
        values = {}
        sums = defaultdict(lambda: [0., 0., 0.])
        for y, p, d, org, np, total in data['rows']:
            assert str(y) in CFG['sources'] and (not d or p)
            for label in (name, p, d):
                assert not label or re.fullmatch(r'[가-힣0-9(][가-힣0-9 ()·-]*', label)
            key = y, p, d
            assert key not in values
            assert math.isclose(org+np, total, abs_tol=1e-7)
            assert all(math.isfinite(n) and n >= 0 for n in (org, np, total))
            values[key] = org, np, total
            counts[bool(p) + bool(d)] += 1
            if p:
                parent = y, p if d else '', ''
                for i, n in enumerate(values[key]):
                    sums[parent][i] += n
            elif name == '콩':
                soy[y] = total
        assert set(sums) == {k for k in values if not k[2]}
        for k, parts in sums.items():
            assert all(math.isclose(x, z, abs_tol=1e-6) for x, z in zip(values[k], parts))
    assert counts == {0: 445, 1: 5895, 2: 43211}
    assert soy == {2021: 986.08054, 2022: 961.190223, 2023: 1026.435082,
                   2024: 1078.701897, 2025: 1225.101506}


def test_eco_cross_links():
    for slug, name, group, *_ in statviews.ITEMS:
        if group != '축산':
            assert ('파' if slug == 'greenonion' else name) in CFG['crops']
