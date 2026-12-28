"""Expérience prospective du 28/12/2026 au 03/01/2027, sans transaction."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import os
import re
from dashboard_nicegui.simulation_view import LABELS, NUMERIC, SETTLED

START, END = '2026-12-28', '2027-01-03'
STAKE = 5
KEY = re.compile(r'(\d{4}-\d{2}-\d{2})_(R[1-9]\d*C[1-9]\d*)$')

def choose(direct, ml):
    common = set(direct) & set(ml)
    # Rank aggregation, not a calibrated probability. Winner only if both rank it first.
    if not common:
        return None
    n = min(common, key=lambda n: (direct.index(n)+ml.index(n), ml.index(n), n))
    return n, 'GAGNANT' if direct[0] == ml[0] == n else 'PLACE'

def payout_map(payload, kind):
    """Only exact online simple product. PMU dividend is in cents per euro."""
    if not isinstance(payload, list):
        return None
    target = 'E_SIMPLE_' + kind
    groups = [g for g in payload if isinstance(g, dict) and g.get('typePari') == target]
    if len(groups) != 1 or not isinstance(groups[0].get('rapports'), list):
        return None
    out = {}
    for row in groups[0]['rapports']:
        if not isinstance(row, dict):
            return None
        combo = row.get('combinaison')
        if isinstance(combo, list) and len(combo) == 1:
            combo = combo[0]
        if not str(combo).isdigit():
            return None
        n = int(combo)
        cents = row.get('dividendePourUnEuro')
        if n < 1 or n in out or type(cents) is not int or cents <= 0:
            return None
        out[n] = cents
    return out or None

def settle(bet, arrival, payload, cancelled=False):
    """No settlement from indicative odds; missing/ambiguous evidence stays pending."""
    if cancelled:
        return {'statut':'REMBOURSE','rapport':1,'retour':5,'net':0}
    from .resultats_v18 import classement_podium
    from .echeances_production import instant
    n = bet['numero']
    checked, depart = instant(arrival.get('verifie_utc')), instant(bet['depart'])
    ranks = arrival.get('arrivee', [])
    if (arrival.get('source') != 'PMU_API_PARTICIPANTS' or not checked or not depart
            or checked <= depart or not classement_podium(ranks)
            or classement_podium(ranks) != arrival.get('podium_definitif_pmu')):
        return {}
    statuses = arrival.get('statuts_participation', {})
    if statuses.get(str(n)) == 'NON_PARTANT':
        return {'statut':'REMBOURSE','rapport':1,'retour':5,'net':0}
    paid = payout_map(payload, bet['type'])
    if not paid or statuses.get(str(n)) != 'PARTANT':
        return {}
    starters = sum(s == 'PARTANT' for s in statuses.values())
    limit = 1 if bet['type']=='GAGNANT' else (3 if starters >= 8 else 2 if starters >= 4 else 0)
    if not limit:
        return {}
    expected = {int(r['numero']) for r in ranks if r['rang'] <= limit}
    if not expected or set(paid) != expected:
        return {}
    if n not in paid:
        return {'statut':'PERDU','retour':0,'net':-5}
    cents = paid[n]
    return {'statut':'GAGNE','rapport':cents/100,'retour':cents*STAKE/100,
            'net':(cents*STAKE-STAKE*100)/100}

def freeze(cache, key, course, now):
    from .echeances_production import lire, instant, STATUTS_PUBLIES, identite_course
    from .performance_prospective import prevision_publiee
    depart = instant(course.get('depart'))
    proof = lire(cache/'jalons'/f'{key}.json').get('H2', {})
    published = instant(proof.get('publication_utc'))
    if not depart or not published or not published <= now < depart or proof.get('statut') not in STATUTS_PUBLIES:
        return None
    docs = []
    hashes = []
    for mode in ('direct','ml'):
        v = proof.get('versions', {}).get(mode, {})
        if (instant(v.get('lecture_sheets_utc')) != published or instant(v.get('publication_utc')) != published
                or v.get('programme_pmu', {}).get('identite') != identite_course(course)):
            return None
        doc, _ = prevision_publiee(cache,key,mode,v,depart)
        docs.append(doc)
        hashes.append(v['sha256'])
    direct, ml = ([int(h['numero']) for h in doc['top3']] for doc in docs)
    choice = choose(direct, ml)
    if not choice:
        return {'statut':'ABSTENTION_SANS_COMMUN','depart':course['depart'],'fige':now.isoformat(),
                'hippodrome':course['hippodrome'],'preuves':hashes}
    n, kind = choice
    profile = lire(cache/'partants_actuels'/f'{key}.json')
    h = profile.get('chevaux', {}).get(str(n), {})
    stamp = instant(profile.get('capture_utc'))
    if not stamp or not published <= now or stamp > now or h.get('statut_np') != 'PARTANT' or not h.get('nom'):
        return None
    return {'numero':n,'cheval':h['nom'],'type':kind,'mise':STAKE,'depart':course['depart'],
            'hippodrome':course['hippodrome'],'fige':now.isoformat(),'preuves':hashes,
            'statut':'EN_ATTENTE_ARRIVEE'}

def latest_odds(cache, key, course, bet, now):
    from .cotes_v19 import dernier_releve, cote_valide, instant
    depart = instant(bet['depart'])
    for row in dernier_releve(cache, course).get('chevaux', []):
        if row.get('numero') != bet.get('numero'):
            continue
        stamp = instant(row.get('heure_utc'))
        previous = instant(bet.get('cote_heure'))
        cote = cote_valide(row.get('cote'))
        if cote and stamp and stamp < depart and stamp <= now and (not previous or stamp > previous):
            return {'cote':cote,'cote_heure':stamp.isoformat()}
    return {}

def prepare(cache, now, fetch=None, max_requests=8):
    from .echeances_production import lire, sauver, filtre_evaluation, instant, course_annulee
    from .sync_google_sheets import course_info
    admissible = filtre_evaluation(cache)
    folder = cache/'simulation_pmu'
    # Existing real-time experiment: import one frozen row, never fabricate past selections.
    seed = Path(__file__).with_name('simulation_pmu_seed.json')
    for key, bet in lire(seed).items():
        dest = folder/f'{key}.json'
        if not dest.exists():
            proof = lire(cache/'jalons'/f'{key}.json').get('H2', {})
            if [proof.get('versions', {}).get(m, {}).get('sha256') for m in ('direct','ml')] == bet['preuves']:
                sauver(dest, bet)
    keys = {p.stem for p in (cache/'jalons').glob('*.json')} | {p.stem for p in folder.glob('*.json')}
    for key in sorted(keys):
        match = KEY.fullmatch(key)
        if not match or not START <= match[1] <= END:
            continue
        date, code = match.groups()
        path = folder/f'{key}.json'
        try:
            course = course_info(cache, code, date)
            if not course:
                continue
            bet = lire(path)
            old = dict(bet)
            if not bet and admissible(key) and not course_annulee(course):
                bet = freeze(cache,key,course,now)
            if not bet:
                continue
            if 'numero' in bet:
                bet.update(latest_odds(cache,key,course,bet,now))
                if bet['statut'] not in SETTLED:
                    arrival = lire(cache/'arrivees'/f'{key}.json')
                    cancelled = course_annulee(course)
                    resolved = settle(bet,arrival,None,cancelled)
                    if resolved:
                        bet.update(resolved, source='PMU programme/participants officiels')
                    elif arrival and fetch and max_requests > 0:
                        url = ('https://online.turfinfo.api.pmu.fr/rest/client/1/programme/'
                               + datetime.fromisoformat(date).strftime('%d%m%Y') + '/'
                               + code.replace('C','/C',1) + '/rapports-definitifs?specialisation=INTERNET&combinaisonEnTableau=true')
                        max_requests -= 1
                        bet['statut'] = 'EN_ATTENTE_RAPPORT'
                        try:
                            result = settle(bet,arrival,fetch(url),cancelled)
                            if result:
                                bet.update(result,source=url)
                        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
                            print(f'SIMULATION_RAPPORT_REPRISE {key} {type(exc).__name__}',flush=True)
            if bet != old:
                sauver(path,bet)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            print(f'SIMULATION_COURSE_REPRISE {key} {type(exc).__name__}',flush=True)

def rows(cache):
    from .echeances_production import lire, instant
    from .sync_google_sheets import course_key
    items = [(p.stem,lire(p)) for p in (cache/'simulation_pmu').glob('*.json') if KEY.fullmatch(p.stem)]
    output, net, stake, wins, decided = {}, 0, 0, 0, 0
    for key, b in sorted(items,key=lambda item:(instant(item[1]['depart']),item[0])):
        date, code = KEY.fullmatch(key).groups()
        if not START <= date <= END:
            continue
        k = course_key(date,b['hippodrome'],code)
        r = {'course_key':k,'date_course':date,'rncn':code,'hippodrome':b['hippodrome'],
             'heure_depart_paris':b['depart']}
        for f in ('numero','cheval','type','fige','cote','cote_heure','mise','rapport','retour','net','statut','source'):
            if f in b:
                r['sim_'+f] = b[f]
        if b.get('statut') in SETTLED and 'net' in b:
            net = round(net+b['net'],2)
            stake += STAKE
            wins += b['statut'] == 'GAGNE'
            decided += b['statut'] != 'REMBOURSE'
            r.update(sim_cumule=net,sim_roi=round(100*net/stake,2))
            if decided:
                r['sim_reussite'] = round(100*wins/decided,2)
        output[k] = r
    return output

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache',default='cache_pmu')
    parser.add_argument('--publish',action='store_true')
    args=parser.parse_args()
    cache=Path(args.cache)
    if args.publish:
        from .moteur_sheets import SynchroniseurSheets
        e=SynchroniseurSheets(cache,os.environ['GOOGLE_SHEETS_ID'])
        try:
            print(e.synchroniser_tables({'Résultats & Analyse':rows(cache)},scope='SIMULATION_PMU',allow_structure=True))
        finally:
            e.fermer()
    else:
        from .auto_v18 import get_json
        prepare(cache,datetime.now(timezone.utc),fetch=lambda url:get_json(url,timeout=5))

if __name__ == '__main__':
    main()
