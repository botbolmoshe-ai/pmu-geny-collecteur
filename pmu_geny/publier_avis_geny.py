"""Publier des avis Geny obtenus par un accès autorisé au registre PMU."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path

from .liaison_chevaux_v22 import nom_normalise
from .lectures_sheets import get_lecture
from .sync_google_sheets import colname

ONGLET = 'Courses & Prévisions'
CLE = 'Clé course (technique)'
NUMERO = 'N°'
CHEVAL = 'Cheval'
STATUT = 'Statut Geny'
AVIS = 'Avis synthétisé'
COLONNES = (CLE, NUMERO, CHEVAL, STATUT, AVIS)


def positions_colonnes(entetes):
    positions = {}
    for nom in COLONNES:
        if entetes.count(nom) != 1:
            raise ValueError(f'Colonne absente ou ambiguë dans {ONGLET} : {nom}')
        positions[nom] = colname(entetes.index(nom) + 1)
    return positions


def valide(colonne, valeur):
    from .avis_geny import STATUTS

    if colonne == STATUT:
        return isinstance(valeur, str) and valeur in STATUTS
    return isinstance(valeur, str) and valeur.strip().casefold() not in {
        '', '-', '—', 'n/a', 'null', 'non publié', 'indisponible', 'non disponible',
    }


def planifier(positions, cellules, avis_geny, *, complement=False):
    """Associer les lignes par clé de course, numéro et nom du cheval."""
    def lire(nom, index):
        colonne = cellules[nom]
        return colonne[index][0] if index < len(colonne) and colonne[index] else ''

    cles = [(str(lire(CLE, i)), str(lire(NUMERO, i))) for i in range(len(cellules[CLE]))]
    compte = Counter(cles)
    lignes = {cle: index for index, cle in enumerate(cles) if compte[cle] == 1}
    changements = []
    vus = set()
    for avis in avis_geny:
        cle = (str(avis['course_key']), str(avis['numero']))
        if cle in vus:
            raise ValueError(f'Avis Geny dupliqué : {cle}')
        vus.add(cle)
        index = lignes.get(cle)
        if index is None or not (
            (nom := nom_normalise(avis['cheval'])) and nom == nom_normalise(lire(CHEVAL, index))
        ):
            raise ValueError(f'Partant absent, dupliqué ou non concordant : {cle}')
        for nom_colonne, champ in ((STATUT, 'statut_geny'), (AVIS, 'avis_synthetise')):
            if complement:
                if champ not in avis or valide(nom_colonne, lire(nom_colonne, index)):
                    continue
            valeur = avis[champ]
            if not isinstance(valeur, str) or not valeur.strip():
                raise ValueError(f'{nom_colonne} vide ou invalide : {cle}')
            if valeur != lire(nom_colonne, index):
                changements.append({
                    'range': f"'{ONGLET}'!{positions[nom_colonne]}{index + 2}",
                    'values': [[valeur]],
                })
    return changements


def lire_plages(engine, plages):
    reponse = get_lecture(
        engine.session, engine.base + '/values:batchGet',
        params={'ranges': plages, 'majorDimension': 'ROWS', 'valueRenderOption': 'UNFORMATTED_VALUE'},
        timeout=30,
    )
    resultat = engine.check(reponse).get('valueRanges', [])
    if len(resultat) != len(plages):
        raise ValueError('Lecture Sheets incomplète')
    return [plage.get('values', []) for plage in resultat]


def lire_registre(engine):
    [header] = lire_plages(engine, [f"'{ONGLET}'!1:1"])
    positions = positions_colonnes(header[0] if header else [])
    plages = [f"'{ONGLET}'!{lettre}2:{lettre}" for lettre in positions.values()]
    colonnes = dict(zip(positions, lire_plages(engine, plages)))
    return positions, colonnes


def publier(engine, avis, *, complement=False):
    if not avis:
        return 0
    positions, colonnes = lire_registre(engine)
    changements = planifier(positions, colonnes, avis, complement=complement)
    if changements:
        [nouveau] = lire_plages(engine, [f"'{ONGLET}'!1:1"])
        if not nouveau or positions_colonnes(nouveau[0]) != positions:
            raise ValueError('Colonnes déplacées pendant la lecture. Reprendre la publication.')
        for index in range(0, len(changements), 50):
            lot = changements[index:index + 50]
            engine.check(engine.session.post(
                engine.base + '/values:batchUpdate',
                json={'valueInputOption': 'RAW', 'data': lot}, timeout=30,
            ))
            controle = lire_plages(engine, [item['range'] for item in lot])
            if controle != [item['values'] for item in lot]:
                raise RuntimeError('Publication des avis Geny non confirmée dans Sheets')
    return len(changements)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fichier', type=Path, help=(
        'Tableau JSON de lignes course_key, numero, cheval, statut_geny et avis_synthetise.'
    ))
    args = parser.parse_args()
    from .moteur_sheets import SynchroniseurSheets, verrou_local

    data = json.loads(args.fichier.read_text(encoding='utf-8'))
    if not isinstance(data, list):
        parser.error('Un tableau JSON est attendu')
    engine = SynchroniseurSheets(Path('cache_pmu'), os.environ['GOOGLE_SHEETS_ID'])
    try:
        with verrou_local(engine.spreadsheet):
            cellules = publier(engine, data)
    finally:
        engine.fermer()
    print(f'Avis Geny : {len(data)} partants vérifiés, {cellules} cellules actualisées.')


if __name__ == '__main__':
    main()
