"""Actualisation du profil des seuls partants après résultat officiel relu."""
from collections import Counter, defaultdict
from urllib.parse import quote

from .liaison_chevaux_v22 import nom_normalise
from .profils_hiver import classer, preuves_pmu
from .referentiel_chevaux import ONGLET, date_paris


def planifier(valeurs, preuves, historique, engagements, observation):
    """Calculer uniquement pour les identités dont la sortie PMU a été publiée."""
    if len(valeurs) < 7 or valeurs[6][:6] != [
            'ID Geny', 'Cheval', 'Nature du cheval', 'Profil · Indices', 'Profil · Relevé Paris', 'ID PMU']:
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
        nature, indices = classer(ident, courses_identifiees[ident], preuve, observation)
        if row[2:4] != [nature, indices]:
            changements.append((index, [nature, indices, date_paris(observation)]))
    return changements


def actualiser(engine, historique, engagements, observation):
    """Aucune lecture de l'historique additionnelle ; l'appelant transmet sa projection."""
    if not engagements:
        return 0
    table = engine.metadata().get(ONGLET)
    if not table:
        return 0
    plage = quote(f"'{ONGLET}'!A:F", safe='')
    r = engine.session.get(f'{engine.base}/values/{plage}', timeout=25)
    engine.check(r)
    lignes = planifier(r.json().get('values', []), preuves_pmu(engine.cache, observation),
                       historique, engagements, observation)
    if not lignes:
        return 0
    requetes = [
        {'updateCells': {
            'start': {'sheetId': table['sheetId'], 'rowIndex': i - 1, 'columnIndex': 2},
            'rows': [{'values': [{'userEnteredValue': {'stringValue': x}} for x in valeurs]}],
            'fields': 'userEnteredValue',
        }}
        for i, valeurs in lignes
    ]
    engine.check(engine.session.post(engine.base + ':batchUpdate', json={'requests': requetes}, timeout=45))
    return len(lignes)
