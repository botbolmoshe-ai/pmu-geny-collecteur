"""Profiler les ferrures historiques manquantes sur une copie de pmu-data."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from pmu_geny import ferrures_geny as ferrures
from pmu_geny import historiques_incrementaux as inc
from pmu_geny import rattrapage_historiques as w03
from pmu_geny.identites_chevaux import source_identifiant


def index_archive(path, ident):
    html = path.read_text(encoding='utf-8')
    capture = inc.lire(path.with_name('historique_geny.json'))
    preuves = ferrures.observations(html, ident)
    performances = {ferrures.cle_performance(row) for row in capture.get('performances', [])}
    brutes = defaultdict(list)
    for item in ferrures.participations(html, ident):
        if not (item.get('rang') or item.get('incident')):
            continue
        course = item['course']
        lieu = item.get('hippodrome') or (item.get('reunion') or {}).get('hippodrome') or {}
        distance, recul = course.get('distance'), item.get('recul') or 0
        if not isinstance(distance, int) or not isinstance(recul, int):
            continue
        row = {'date': str(course.get('dateHeureCourse', ''))[:10],
               'hippodrome': lieu.get('nom', ''), 'distance_m': distance + recul,
               'discipline': {'ATTELE': 'Attelé', 'MONTE': 'Monté'}.get(course.get('specialite'), '')}
        cle = ferrures.cle_performance(row)
        if all(cle):
            brutes[cle].append((item.get('deferre'), lieu.get('nationaliteIso')))
    tronquee = (isinstance(capture.get('nombre_annonce_geny'), int)
                and isinstance(capture.get('nombre_extrait'), int)
                and capture['nombre_extrait'] < capture['nombre_annonce_geny'])
    return preuves, performances, brutes, tronquee


def rang_chrono(row):
    return tuple(ferrures.normaliser(row.get(key)) for key in ('classement', 'chrono'))


def qualifier(row, archives, repetitions):
    if not archives:
        return 'ARCHIVE_ABSENTE_DU_CORPUS', [], []
    cle = ferrures.cle_performance(row)
    codes, pays, sources = set(), set(), set()
    ambigue = code_inconnu = ligne_vue = tronquee = False
    for preuves, performances, brutes, capture_tronquee in archives:
        valeurs = brutes.get(cle, [])
        pays.update(pays_iso for _, pays_iso in valeurs if pays_iso)
        code_inconnu |= any(raw and raw not in ferrures.CODES for raw, _ in valeurs)
        ligne_vue |= cle in performances or bool(valeurs)
        tronquee |= capture_tronquee and cle not in performances and not valeurs
        candidats = preuves.get(cle, [])
        exacts = [x for x in candidats if rang_chrono(x) == rang_chrono(row)]
        if candidats and not exacts and repetitions > 1:
            ambigue = True
            continue
        for candidat in exacts or candidats:
            if candidat.get('ferrure'):
                codes.add(candidat['ferrure'])
                sources.add(candidat['source'])
    if len(codes) > 1 or row.get('ferrure_qualification') == 'CONFLIT':
        cause = 'CONFLIT'
    elif ambigue:
        cause = 'JOINTURE_AMBIGUE'
    elif codes and not row.get('ferrure'):
        cause = 'PREUVE_LOCALE_A_CONTROLER'
    elif code_inconnu or row.get('ferrure'):
        cause = 'CODE_NON_RECONNU'
    elif ligne_vue:
        cause = 'FERRURE_NON_OBSERVEE_DANS_ARCHIVE'
    elif tronquee:
        cause = 'LIGNE_ABSENTE_CAPTURE_TRONQUEE'
    else:
        cause = 'LIGNE_NON_RAPPROCHEE_DANS_ARCHIVE'
    return cause, sorted(sources), sorted(pays)


def auditer(cache):
    state = inc.lire(cache / w03.QUEUE)
    cibles = [h for h in state['chevaux'].values()
              if h.get('ferrures_manquantes') and not h.get('cible_equivalente_a')]
    identifiants = {str(h['id']) for h in cibles if h.get('id')}
    archives = defaultdict(list)
    for path in sorted((cache / 'diagnostics').rglob('diagnostic_geny.html')):
        if path.parent.name in identifiants:
            archives[path.parent.name].append(path)
    lignes = []
    ventilations = {key: Counter() for key in ('cause', 'date', 'pays', 'discipline', 'source_carriere')}
    historiques_lus = 0
    for ident in sorted(identifiants):
        capture = inc.lire(cache / 'historiques' / ident / 'historique_geny.json')
        if not capture:
            continue
        historiques_lus += 1
        preuves = [index_archive(path, ident) for path in archives[ident]]
        frequences = Counter(ferrures.cle_performance(row) for row in capture['performances'])
        for row in capture['performances']:
            if row.get('ferrure') in ferrures.FERRURES and row.get('ferrure_qualification') != 'CONFLIT':
                continue
            cle = ferrures.cle_performance(row)
            cause, sources, pays = qualifier(row, preuves, frequences[cle])
            ligne = {'id': ident, 'cle_profil': cle, 'classement': row.get('classement'),
                     'chrono': row.get('chrono'), 'cause': cause, 'date': row.get('date'),
                     'pays': pays[0] if len(pays) == 1 else 'INDETERMINE', 'discipline': row.get('discipline'),
                     'source_carriere': source_identifiant(ident, capture.get('source_url')),
                     'sources_preuve': sources}
            for key, counts in ventilations.items():
                counts[ligne[key] or 'INDETERMINE'] += 1
            lignes.append(ligne)
    return {'instantane_w03': state.get('maj_utc'), 'cibles_w03': len(cibles),
            'identifiants_distincts': len(identifiants), 'historiques_lus': historiques_lus,
            'historiques_avec_archive': sum(map(bool, archives.values())),
            'archives_des_cibles': sum(map(len, archives.values())),
            'historiques_avec_ligne_manquante': len({row['id'] for row in lignes}),
            'lignes_manquantes': len(lignes), 'ventilations': ventilations, 'lignes': lignes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', required=True, type=Path)
    parser.add_argument('--sortie', required=True, type=Path)
    args = parser.parse_args()
    profil = auditer(args.cache)
    args.sortie.parent.mkdir(parents=True, exist_ok=True)
    args.sortie.write_text(json.dumps(profil, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
