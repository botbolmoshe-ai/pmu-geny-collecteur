"""Publier une fiche par identité Geny avec historique documenté."""
import argparse
from collections import Counter
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path

from dashboard.trot_analytics.profils import CRACK_CONFIRME, HAUT_POTENTIEL

from .echeances_production import PARIS, instant
from .historiques_incrementaux import course_geny_connue, lire
from .identites_chevaux import IndexGeny, source_identifiant
from .liaison_chevaux_v22 import nom_normalise
from .profils_partants import (
    DISQUALIFICATIONS_MAX_CRACK_PCT, DISQUALIFICATIONS_MAX_POTENTIEL_PCT,
    ECART_MINIMUM_RENDEZ_VOUS_JOURS, GAINS_MINIMUM_CRACK_EUROS,
    SORTIES_MAXIMUM_FIABILITE, SORTIES_MINIMUM_FIABILITE, VERSION_PROFILS, afficher_profils,
    evaluer_carriere, FENETRE_CRACK_JOURS, FENETRE_POTENTIEL_JOURS, PROFIL_EVALUE_SANS_QUALIFICATION,
)

ONGLET = 'Référentiel chevaux'
SHEET_ID = 810023
ENTETES = (
    'ID Geny', 'Cheval', 'Nature du cheval', 'Profil · Indices', 'Profil · Relevé Paris',
    'ID PMU', 'Sexe', 'Année de naissance (déduite)', 'Âge au dernier relevé',
    'Gains carrière (€)', 'Dernier entraîneur observé', 'Dernier propriétaire observé',
    'Dernier driver observé', 'Dernière ferrure observée', 'Dernier relevé PMU (Paris)',
    'Course du relevé PMU', 'État historique', 'Performances datées', 'Dernière sortie historique',
    'Capture historique (Paris)', 'Fiche Geny',
)


CRITERES = (
    ('Nature du cheval', '', f'Critères de classement · {VERSION_PROFILS}-carriere'),
    (CRACK_CONFIRME, '', f'Gains carrière PMU strictement supérieurs à 1,5 M€, ou au moins {format(GAINS_MINIMUM_CRACK_EUROS, ',').replace(',', ' ')} € de gains carrière, deux podiums en Groupe I ou II '
     f'dont une victoire sur {FENETRE_CRACK_JOURS} jours et '
     f'au plus {DISQUALIFICATIONS_MAX_CRACK_PCT} % de disqualifications récentes.'),
    (HAUT_POTENTIEL, '', f'Âgé de 2 à 5 ans. Au moins deux sorties en Groupe I à III, espacées d’au moins '
     f'{ECART_MINIMUM_RENDEZ_VOUS_JOURS} jours sur {FENETRE_POTENTIEL_JOURS} jours. '
     'Sur les trois dernières sorties, au moins deux podiums dont une victoire. '
     'Sans condition de distance cible pour la carrière. Progression d’au moins 1 point sur 5 '
     f'face aux trois sorties précédentes et au plus {DISQUALIFICATIONS_MAX_POTENTIEL_PCT} % de disqualifications récentes.'),
    (PROFIL_EVALUE_SANS_QUALIFICATION, '', 'Les deux profils ont été évalués. Aucun ne remplit tous les critères.'),
    ('Motif de non-évaluation', '', 'Le statut précise si l’historique vérifié est indisponible, trop court '
     'ou hors périmètre, ou si un seul profil a pu être évalué. Voir « Profil · Indices » pour le détail.'),
    ('Périmètre', '', 'Trot attelé, historique vérifié à la date de qualification, hors engagement possible. '
     f'La fiabilité est évaluée sur {SORTIES_MINIMUM_FIABILITE} à {SORTIES_MAXIMUM_FIABILITE} sorties récentes. '
     'Un seul profil est affiché. Les autres critères remplis figurent dans les indices. La date de référence figure dans « Profil · Relevé Paris ».'),
)


def date_paris(stamp):
    return stamp.astimezone(PARIS).strftime('%d/%m/%Y %H:%M') if stamp else ''


def lignes(cache, now):
    index = IndexGeny(cache, observation=now)
    journal = lire(cache / 'etat_persistant.json').get('chevaux', {})
    fiches = {}
    for folder in ('historiques', 'historiques_partiels'):
        for path in (cache / folder).glob('*/historique_geny.json'):
            ident = path.parent.name
            doc = lire(path)
            stamp = instant(doc.get('extrait_utc'))
            url = doc.get('source_url')
            name = doc.get('nom') or journal.get(ident, {}).get('nom')
            if (not name or not stamp or stamp > now or not index.noms_par_id.get(ident)
                    or nom_normalise(name) not in index.noms_par_id[ident]
                    or str(doc.get('identifiant_cheval', ident)) != ident
                    or source_identifiant(ident, url) != 'geny'):
                continue
            if folder == 'historiques_partiels' and doc.get('identite_verifiee') is not True:
                continue
            sorties = set()
            for sortie in doc.get('performances', []):
                try:
                    jour = date.fromisoformat(sortie['date'])
                except (KeyError, TypeError, ValueError):
                    continue
                if jour <= stamp.astimezone(PARIS).date():
                    sorties.add((jour, sortie.get('hippodrome'), sortie.get('discipline'),
                                 sortie.get('distance_m')))
            if not sorties:
                continue
            complet = doc.get('statut') == 'COMPLET'
            reserve = complet and bool(doc.get('tolerance_ecart_unitaire'))
            priority = (2 if complet and not reserve else 1 if reserve else 0, stamp)
            if ident not in fiches or priority > fiches[ident][0]:
                fiches[ident] = (priority, name, len(sorties), max(s[0] for s in sorties), url, doc)

    observations = {}
    for path in sorted((cache / 'partants_actuels').glob('????-??-??_R*C*.json')):
        doc = lire(path)
        stamp = instant(doc.get('capture_utc'))
        if doc.get('source') != 'PMU_API_PARTICIPANTS' or not stamp or stamp > now:
            continue
        annee_course = int(path.name[:4])
        cid = course_geny_connue(cache, path.stem)
        chevaux = doc.get('chevaux', {})
        noms = Counter(nom_normalise(horse.get('nom')) for horse in chevaux.values())
        for numero, horse in chevaux.items():
            age = horse.get('age_ans')
            naissance = annee_course - age if type(age) is int and age > 0 else None
            nom = horse.get('nom')
            lien, _ = index.resoudre(nom, cid, numero, annee=naissance, id_pmu=horse.get('id_pmu'),
                                     nom_repris=noms[nom_normalise(nom)] > 1)
            ident = lien.get('id')
            if ident in fiches and (ident not in observations or stamp > observations[ident][0]):
                observations[ident] = (stamp, horse, naissance, path.stem)

    from .palmares_officiel import charger_palmares

    palmares = charger_palmares(cache, now)
    rows = [ENTETES]
    for ident, (priorite, nom, count, derniere_sortie, url, document) in sorted(
            fiches.items(), key=lambda item: (nom_normalise(item[1][1]), item[0])):
        niveau, capture = priorite
        stamp, horse, naissance, course = observations.get(ident, (None, {}, None, ''))
        # Qualification à la journée de Paris, stable entre passages identiques.
        # Les captures du jour restent utilisables via leur horodatage réel.
        preuves = palmares.get((ident, nom_normalise(nom)), ())
        profil_stamp = max(capture, stamp or capture,
                           now.astimezone(PARIS).replace(hour=0, minute=0, second=0, microsecond=0),
                           *(p[0] for p in preuves))
        age = now.astimezone(PARIS).year - naissance if naissance is not None else None
        signal = evaluer_carriere(ident, nom, document, horse.get('gains_euros'), age, profil_stamp)
        nature, indices = afficher_profils(signal, preuves)
        rows.append((
            ident, nom, nature, indices, date_paris(profil_stamp),
            horse.get('id_pmu'), horse.get('sexe'), naissance, horse.get('age_ans'),
            horse.get('gains_euros'), horse.get('entraineur'), horse.get('proprietaire'),
            horse.get('driver_jockey'), horse.get('ferrure'), date_paris(stamp), course,
            {2: 'Complet', 1: 'Complet avec réserve', 0: 'Partiel'}[niveau], count, derniere_sortie.strftime('%d/%m/%Y'),
            date_paris(capture), url,
        ))
    return rows


def valeurs(rows, sheet_id, taille, *, debut=0):
    def cellule(value):
        if value is None or value == '':
            return {}
        kind = 'numberValue' if type(value) in (int, float) else 'stringValue'
        return {'userEnteredValue': {kind: value}}

    return {'updateCells': {
        'range': {'sheetId': sheet_id, 'startRowIndex': debut, 'endRowIndex': taille,
                  'startColumnIndex': 0, 'endColumnIndex': len(ENTETES)},
        'rows': [{'values': [cellule(value) for value in row]} for row in rows],
        'fields': 'userEnteredValue',
    }}


def structure(info, taille):
    props = {'sheetId': info['sheetId'] if info else SHEET_ID,
             'gridProperties': {'rowCount': taille, 'columnCount': len(ENTETES),
                                'frozenRowCount': len(CRITERES) + 1, 'frozenColumnCount': 2}}
    if not info:
        return {'addSheet': {'properties': {**props, 'title': ONGLET}}}
    return {'updateSheetProperties': {'properties': props, 'fields': 'gridProperties'}}


def filtres(sheet_id, taille):
    return {'setBasicFilter': {'filter': {'range': {'sheetId': sheet_id, 'startRowIndex': len(CRITERES),
            'endRowIndex': taille, 'startColumnIndex': 0, 'endColumnIndex': len(ENTETES)}}}}


def publier(engine, rows):
    if len(rows) < 2:
        raise ValueError('Référentiel chevaux vide')
    info = engine.metadata().get(ONGLET)
    ident = info['sheetId'] if info else SHEET_ID
    grille = [*CRITERES, *rows]
    taille = max(len(grille), info['gridProperties']['rowCount'] if info else 2)
    requests = [structure(info, taille), valeurs(grille, ident, taille), filtres(ident, len(grille))]
    engine.check(engine.session.post(engine.base + ':batchUpdate', json={'requests': requests}, timeout=120))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--json', type=Path)
    args = parser.parse_args()
    rows = lignes(args.cache, datetime.now(timezone.utc))
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False))
    else:
        from .moteur_sheets import SynchroniseurSheets

        engine = SynchroniseurSheets(args.cache, os.environ['GOOGLE_SHEETS_ID'])
        try:
            publier(engine, rows)
        finally:
            engine.fermer()
    print(f'{len(rows) - 1} chevaux avec historique documenté')


if __name__ == '__main__':
    main()
