"""Essai isolé Geny, R1C1 du 13 décembre 2026. Référence locale du 12 décembre."""
import hashlib, json, os, re, subprocess, time
from pathlib import Path

REFERENCE = {
    1: (2825050, '2825050-majuscule', 40, '8m9m2m7mDmDmDa3mDmDm', 'ed492f20fde7fd71dea232ddcd467bccba5d4e62c3709d7104ff00bc4b1513bc'),
    2: (2827816, '2827816-madina-mesloise', 21, '2a7m5a5m5a5m(25)3m6a5m', '893740e09318d0ecd39fc127e2e1be230bea702f1731a79b4c0974b628c4272f'),
    3: (2827825, '2827825-maya-des-genets', 22, '5m8m4m5m9a7m5m3m5mDa', '5bcbb4e4845809982956c18c0253d4e470cb3b64813faf0ec1dc7c910cfe66c9'),
    4: (2820740, '2820740-maya-gerbehaye', 25, 'Dm2mDa0a8a3mDm7a4a9a', '00fc954c9a180da859523d5c7e2d67c9fdb8404f13c3bddeb051990d54c32382'),
    5: (2837169, '2837169-minilady-de-choc', 19, '7m0mDa0m1mDm7m4m2m4m', '0ce064aab06ab3234827069c59d9e610d5f52c3ab76d556250319bb2c279944f'),
    6: (2821496, '2821496-mygirl-des-forges', 21, '3m0a2mDa5m9aDaDa4m8a', 'bdbdc4b22152b0aef58880e6d65029dd4c6adc8d2e5b05990b45aab2fec425e3'),
    7: (2853344, '2853344-malouines-quesnot', 26, '1m1a3a5mDa1aDaDa3a1a', '2c37564d26966532801c2997d7189a2c2e97988c5ab3eaf296dc29156d459520'),
    8: (2814728, '2814728-morning-news', 20, '4a7a3a0a0aDa7a(25)4aDa', 'a1649a8eab047008f626a99036d8d6a5eb342a42c834bffcf9938dc6299b7c69'),
    9: (2842132, '2842132-mahiz-de-guez', 13, '2mDa2mDaDa2m0a2m(25)1m', 'cc67f2c57c6800bad0177885ae3fe89c84aa0d5f7cd5ebe10840d784ad9fc585'),
    10: (2814709, '2814709-miratissime', 34, 'DaDm6mDmDmDmDmDmDm6m', 'e5cd36b790c2b60ad7d3c4f66237b7132aea866ae8ce280828cc0d95dbd96d86'),
    11: (2848309, '2848309-millesima', 8, '1m1mDmDm(25)1mDm1m1m', '9c6d9f3d2ba203aeb2fb0696f16c3a6f1154584c8e293c22aab286a9ea1f50f0'),
}

replay = os.getenv('REPLAY') == '1'
report = []
valid = {}
out = Path('rapport')
out.mkdir(exist_ok=True)


def read(path, fixture):
    if replay:
        return 200, Path(fixture).read_text()
    proc = subprocess.run(['curl', '-sSL', '--max-time', '25', '-w', '%{http_code}',
                           'https://www.geny.com/' + path], capture_output=True)
    if proc.returncode:
        return 0, ''
    return int(proc.stdout[-3:]), proc.stdout[:-3].decode('utf8', 'replace')


def fetch(path, fixture, label, second=False):
    code, html = read(path, fixture)
    status = str(code)
    if code == 429 or 'Trop de requêtes - Geny' in html:
        status = '429'
    elif code == 200:
        status = 'OK'
    item = dict(target=label, attempt=2 if second else 1, http=code, status=status)
    report.append(item)
    print(label, item['attempt'], code, status, flush=True)
    return item, html


def parse(i, html):
    ident, slug, count, music, expected = REFERENCE[i]
    stream = ''.join(json.loads(m)[1] for m in re.findall(
        r'self\.__next_f\.push\((\[1,.*?\])\)</script>', html))
    rows = json.JSONDecoder().raw_decode(stream.split('"performances":', 1)[1])[0]
    seen, results, seq = set(), [], []
    for row in rows:
        course = row['course']
        date = row['reunion']['dateReunion']
        if row['cheval']['id'] != ident or course['id'] in seen:
            raise ValueError('identité ou doublon')
        seen.add(course['id'])
        if date >= '2026-12-13' or row['etatParticipation'] != 'PARTANT':
            continue
        if row['incident'] == 'DISQUALIFIE_ALLURES_IRREGULIERES':
            pos = 'D'
        elif row['rang'] is not None:
            pos = str(row['rang'])
        else:
            continue
        results.append([course['id'], date, pos])
        seq.append(('0' if len(pos)>1 else pos) + course['specialite'][0].lower())
    digest = hashlib.sha256(json.dumps(sorted(results)).encode()).hexdigest()
    recent = re.findall('[0-9D][am]', music)
    matches = sum(x == y for x, y in zip(recent, seq))
    ok = len(results) == count and digest == expected and matches == len(recent)
    return dict(raw=len(rows), retained=len(results), matches=matches, identical=ok)


def run():
    item, html = fetch('chevaux/2026-12-13', 'gl', 'index')
    if item['status'] != 'OK':
        return
    index = {}
    for block in html.replace(r'\"', '"').split('"cheval":')[1:]:
        if '"idCourse":1704534,' not in block:
            continue
        horse = json.JSONDecoder().raw_decode(block)[0]
        races = json.JSONDecoder().raw_decode(block.split('"participations":')[1])[0]
        for race in races:
            if race['idCourse'] == 1704534:
                index[race['numeroCheval']] = (horse['id'], str(horse['id'])+'-'+horse['slug'])
    if index != {i: ref[:2] for i, ref in REFERENCE.items()}:
        item['status'] = 'index divergent'
        return
    pending = list(REFERENCE)
    for second in (False, True):
        for i in pending.copy():
            if not replay:
                time.sleep(8 if second else 1.5)
            item, html = fetch('cheval/'+index[i][1], 'g'+str(i)+('b' if second else ''), i, second)
            if item['status'] == '429':
                if second:
                    return
                if not replay:
                    time.sleep(65)
                continue
            if item['status'] != 'OK':
                return
            pending.remove(i)
            try:
                item.update(parse(i, html))
                valid[i] = item
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                item['status'] = type(exc).__name__


try:
    run()
finally:
    totals = {k:sum(r[k] for r in valid.values()) for k in ('raw','retained','matches','identical')}
    print('BILAN', len(valid), totals)
    (out/'controle.json').write_text(json.dumps(dict(replay=replay, attempts=report, totals=totals), indent=2))
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            print('### Geny R1C1 • 13 décembre 2026', totals, file=f)
            print('\nCible | Essai | HTTP | Contenu | Retenues | Conforme\n---|---|---|---|---|---', file=f)
            for r in report:
                print(' | '.join(str(r.get(k, '')) for k in ('target','attempt','http','status','retained','identical')), file=f)
if totals['identical'] != 11:
    raise SystemExit('Comparaison incomplète ou divergente')
