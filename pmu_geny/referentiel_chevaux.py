"""Publier une fiche par identité Geny avec historique documenté."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
import json
import os
import re
from pathlib import Path

from dashboard.trot_analytics.profils import CRACK_CONFIRME, HAUT_POTENTIEL

from .echeances_production import PARIS, instant
from .historiques_incrementaux import course_geny_connue, lire
from .identites_chevaux import IndexGeny, source_identifiant
from .liaison_chevaux_v22 import nom_normalise
from .formes_contextuelles_v32 import _classement, _discipline
from .selection_metier_v20_4 import normaliser, normaliser_hippodrome
from .profils_partants import (
    DISQUALIFICATIONS_MAX_CRACK_PCT, DISQUALIFICATIONS_MAX_POTENTIEL_PCT,
    ECART_MINIMUM_RENDEZ_VOUS_JOURS, GAINS_MINIMUM_CRACK_EUROS,
    SORTIES_MAXIMUM_FIABILITE, SORTIES_MINIMUM_FIABILITE, VERSION_PROFILS, afficher_profils,
    evaluer_carriere, FENETRE_CRACK_JOURS, FENETRE_POTENTIEL_JOURS, PROFIL_EVALUE_SANS_QUALIFICATION,
)

ONGLET = 'Référentiel chevaux'
SHEET_ID = 810023
COLONNES_PALMARES = (
    'Carrière · Sorties documentées', 'Carrière · Résultats connus', 'Carrière · Podiums',
    'Carrière · Taux de podiums', 'Carrière · Victoires', 'Carrière · Taux de victoires',
    'Carrière · Réserve palmarès',
)
ENTETES = (
    'ID Geny', 'Cheval', 'Nature du cheval', 'Profil · Indices', 'Profil · Relevé Paris',
    'ID PMU', 'Sexe', 'Année de naissance (déduite)', 'Âge au dernier relevé',
    'Gains carrière (€)', 'Dernier entraîneur observé', 'Dernier propriétaire observé',
    'Dernier driver observé', 'Dernière ferrure observée', 'Dernier relevé PMU (Paris)',
    'Course du relevé PMU', 'État historique', 'Performances datées', 'Dernière sortie historique',
    'Capture historique (Paris)', 'Fiche Geny', *COLONNES_PALMARES,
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


def palmares_documente(performances, limite, niveau):
    """Toutes disciplines : sorties documentées, succès et taux sur ces sorties."""
    preuves = defaultdict(set)
    for sortie in performances:
        try:
            jour = date.fromisoformat(sortie['date'])
        except (KeyError, TypeError, ValueError):
            continue
        if jour > limite:
            continue
        brut = str(sortie.get('classement', '')).strip().casefold()
        if brut and normaliser(brut) in {'np', 'n p', 'non partant', 'non partante', 'forfait'}:
            continue
        distance = re.sub(r'\s+', '', str(sortie.get('distance_m') or ''))
        groupe = (jour, normaliser_hippodrome(sortie.get('hippodrome')),
                  _discipline(sortie.get('discipline')) or normaliser(sortie.get('discipline')), distance)
        rang = re.fullmatch(r'(\d{1,2})(?:er|e|eme|ème)?', brut)
        # NC et les incidents classés comme une sortie sont des résultats connus sans podium.
        resultat = int(rang[1]) if rang else 0 if _classement(brut) is not None else None
        preuves[groupe]
        if resultat is not None:
            preuves[groupe].add(resultat)

    connus = [next(iter(rangs)) for rangs in preuves.values() if len(rangs) == 1]
    total, n = len(preuves), len(connus)
    reserves = []
    if niveau < 2:
        reserves.append('Historique avec réserve' if niveau == 1 else 'Historique partiel')
    if total > n:
        reserves.append(f'{total - n} résultat(s) inconnu(s) ou contradictoire(s) ; taux minimums')
    if not n:
        reserves.append('Aucun résultat connu')
        return total, 0, None, None, None, None, ' · '.join(reserves)
    podiums = sum(1 <= rang <= 3 for rang in connus)
    victoires = sum(rang == 1 for rang in connus)
    return total, n, podiums, podiums / total, victoires, victoires / total, ' · '.join(reserves)


def sorties_pmu_complementaires(lignes, nom, performances, now):
    """Sorties officielles absentes de la carrière, avant ou après sa capture Geny."""
    from .sorties_pmu import STATUTS_PMU_CONFIRMES, CONFIRME

    jour = now.astimezone(PARIS).date()
    lignes = list(lignes)
    deja = {str(s.get('date') or '') for s in performances}
    deja.update(str(s.get('date_course_historique') or '') for s in lignes if not s.get('cle_sortie_pmu'))
    resultats = []
    for ligne in lignes:
        stamp = instant(ligne.get('sortie_pmu_verifiee_utc'))
        try:
            date_sortie = date.fromisoformat(ligne['date_course_historique'])
        except (KeyError, TypeError, ValueError):
            continue
        if (date_sortie > jour or date_sortie.isoformat() in deja or not stamp or stamp > now
                or not ligne.get('cle_sortie_pmu')
                or ligne.get('statut_verification') not in (STATUTS_PMU_CONFIRMES | {CONFIRME})
                or ligne.get('motif_verification_sortie')
                or not str(ligne.get('source_sortie_pmu') or '').startswith('https://online.turfinfo.api.pmu.fr/')
                or nom_normalise(ligne.get('cheval')) != nom_normalise(nom)):
            continue
        resultats.append({**ligne, 'date': date_sortie.isoformat()})
    # Une date déjà documentée ou plusieurs sorties officielles le même jour ne sont pas ajoutées deux fois.
    multiplicites = Counter(s['date'] for s in resultats)
    return [s for s in resultats if multiplicites[s['date']] == 1]


def lignes(cache, now, *, profils_hiver=False):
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

    palmares = charger_palmares(cache, now) if not profils_hiver else {}
    if profils_hiver:
        from .profils_hiver import classer, preuves_pmu
        from .crack_series import charger, pour_cheval
        classement_crack = charger(cache, now)
        from .sync_google_sheets import source_historique
        preuves_hiver = preuves_pmu(cache, now, index=index)
        compte_ids_pmu = Counter(str(profil.get('id_pmu')) for _, profil, _, _ in observations.values()
                                 if profil.get('id_pmu'))
        sorties_classees = defaultdict(list)
        for ligne in source_historique(cache).values():
            ident = str(ligne.get('identifiant_cheval') or '')
            if ident in fiches:
                sorties_classees[ident].append(ligne)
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
        if profils_hiver:
            preuves_cheval = list(preuves_hiver.get(('GENY', ident), ()))
            if (id_pmu := str(horse.get('id_pmu') or '')) and compte_ids_pmu[id_pmu] == 1:
                preuves_cheval.extend(preuves_hiver.get(('PMU', id_pmu, nom_normalise(horse.get('nom'))), ()))
            nature, indices = classer(ident, sorties_classees[ident], preuves_cheval, now,
                                     crack_series=pour_cheval(classement_crack, ident, nom))
        else:
            nature, indices = afficher_profils(signal, preuves)
        performances = document.get('performances', [])
        limite = capture.astimezone(PARIS).date()
        complement = []
        if profils_hiver:
            complement = sorties_pmu_complementaires(sorties_classees[ident], nom, performances, now)
            if complement:
                limite = now.astimezone(PARIS).date()
                count += palmares_documente(complement, limite, niveau)[0]
                derniere_sortie = max(derniere_sortie, *(date.fromisoformat(s['date']) for s in complement))
                performances = [*performances, *complement]
        palmares_courant = palmares_documente(performances, limite, niveau)
        if complement:
            note = f'{palmares_documente(complement, limite, niveau)[0]} sortie(s) officielle(s) PMU complémentaire(s)'
            palmares_courant = (*palmares_courant[:-1], ' · '.join(filter(None, (palmares_courant[-1], note))))
        rows.append((
            ident, nom, nature, indices, date_paris(profil_stamp),
            horse.get('id_pmu'), horse.get('sexe'), naissance, horse.get('age_ans'),
            horse.get('gains_euros'), horse.get('entraineur'), horse.get('proprietaire'),
            horse.get('driver_jockey'), horse.get('ferrure'), date_paris(stamp), course,
            {2: 'Complet', 1: 'Complet avec réserve', 0: 'Partiel'}[niveau], count, derniere_sortie.strftime('%d/%m/%Y'),
            date_paris(capture), url,
            *palmares_courant,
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
             'gridProperties': {'rowCount': taille,
                                'columnCount': max(len(ENTETES), (info or {}).get('gridProperties', {}).get('columnCount', 0)),
                                'frozenRowCount': len(CRITERES) + 1, 'frozenColumnCount': 2}}
    if not info:
        return {'addSheet': {'properties': {**props, 'title': ONGLET}}}
    return {'updateSheetProperties': {'properties': props, 'fields': 'gridProperties'}}


def filtres(sheet_id, taille):
    return {'setBasicFilter': {'filter': {'range': {'sheetId': sheet_id, 'startRowIndex': len(CRITERES),
            'endRowIndex': taille, 'startColumnIndex': 0, 'endColumnIndex': len(ENTETES)}}}}


def pourcentages(sheet_id, taille):
    return [{'repeatCell': {
        'range': {'sheetId': sheet_id, 'startRowIndex': len(CRITERES) + 1,
                  'endRowIndex': taille, 'startColumnIndex': col, 'endColumnIndex': col + 1},
        'cell': {'userEnteredFormat': {'numberFormat': {'type': 'PERCENT', 'pattern': '0.0%'}}},
        'fields': 'userEnteredFormat.numberFormat',
    }} for col in (len(ENTETES) - 4, len(ENTETES) - 2)]


CRITERES_HIVER = (
    ('Nature du cheval', '', 'Profils descriptifs · palmarès de carrière et résultats documentés'),
    ('Grand Champion / Crack confirmé', '', 'Grand Champion : 2 grandes finales gagnées sur 2 saisons, ou 3 grandes finales, ou 3 Groupes I sur 2 saisons dont une grande finale, dans une même discipline. Crack confirmé : podium documenté dans un Groupe I ou grande finale de référence.'),
    ('Candidat Crack', '', 'Départ officiel en qualification Amérique Races ou Cornulier Races, ou engagement disputé en finale, sans podium qualifiant documenté ; ou Top 10 Crack Series annuel daté sans preuve de Groupe I. Le Top 100 corrobore le profil sans remplacer le palmarès.'),
    ('Performeur Régulier', '', '10 sorties au moins dans une même discipline (attelé ou monté) sur 365 jours, et 3 victoires ou au moins 50 % de podiums.'),
    ('Palmarès carrière', '', 'Le taux de podiums (victoires incluses) décrit la carrière. Il ne qualifie pas un gagnant : les chances dépendent de la course, de la forme et de l’opposition du jour.'),
    ('Périmètre', '', 'Carrière entière : Groupes I explicitement documentés ; qualifications d’hiver attestées. Forme actuelle distincte du palmarès. Résultats inconnus non comptés comme succès. Les profils ne changent pas les scores Direct/ML.'),
)


def publier(engine, rows, *, criteres=CRITERES):
    if len(rows) < 2:
        raise ValueError('Référentiel chevaux vide')
    info = engine.metadata().get(ONGLET)
    ident = info['sheetId'] if info else SHEET_ID
    grille = [*criteres, *rows]
    taille = max(len(grille), info['gridProperties']['rowCount'] if info else 2)
    requests = [structure(info, taille), valeurs(grille, ident, taille), filtres(ident, len(grille)),
                *pourcentages(ident, len(grille))]
    engine.check(engine.session.post(engine.base + ':batchUpdate', json={'requests': requests}, timeout=120))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--json', type=Path)
    parser.add_argument('--profils-hiver', action='store_true')
    args = parser.parse_args()
    rows = lignes(args.cache, datetime.now(timezone.utc), profils_hiver=args.profils_hiver)
    if args.json:
        args.json.write_text(json.dumps(rows, ensure_ascii=False))
    else:
        from .moteur_sheets import SynchroniseurSheets

        engine = SynchroniseurSheets(args.cache, os.environ['GOOGLE_SHEETS_ID'])
        try:
            publier(engine, rows, criteres=CRITERES_HIVER if args.profils_hiver else CRITERES)
        finally:
            engine.fermer()
    print(f'{len(rows) - 1} chevaux avec historique documenté')


if __name__ == '__main__':
    main()
