"""Pilote manuel, lecture seule sur le cache PMU/Geny."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from bs4 import BeautifulSoup

from pmu_geny.auto_v18 import load, normalize, save
from pmu_geny.cadence_geny import CadenceGeny, INTERVALLE_REPRISE, reprise_serveur
from pmu_geny.echeances_production import course_annulee, instant, pause_geny_active
from pmu_geny.ferrures_geny import documents
from pmu_geny.liaison_chevaux_v22 import nom_geny_concordant
from pmu_geny.rapprochement_v20_6 import norm, rapprocher
from pmu_geny.sources_experts_v23 import matched

HOSTS = {'geny': 'www.geny.com', 'zeturf': 'www.zeturf.fr'}
AGENT = 'PMU-Avis-Research/1.0'
REPO = 'botbolmoshe-ai/pmu-geny-collecteur'
SIGNALS = {
    'forme': r'en (?:pleine |grande |bonne )?forme|en condition|bien couru|reste sur|r[ée]gularit[ée]',
    'progression': r'progress\w*|en am[ée]lioration|monte en puissance',
    'rentree': r'rentr[ée]e|fait son retour|absence|n.a plus couru',
    'preparation': r'pr[ée]par\w+|pr[ée]serv[ée]e?|repris de la fra[îi]cheur|aff[ûu]t\w+',
    'objectif': r'objectif|vis[ée]e? de longue date|course vis[ée]e',
    'engagement': r'engagement|bien engag[ée]|limite du recul|bien situ[ée]',
    'ferrure': r'd[ée]ferr\w+|plaqu[ée]\w*|ferr[ée]\w*|pieds nus',
    'aptitude': r'aptitude|[àa] son affaire sur|appr[ée]cie (?:ce|la|le)|[àa] l.aise sur',
    'intentions': r'on (?:esp[èe]re|vise|compte)|nous (?:esp[ée]rons|visons|comptons)|l.entra[îi]neur (?:vise|esp[èe]re)',
    'opposition': r'opposition|lot (?:relev[ée]|moins relev[ée]|de bonne facture)|adversaires',
    'faute': r'fautif\w*|au galop|disqualifi\w+|risque de faute|sage',
    'confiance': r'confiant\w*|confiance',
    'reserves': r'besoin de courir|r[ée]serves?|point d.interrogation|confirmation attendue',
}
FERRURES_EXPLICITES = {
    'D4': r'(?:d[ée]ferr[ée]e? (?:des |de ses )?(?:4|quatre) (?:fers|pieds)|pieds nus)',
    'P4': r'plaqu[ée]e? (?:des |de ses )?(?:4|quatre)(?: (?:fers|pieds))?',
}
GENERIC = re.compile(r'^(?:tous les|plusieurs|peu de|aucun) param[èe]tres? .{0,80}(?:victoire|gagner)[.!]?$', re.I)


def now():
    return datetime.now(timezone.utc)


def signature(text):
    return hashlib.sha256(' '.join(text.casefold().split()).encode()).hexdigest() if text else None


def signaux(text):
    return sorted(key for key, pattern in SIGNALS.items() if re.search(r'\b(?:'+pattern+r')\b', text, re.I))


def divergence_ferrure(text, pmu):
    # Seules les configurations explicites et hors négation simple sont comparées.
    if not pmu or re.search(r"\b(?:pas|sans|jamais|auparavant|pourrait)\b", text, re.I):
        return None
    codes = {code for code, pattern in FERRURES_EXPLICITES.items() if re.search(pattern, text, re.I)}
    return {'champ': 'ferrure', 'source': next(iter(codes)), 'pmu': pmu} if len(codes) == 1 and pmu not in codes else None


def robots_allows(text, path):
    groups = []
    agents, rules = [], []
    for line in text.splitlines():
        key, _, value = line.split('#', 1)[0].partition(':')
        key, value = key.strip().lower(), value.strip()
        if key == 'user-agent':
            if rules:
                groups.append((agents, rules))
                agents, rules = [], []
            agents.append(value.lower())
        elif agents and key in ('allow', 'disallow', 'crawl-delay'):
            rules.append((key, value))
    groups.append((agents, rules))
    specific = [(len(a), r) for names, r in groups for a in names
                if a != '*' and a and a in AGENT.lower()]
    longest = max((n for n, _ in specific), default=0)
    applicable = [r for n, r in specific if n == longest] if specific else [
        r for names, r in groups if '*' in names]
    matches = []
    for rules in applicable:
        for key, value in rules:
            if key == 'crawl-delay' and value:
                # Aucune cadence implicite en présence d'une consigne supplémentaire.
                return False
            if not value:
                continue
            prefix = value.removesuffix('$')
            pattern = re.escape(prefix).replace(r'\*', '.*')
            if re.match(pattern + ('$' if value.endswith('$') else ''), path):
                matches.append((len(prefix.replace('*', '')), key == 'allow'))
    return max(matches, default=(0, True))[1]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Public:
    def __init__(self, guard, incidents):
        self.guard = guard
        self.incidents = incidents
        self.opener = build_opener(NoRedirect())
        self.robots = {}
        self.stopped = {}
        self.events = []
        self.end = time.monotonic() + 390
        self.cadence_path = incidents.with_name('geny-cadence.json')
        prior = instant(load(self.cadence_path, {}).get('prochain_acces_utc'))
        self.next_geny = time.monotonic() + max(0, (prior - now()).total_seconds()) if prior else 0

    def request(self, source, url, code):
        if source in self.stopped:
            raise ValueError(self.stopped[source])
        if len(self.events) >= 18 or time.monotonic() + 10 >= self.end:
            raise ValueError('BUDGET_EPUISE')
        if source == 'geny':
            if time.monotonic() < self.next_geny:
                raise ValueError('CADENCE_GENY')
            try:
                self.guard()
            except ValueError as exc:
                self.stopped[source] = str(exc)
                raise
            if time.monotonic() + 10 >= self.end:
                raise ValueError('BUDGET_EPUISE')
            self.next_geny = time.monotonic() + INTERVALLE_REPRISE
            save(self.cadence_path, {'prochain_acces_utc': (
                now() + timedelta(seconds=INTERVALLE_REPRISE)).isoformat()})
        started = time.monotonic()
        event = {'source': source, 'url': url, 'course': code, 'debut_utc': now().isoformat()}
        self.events.append(event)
        try:
            with self.opener.open(Request(url, headers={'User-Agent': AGENT}), timeout=8) as response:
                event['http'] = response.status
                body = response.read(2_500_001)
                if len(body) > 2_500_000:
                    raise ValueError('PAGE_TROP_VOLUMINEUSE')
                return body.decode('utf-8', 'replace')
        except HTTPError as exc:
            event['http'] = exc.code
            if exc.code in (403, 429):
                self.stopped[source] = f'SOURCE_ARRETEE_HTTP_{exc.code}'
                if source == 'geny':
                    stamp = now()
                    retry = reprise_serveur(exc.headers.get('Retry-After'), stamp)
                    until = max(stamp + timedelta(minutes=30), retry or stamp)
                    save(self.incidents, {'reprise_utc': until.isoformat(), 'http': exc.code})
            raise ValueError(f'HTTP_{exc.code}') from exc
        except (URLError, TimeoutError, OSError) as exc:
            event['erreur'] = type(exc).__name__
            raise ValueError('RESEAU_' + type(exc).__name__) from exc
        finally:
            event['duree_s'] = round(time.monotonic() - started, 3)

    def page(self, source, url, code):
        parsed = urlsplit(url)
        origin = 'https://' + HOSTS[source]
        if parsed.scheme != 'https' or parsed.netloc != HOSTS[source] or parsed.query or parsed.fragment:
            raise ValueError('URL_NON_AUTORISEE')
        if source not in self.robots:
            self.robots[source] = self.request(source, origin + '/robots.txt', None)
            if source == 'geny' and robots_allows(self.robots[source], parsed.path):
                time.sleep(max(0, self.next_geny - time.monotonic()))
        if not robots_allows(self.robots[source], parsed.path):
            raise ValueError('ROBOTS_INTERDIT_OU_CADENCE_SUPPLEMENTAIRE')
        return self.request(source, url, code), now()


def garde_geny(cache, incidents, autorise):
    if not autorise:
        raise ValueError('GENY_NON_AUTORISE_MANUELLEMENT')
    if not all((cache / p).is_file() for p in (
            'etat_persistant.json', 'collecte_incrementale/etat.json', 'rattrapage_historiques/etat.json')):
        raise ValueError('ETAT_PRODUCTION_MANQUANT')
    stamp = now()
    pause = instant(load(incidents, {}).get('reprise_utc'))
    if (pause and stamp < pause) or pause_geny_active(cache, stamp) or CadenceGeny(cache).delai(stamp):
        raise ValueError('PAUSE_GENY_ACTIVE')
    # Un lancement distant peut encore intervenir entre contrôle et requête.
    # L'opérateur confirme aussi l'exclusivité des déclenchements externes.
    try:
        # Vérifier la révision du cache sans réimporter la branche.
        revision = (cache / 'revision.txt').read_text().strip()
        head = subprocess.check_output(
            ['gh', 'api', f'repos/{REPO}/git/ref/heads/pmu-data', '--jq', '.object.sha'],
            timeout=8, text=True).strip()
        for status in ('in_progress', 'queued', 'waiting', 'requested', 'pending'):
            paths = subprocess.check_output(
                ['gh', 'api', '--paginate', f'repos/{REPO}/actions/runs?status={status}&per_page=100',
                 '--jq', '.workflow_runs[].path'], timeout=8, text=True)
            if re.search(r'/(historiques-incrementaux|rattrapage-historiques)\.yml(?:\s|@|$)', paths):
                raise ValueError('W02_W03_ACTIF')
        if revision != head:
            raise ValueError('ETAT_PRODUCTION_PERIME')
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError('EXCLUSIVITE_GENY_NON_VERIFIEE') from exc


def accents(text):
    return ''.join(c for c in unicodedata.normalize('NFD', text) if not unicodedata.combining(c)).casefold().replace('’', "'")


def editorial(text, names):
    # Restreindre l'attribution au fragment suivant une mention nominative.
    # La ponctuation ferme la portée, même si le pronom suivant paraît clair.
    patterns = sorted((re.escape(accents(name)) for name in names), key=len, reverse=True)
    if not patterns:
        return {}
    expr = re.compile(r'(?<!\w)(?:' + '|'.join(patterns) + r')(?!\w)', re.I)
    text = accents(text)
    mentions = list(expr.finditer(text))
    results = defaultdict(list)
    for i, hit in enumerate(mentions):
        end = mentions[i + 1].start() if i + 1 < len(mentions) else len(text)
        fragment = re.split(r'[.!?;]|\b(?:face au|mais aussi|ainsi que|devant)\b',
                            text[hit.end():end], 1, flags=re.I)[0].strip(' ,:')
        if len(fragment.split()) >= 5 and not re.match(r'^(?:et|ou|avec|derrière|devant)\b', fragment, re.I):
            results[hit.group().casefold()].append(fragment)
    return {key: ' '.join(texts) for key, texts in results.items()}


def parser_zeturf(html, url, course, horses):
    soup = BeautifulSoup(html, 'html.parser')
    header = soup.select_one('.sticky-header__title')
    date = datetime.fromisoformat(course['date']).strftime('%d/%m/%Y')
    r, c = course['code'].split('C')
    expected = f'{r} VINCENNES - C{c} {course["nom"]} - {date}'
    if not header or not norm(header.get_text(' ', strip=True)).startswith(norm(expected) + ' '):
        raise ValueError('COURSE_ZETURF_NON_CORRESPONDANTE')
    tables = soup.select('table[aria-label="Partants"]')
    if len(tables) != 1:
        raise ValueError('TABLE_PARTANTS_NON_VERIFIEE')
    block = soup.select_one('#analyse-zeturf .pronostic')
    if block:
        # Le titre peut citer plusieurs chevaux sans les commenter.
        heading = block.find('strong', recursive=False)
        if heading and heading.find('br'):
            heading.decompose()
    rows = tables[0].select('tr[data-runner][data-partant]')
    names = {p['nom'] for p in horses.values()}
    texts = editorial(block.get_text(' ', strip=True), names) if block else {}
    output, errors = defaultdict(list), Counter()
    seen = Counter(row['data-runner'] for row in rows)
    for row in rows:
        number = row['data-runner']
        a = row.select_one('td.cheval a.horse-name[data-popup-name]')
        name = a['data-popup-name'].removeprefix('Fiche Partant : ') if a else ''
        expected_path = urlsplit(url).path + '/' + number + '/infos'
        if (seen[number] != 1 or not a or a.get('href') != expected_path
                or not matched(horses, int(number) if number.isdecimal() else None, name)):
            errors[number] += 1
            continue
        pmu_np = horses[number].get('statut_np')
        source_np = row['data-partant'] == 'false'
        if row['data-partant'] not in ('true', 'false') or (
                pmu_np in ('PARTANT', 'NON_PARTANT') and source_np != (pmu_np == 'NON_PARTANT')):
            errors[number] += 1
            continue
        if source_np:
            continue
        for badge in row.select('[id^="avis-entraineur-"][role="tooltip"]'):
            output[number].append(('libelle_standard_ou_entourage_non_atteste', badge.get_text(' ', strip=True)))
        if accents(name) in texts:
            output[number].append(('journaliste', texts[accents(name)]))
    return dict(output), errors


def mappings(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from mappings(child)
    elif isinstance(value, list):
        for child in value:
            yield from mappings(child)


def parser_geny(html, course, horses, course_id, proof):
    output, errors = {}, Counter()
    found = False
    for doc in documents(html):
        for query in mappings(doc):
            key = query.get('queryKey')
            if not isinstance(key, list) or key[:1] != ['course'] or len(key) < 3 or str(key[1]) != course_id or 'withPartants' not in key:
                continue
            state = query.get('state') or {}
            meeting = state.get('data') or {}
            race = meeting.get('course') or {}
            if state.get('status') != 'success' or meeting.get('dateReunion') != course['date'] or str(race.get('id')) != course_id:
                continue
            found = True
            records = race.get('participants') or []
            if not isinstance(records, list) or not all(isinstance(p, dict) for p in records):
                raise ValueError('SCHEMA_PARTANTS_GENY_INVALIDE')
            counts = Counter(str(p.get('numero')) for p in records)
            for record in records:
                number = str(record.get('numero'))
                horse = record.get('cheval') or {}
                known = proof.get(number)
                if (counts[number] != 1 or not nom_geny_concordant(horses.get(number, {}).get('nom'),
                                                    {'nom': horse.get('nom'), 'nationalite_geny': horse.get('nationaliteIso')})
                        or (known and str(known['id']) != str(horse.get('id')))):
                    errors[number] += 1
                    continue
                values = [(kind, record[k].strip()) for k, kind in (
                    ('commentaire', 'auteur_non_atteste'), ('avisEntraineur', 'entourage'),
                    ('commentairePronostic', 'journaliste'))
                    if isinstance(record.get(k), str) and record[k].strip()]
                if number in output and output[number] != values:
                    errors[number] += 1
                output[number] = values
    if not found:
        raise ValueError('SCHEMA_PARTANTS_GENY_NON_VERIFIE')
    return {n: v for n, v in output.items() if n not in errors}, errors


def cache_pmu(cache, course, stamp):
    key = course['date'] + '_' + course['code']
    start = instant(course['depart'])
    roster = load(cache / 'partants_actuels' / (key + '.json'), {})
    captured = instant(roster.get('capture_utc'))
    if (roster.get('date') != course['date'] or roster.get('course') != course['code']
            or roster.get('source') != 'PMU_API_PARTICIPANTS' or not captured
            or not captured <= stamp < start):
        raise ValueError('PARTANTS_PMU_NON_VERIFIES_AVANT_DEPART')
    horses = roster.get('chevaux') or {}
    if (len(horses) != course['nombre_declares']
            or any(not re.fullmatch(r'[1-9]\d?', n) or not item.get('nom') for n, item in horses.items())):
        raise ValueError('EFFECTIF_PMU_INCOHERENT')
    expected = {n: item for n, item in horses.items() if item.get('statut_np') != 'NON_PARTANT'}
    baseline = load(cache / 'avis_experts' / (key + '.json'), {})
    pmu = baseline.get('sources', {}).get('pmu', {})
    observed = instant(pmu.get('capture_utc'))
    if (baseline.get('date') != course['date'] or baseline.get('course') != course['code']
            or not observed or not observed <= stamp < start or pmu.get('statut') != 'RECUPERE'
            or 'erreur_pronostic' in pmu):
        pmu = {}
    return horses, expected, pmu


def evaluer(source, course, expected, baseline, comments, errors, stamp, url, status):
    pmu_text = {}
    for number, item in baseline.get('chevaux', {}).items():
        if number in expected and matched(expected, int(number), item.get('nom')) and item.get('commentaire'):
            pmu_text[number] = item['commentaire']
    counts = Counter(signature(text) for n, entries in comments.items() if n in expected
                     for _, text in entries if text)
    pmu_hashes = {signature(text) for text in pmu_text.values()}
    rows = []
    for number, horse in expected.items():
        entries = comments.get(number, [])
        row = dict(course=course['code'], source=source, numero=int(number), nom=horse['nom'],
                   id_pmu=horse.get('id_pmu'), statut_pmu=horse.get('statut_np'), depart=course['depart'],
                   lecture_utc=stamp.isoformat() if stamp else None, publication_utc=None, url=url,
                   statut=status, avis_pmu=number in pmu_text if baseline else None, commentaires=[])
        if status == 'PAGE_LUE':
            row['statut'] = 'IDENTITE_OU_STATUT_EN_CONFLIT' if number in errors else 'ABSENT'
        for kind, text in entries:
            digest = signature(text)
            valid = bool(status == 'PAGE_LUE' and number not in errors and digest
                         and len(text.split()) >= 5 and not GENERIC.fullmatch(text)
                         and counts[digest] == 1)
            signals = signaux(text) if valid else []
            pmu_signals = set(signaux(pmu_text.get(number, '')))
            if horse.get('ferrure'):
                pmu_signals.add('ferrure')
            proposed = set(signals) - pmu_signals if baseline and digest not in pmu_hashes else None
            row['commentaires'].append({
                'nature': kind, 'valide': valid, 'empreinte': digest,
                'doublon_source': bool(digest and counts[digest] > 1),
                'doublon_pmu': bool(digest and digest in pmu_hashes), 'signaux': signals,
                'signaux_candidats_nouveaux': sorted(proposed) if proposed is not None else None,
                'divergence_ferrure': divergence_ferrure(text, horse.get('ferrure')) if valid else None,
            })
        if entries and number not in errors:
            row['statut'] = 'VALIDE' if any(c['valide'] for c in row['commentaires']) else 'INVALIDE'
        rows.append(row)
    return rows, errors, len(pmu_text) if baseline else None


def bilan(source, code, rows, errors, pmu_n, events, status, elapsed):
    comments = [c for row in rows for c in row['commentaires']]
    valid = sum(row['statut'] == 'VALIDE' for row in rows)
    received = sum(bool(row['commentaires']) for row in rows)
    return {
        'course': code, 'source': source, 'statut': status, 'attendus': len(rows) or None,
        'partants_avec_commentaires': received, 'commentaires_recuperes': len(comments),
        'commentaires_valides': sum(c['valide'] for c in comments), 'partants_valides': valid,
        'couverture': round(valid / len(rows), 4) if rows and status == 'PAGE_LUE' else None,
        'partants_commentes_pmu': pmu_n,
        'partants_additionnels_vs_pmu': sum(r['statut'] == 'VALIDE' and r['avis_pmu'] is False
                                            for r in rows) if pmu_n is not None and status == 'PAGE_LUE' else None,
        'signaux_candidats_nouveaux': sum(len(c['signaux_candidats_nouveaux'] or []) for c in comments),
        'divergences_ferrure': sum(bool(c['divergence_ferrure']) for c in comments),
        'doublons_source': sum(c['doublon_source'] for c in comments),
        'doublons_pmu': sum(c['doublon_pmu'] for c in comments),
        'doublons_autre_source': sum(c.get('doublon_autre_source', False) for c in comments),
        'erreurs_identite_ou_statut': sum(errors.values()),
        'details_statuts': dict(Counter(r['statut'] for r in rows)),
        'requetes': len(events), 'duree_s': round(elapsed, 3),
        'duree_http_s': round(sum(e['duree_s'] for e in events), 3),
    }


def collecter(cache, output, date, reunion, courses, geny):
    stamp = now()
    started = time.monotonic()
    program = load(cache / 'sources_pmu' / f'programme_{date}.json', {})
    program_stamp = instant(program.get('date_controle_utc'))
    if not program_stamp or program_stamp > stamp:
        raise ValueError('PROGRAMME_PMU_NON_VERIFIE')
    by_code = {c['code']: c for c in program.get('inventaire_reunions', []) if c.get('date') == date
               and 'VINCENNES' in c.get('hippodrome', '').upper()}
    index = load(cache / 'sources_geny' / f'index_{date}.json', {})
    index_stamp = instant(index.get('consultation_utc'))
    if index.get('statut') != 'OK' or not index_stamp or index_stamp > stamp:
        index = {}
    incident = output.parent / 'geny-pause.json'
    client = Public(lambda: garde_geny(cache, incident, geny), incident)
    rows, summary = [], []
    for n in courses:
        code = f'R{reunion}C{n}'
        course = by_code.get(code)
        if not course or not instant(course.get('depart')) or course_annulee(course):
            raise ValueError(f'COURSE_PMU_NON_VERIFIEE {code}')
        horses, expected, pmu = cache_pmu(cache, course, now())
        round_results = {}
        for source in ('zeturf', 'geny'):
            t0 = time.monotonic()
            url, read = None, None
            status, records, errors = 'PAGE_LUE', {}, {}
            try:
                if now() >= instant(course['depart']):
                    raise ValueError('COLLECTE_APRES_DEPART')
                if source == 'zeturf':
                    slug = normalize(course['nom'])
                    url = f'https://www.zeturf.fr/fr/course-du-jour/{date}/{code}-vincennes-{slug}'
                    page, read = client.page(source, url, code)
                    records, errors = parser_zeturf(page, url, course, horses)
                else:
                    link = rapprocher(course, index.get('courses', []))
                    if link.get('statut') != 'CORRESPONDANCE_CONFIRMEE':
                        raise ValueError(link['statut'])
                    course_id = str(link['geny_id'])
                    url = f'https://www.geny.com/course/{course_id}/partants-pronostics'
                    proof = load(cache / 'sources_geny' / 'liens' / f'{date}_{code}.json', {})
                    captured = instant(proof.get('capture_utc'))
                    identities = (proof.get('chevaux', {}) if proof.get('source_url') == url
                                  and proof.get('engagement') == f'{date}_{code}'
                                  and proof.get('http') == 200 and captured and captured <= now()
                                  and captured < instant(course['depart']) else {})
                    if geny and 'geny' not in client.stopped:
                        gap = max(0, client.next_geny - time.monotonic())
                        if gap and time.monotonic() + gap + 10 < client.end:
                            time.sleep(gap)
                    page, read = client.page(source, url, code)
                    soup = BeautifulSoup(page, 'html.parser')
                    from pmu_geny.collecte_geny_v4 import diagnostic_acces
                    verdict = diagnostic_acces(200, soup.title.get_text() if soup.title else '',
                                               soup.get_text(' ', strip=True), page)
                    if verdict in ('ACCES_LIMITE_429', 'ACCES_REFUSE_403'):
                        client.stopped[source] = verdict
                        save(incident, {'reprise_utc': (now() + timedelta(minutes=30)).isoformat()})
                        raise ValueError(verdict)
                    records, errors = parser_geny(page, course, horses, course_id, identities)
                if read >= instant(course['depart']):
                    raise ValueError('LECTURE_APRES_DEPART')
            except ValueError as exc:
                status, records = str(exc), {}
            result, errors, pmu_n = evaluer(source, course, expected, pmu, records, errors, read, url, status)
            elapsed = time.monotonic() - t0
            round_results[source] = (result, errors, pmu_n, status, elapsed)
        hashes = {s: {c['empreinte'] for r in res[0] for c in r['commentaires'] if c['valide']}
                  for s, res in round_results.items()}
        for source, (result, errors, pmu_n, status, elapsed) in round_results.items():
            other = 'geny' if source == 'zeturf' else 'zeturf'
            for row in result:
                for comment in row['commentaires']:
                    comment['doublon_autre_source'] = comment['empreinte'] in hashes[other]
            rows.extend(result)
            events = [e for e in client.events if e['source'] == source and e['course'] == code]
            summary.append(bilan(source, code, result, errors, pmu_n, events, status, elapsed))
        doc = {'date': date, 'debut_utc': stamp.isoformat(), 'revision_pmu': (
            (cache / 'revision.txt').read_text().strip() if (cache / 'revision.txt').is_file() else None),
            'duree_s': round(time.monotonic() - started, 3), 'requetes': client.events, 'bilan': summary, 'partants': rows}
        save(output, doc)
        with output.with_suffix('.csv').open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=summary[0].keys())
            writer.writeheader()
            writer.writerows(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', required=True, type=Path)
    parser.add_argument('--sortie', required=True, type=Path)
    parser.add_argument('--date', required=True, type=lambda s: datetime.strptime(s, '%Y-%m-%d').date().isoformat())
    parser.add_argument('--reunion', type=int, default=1)
    parser.add_argument('--courses', required=True, nargs='+', type=int, choices=range(1, 21))
    parser.add_argument('--geny-creneau-exclusif', action='store_true',
                        help='Confirmer un créneau réservé sans W02/W03 ni minuteur externe')
    args = parser.parse_args()
    cache, output = args.cache.resolve(), args.sortie.resolve()
    if (output.suffix != '.json' or output.is_relative_to(cache) or
            output.is_relative_to(Path(__file__).resolve().parents[2])):
        parser.error('Prévoir un fichier .json privé hors cache et hors dépôt')
    # Empêcher deux exécutions locales dans le même répertoire privé.
    import fcntl
    output.parent.mkdir(parents=True, exist_ok=True)
    with (output.parent / 'collecte.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error('Collecte déjà active dans ce répertoire')
        collecter(cache, output, args.date, args.reunion, list(dict.fromkeys(args.courses)), args.geny_creneau_exclusif)


if __name__ == '__main__':
    main()
