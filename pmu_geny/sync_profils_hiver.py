"""Actualisation des profils et compteurs des seuls partants après résultat officiel relu."""
from collections import Counter, defaultdict
from datetime import date
from urllib.parse import quote

from .liaison_chevaux_v22 import nom_normalise
from .profils_hiver import classer, preuves_pmu
from .referentiel_chevaux import ONGLET, ENTETES, date_paris, palmares_documente
from .echeances_production import PARIS, instant
from .selection_metier_v20_4 import normaliser_hippodrome, normaliser
from .sorties_pmu import STATUTS_PMU_CONFIRMES, CONFIRME
from .crack_series import charger, pour_cheval


def planifier(valeurs, preuves, historique, engagements, observation, *, classement_crack=None):
    """Calculer uniquement pour les identités dont la sortie PMU a été publiée."""
    if len(valeurs) < 7 or tuple(valeurs[6][:len(ENTETES)]) != ENTETES:
        return []
    cible = defaultdict(set)
    courses_identifiees = defaultdict(list)
    for row in historique:
        ident = str(row.get('identifiant_cheval') or '')
        if not ident.isdigit():
            continue
        courses_identifiees[ident].append(row)
        parts = str(row.get('cle_sortie_pmu') or '').split('|', 2)
        id_pmu = row.get('id_cheval_pmu')
        if len(parts) == 3 and parts[0] == 'PMU' and parts[1] in engagements and id_pmu and parts[2] == id_pmu:
            cible[ident].add((str(id_pmu), nom_normalise(row.get('cheval'))))
    uniques = Counter(str(r[0]) for r in valeurs[7:] if r and r[0])
    ids_pmu = Counter(str(r[5]) for r in valeurs[7:] if len(r) > 5 and r[5])
    changements = []
    for index, row in enumerate(valeurs[7:], start=8):
        if len(row) < 2:
            continue
        ident, nom = str(row[0]), nom_normalise(row[1])
        id_pmu = str(row[5]) if len(row) > 5 and row[5] else ''
        if ident not in cible or uniques[ident] != 1 or len(cible[ident]) != 1:
            continue
        source_pmu, source_nom = next(iter(cible[ident]))
        if not nom or nom != source_nom or id_pmu and (id_pmu != source_pmu or ids_pmu[id_pmu] != 1):
            continue
        preuve = list(preuves.get(('GENY', ident), ()))
        if id_pmu:
            preuve.extend(preuves.get(('PMU', id_pmu, nom), ()))
        nature, indices = classer(ident, courses_identifiees[ident], preuve, observation,
                                  crack_series=pour_cheval(classement_crack or {}, ident, nom))
        if row[2:4] != [nature, indices]:
            changements.append((index, 2, [nature, indices, date_paris(observation)]))
        donnees = compteurs(courses_identifiees[ident], observation, row)
        if donnees:
            derniers, palmares = donnees
            if row[17:19] != derniers:
                changements.append((index, 17, derniers))
            avant = (row[21:28] + [''] * 7)[:7]
            if avant != [v if v is not None else '' for v in palmares]:
                changements.append((index, 21, list(palmares)))
    return changements


def compteurs(historique, observation, row):
    """Réutiliser la projection de carrière ; ne compter que les sorties attestées.

    Conserver une carrière déjà plus complète si le lot projeté est incomplet.
    Les réserves de la carrière restent distinctes du nombre de résultats connus.
    """
    jour = observation.astimezone(PARIS).date()
    sorties = []
    for s in historique:
        try:
            d = date.fromisoformat(s.get('date_course_historique') or '')
        except ValueError:
            continue
        if d > jour or not normaliser_hippodrome(s.get('hippodrome')):
            continue
        if normaliser(s.get('classement')) in {'np', 'n p', 'non partant', 'non partante', 'forfait'}:
            continue
        if s.get('cle_sortie_pmu'):
            stamp = instant(s.get('sortie_pmu_verifiee_utc'))
            if (not stamp or stamp > observation or s.get('motif_verification_sortie')
                    or s.get('statut_verification') not in STATUTS_PMU_CONFIRMES | {CONFIRME}):
                continue
        elif d == jour:
            continue
        sorties.append({**s, 'date': d.isoformat()})
    niveau = {'Complet': 2, 'Complet avec réserve': 1, 'Partiel': 0}.get(row[16] if len(row) > 16 else '', 0)
    palmares = palmares_documente(sorties, jour, niveau)
    complement = [s for s in sorties if s.get('cle_sortie_pmu')
                  and s.get('statut_verification') in STATUTS_PMU_CONFIRMES]
    if complement:
        nb_pmu = palmares_documente(complement, jour, niveau)[0]
        note = f'{nb_pmu} sortie(s) officielle(s) PMU complémentaire(s)'
        palmares = (*palmares[:-1], ' · '.join(filter(None, (palmares[-1], note))))
    try:
        # L'ancienne base reste en place si la projection est moins complète.
        avant = max(int(row[17] or 0), int(row[21] or 0))
    except (ValueError, TypeError, IndexError):
        return None
    if not sorties or palmares[0] < avant:
        return None
    derniere = max(date.fromisoformat(s['date']) for s in sorties)
    return [palmares[0], derniere.strftime('%d/%m/%Y')], palmares


def actualiser(engine, historique, engagements, observation):
    """Aucune lecture de l'historique additionnelle ; l'appelant transmet sa projection."""
    if not engagements:
        return 0
    table = engine.metadata().get(ONGLET)
    if not table:
        return 0
    plage = quote(f"'{ONGLET}'!A:AB", safe='')
    r = engine.session.get(f'{engine.base}/values/{plage}', params={'valueRenderOption': 'UNFORMATTED_VALUE'}, timeout=25)
    engine.check(r)
    lignes = planifier(r.json().get('values', []), preuves_pmu(engine.cache, observation),
                       historique, engagements, observation, classement_crack=charger(engine.cache, observation))
    if not lignes:
        return 0
    def cellule(x):
        if x is None or x == '':
            return {}
        return {'userEnteredValue': {'numberValue' if type(x) in (int, float) else 'stringValue': x}}

    requetes = [
        {'updateCells': {
            'start': {'sheetId': table['sheetId'], 'rowIndex': i - 1, 'columnIndex': col},
            'rows': [{'values': [cellule(x) for x in valeurs]}],
            'fields': 'userEnteredValue',
        }}
        for i, col, valeurs in lignes
    ]
    engine.check(engine.session.post(engine.base + ':batchUpdate', json={'requests': requetes}, timeout=45))
    return len({i for i, _, _ in lignes})
