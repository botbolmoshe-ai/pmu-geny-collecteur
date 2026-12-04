"""Rejouer Vincennes R1 du 3 décembre 2026 dans une copie locale de pmu-data."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile
from unittest.mock import patch

from bs4 import BeautifulSoup

from dashboard.trot_analytics.dates import depuis_nombre
from pmu_geny import historiques_incrementaux as inc
from pmu_geny.auto_v18 import programme_diagnostic
from pmu_geny.controle_sync_sheets import verifier_avant, verifier_apres
from pmu_geny.resultats_v18 import enregistrer_resultats
from pmu_geny.sorties_pmu import ATTENTE, CONFIRME, charger, projeter
from pmu_geny.sync_google_sheets import SHEET_TABS, plan_sheet, reconcilier_cles_historiques, source_rows

JOUR = '2026-12-03'
GENY = {'id': '2676524', 'nom': 'Istoric Mauzun',
        'url_geny': 'https://www.geny.com/cheval/2676524-istoric-mauzun'}
HISTORIQUE = SHEET_TABS[1]
RANGS = [12, 7, 7, 6, 11, 12, 18, 10]
PARTANTS = [16, 10, 10, 12, 13, 16, 18, 11]


def empreintes(cache):
    return {path.relative_to(cache): sha256(path.read_bytes()).digest()
            for name in ('historiques', 'historiques_versions', 'pronostics', 'jalons', 'publications', 'arrivees')
            for path in (cache / name).rglob('*') if path.is_file()}


def publier(lignes, projection):
    normalisees = [{k: depuis_nombre(k, v) for k, v in row.items()} for row in lignes.values()]
    source = reconcilier_cles_historiques(normalisees, projection)
    headers = list(dict.fromkeys(k for row in source.values() for k in row))
    headers, updates, appends = plan_sheet(headers, normalisees, source, HISTORIQUE)
    controle = verifier_avant(headers, normalisees, source, appends,
                              observed_keys=Counter(lignes.keys()))
    keys = list(lignes)
    for position, col, value in updates:
        lignes[keys[position - 2]][headers[col - 1]] = value
    for values in appends:
        row = dict(zip(headers, values))
        lignes[row['cle_performance']] = row
    verifier_apres(controle, list(lignes.values()))
    return len(updates), len(appends)


def performance_geny(html):
    # La fiche publique répète le même résultat dans les cartes distance, parcours et discipline.
    page = BeautifulSoup(html.read_text(encoding='utf-8'), 'html.parser')
    assert GENY['nom'] in page.title.get_text()
    cartes = set()
    for date in page.find_all('span', string='03/12/2026'):
        carte = date.parent.parent.parent
        lieu, rang, distance, discipline, *_ = list(carte.stripped_strings)[1:]
        chrono = next(t for t in carte.parent.stripped_strings if re.fullmatch(r"\d'\d{2}\"\d", t))
        cartes.add((lieu, rang, distance, discipline, chrono))
    assert cartes == {('Vincennes', '1ᵉ', '2\xa0100m GP', 'Attelé', '1\'10"6')}, cartes
    lieu, rang, distance, discipline, chrono = cartes.pop()
    return {'date': JOUR, 'hippodrome': lieu, 'discipline': discipline,
            'distance_m': re.sub(r'\D', '', distance), 'classement': rang[0], 'chrono': chrono,
            'texte_source': ' | '.join(('03/12/2026', lieu, discipline, '2 100', 'GP', chrono, rang))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path)
    parser.add_argument('sources', type=Path)
    args = parser.parse_args()
    cache, sources = args.cache, args.sources
    assert not list(charger(cache)), 'Utiliser une copie neuve du checkpoint de recette'
    avant = empreintes(cache)
    _, programme = programme_diagnostic(inc.lire(sources / 'programme.json'), JOUR)
    courses = {c['code']: c for c in programme['inventaire_reunions'] if re.fullmatch('R1C[1-8]', c['code'])}
    assert len(courses) == 8
    registre = {}
    for passage in (1, 2):
        for code, course in sorted(courses.items()):
            fichier = sources / f'{code[2:]}.json'
            observe = datetime.fromtimestamp(fichier.stat().st_mtime, timezone.utc)
            assert enregistrer_resultats(cache, course, inc.lire(fichier), observe=observe) == 'ARRIVEE_DEJA_ENREGISTREE'
        sorties = list(charger(cache))
        classes = Counter(s['course'] for s in sorties if s['rang'] is not None)
        assert [classes[f'{JOUR}_{code}'] for code in sorted(courses)] == RANGS
        assert sum(classes.values()) == 83 and len({s['cle'] for s in sorties}) == len(sorties)
        assert len(sorties) == 104 and all(s['rang'] or s['statut'] == 'Dai' for s in sorties)
        effectifs = dict(zip((f'{JOUR}_{code}' for code in sorted(courses)), PARTANTS))
        assert all(s['nombre_partants_effectifs'] == effectifs[s['course']] for s in sorties)
        for code in sorted(courses):
            partants = inc.lire(sources / f'{code[2:]}.json')['participants']
            np = {p['idCheval'] for p in partants if p['statut'] == 'NON_PARTANT'}
            assert not ({s['id_pmu'] for s in sorties if s['course'] == f'{JOUR}_{code}'} & np)
        projection = projeter(cache, sorties)
        assert {row['statut_verification'] for row in projection.values()} == {ATTENTE}
        mises_a_jour, ajouts = publier(registre, projection)
        assert (mises_a_jour, ajouts) == (0, len(sorties) if passage == 1 else 0)
        assert empreintes(cache) == avant
        print(f'W01 passage {passage} : {len(classes)} courses, {sum(classes.values())} rangs, '
              f'{len(sorties) - sum(classes.values())} statuts sans rang, {ajouts} ajouts, '
              f'{mises_a_jour} mises à jour')

    sortie, = [s for s in sorties if s['id_geny'] == GENY['id']]
    html = sources / 'istoric.html'
    observe = datetime.fromtimestamp(html.stat().st_mtime, timezone.utc).isoformat()
    ligne = performance_geny(html)
    with tempfile.TemporaryDirectory() as dossier:
        # Rejouer la ligne publique attestée comme capture partielle, via le worker habituel.
        doc = {'identifiant_cheval': GENY['id'], 'nom': GENY['nom'], 'extrait_utc': observe,
               'source_url': GENY['url_geny'], 'performances': [ligne], 'nombre_extrait': 1}
        inc.ecrire(Path(dossier) / 'historique_geny.json', doc)
        report = {'dossier': dossier, 'geny': GENY, 'statut': 'PARTIEL_HISTORIQUE', 'identite_verifiee': True}
        with patch.object(inc, 'prochaine_tache',
                          side_effect=[(GENY['id'], 'COLLECTE'), (None, None)]):
            etat = inc.run(cache, collect=lambda horse, out: report, max_chevaux=1)
        assert etat['bilan']['captures_partielles'] == 1
    projection = {key: row for key, row in source_rows(cache)[HISTORIQUE].items()
                  if str(row['identifiant_cheval']) == GENY['id'] and row['date_course_historique'] == JOUR}
    assert list(projection) == [sortie['cle']] and projection[sortie['cle']]['statut_verification'] == CONFIRME
    update, ajout = publier(registre, projection)
    assert update > 0 and ajout == 0
    assert publier(registre, projection) == (0, 0)
    assert empreintes(cache) == avant
    print(f'W02 {GENY["nom"]} : {CONFIRME}, {update} cellules mises à jour, {ajout} ajout')
    print(f'{len(avant)} fichiers Geny, TOP3, publications, jalons et arrivées archivées identiques (SHA-256)')


if __name__ == '__main__':
    main()
