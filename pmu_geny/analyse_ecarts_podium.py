"""Diagnostic post-course produit uniquement à partir de la version attestée."""
from .echeances_production import lire
from .ml_v19 import numeric
from .performance_prospective import selection_candidate_depart
from .sorties_pmu import INCIDENTS

CRITERES_DIRECT = {
    'source_forme': 'source de forme',
    'forme_pmu_direct': 'score de forme PMU',
    'forme_geny_direct': 'score de forme Geny',
    'poids_geny_direct': 'poids Geny dans le Direct',
    'historique_exploitable': 'sorties Geny exploitables',
    'distance_proche': 'sorties à distance proche',
    'ferrures_historiques_comparees': 'ferrures comparées',
    'forme_geny_meme_depart': 'forme même départ',
}
CRITERES_ML = {
    'forme_geny_comparable': 'forme Geny comparable',
    'forme_pmu_discipline': 'forme PMU',
    'disqualifications_120j': 'disqualifications sur 120 j',
    'tandem_podium_lisse': 'taux podium tandem lissé',
    'forme_ferrure_actuelle': 'forme avec cette ferrure',
    'position_autostart_absolue': 'position autostart',
    'taux_podium_distance': 'taux podium à la distance',
    'forme_geny_meme_depart': 'forme même départ',
}


def arrivee_documentee(cache, key):
    arrivee = lire(cache / 'arrivees' / f'{key}.json')
    if 'incidents_pmu' in arrivee:
        return arrivee
    # Anciennes archives : seules les sorties du même relevé PMU font foi.
    sorties = lire(cache / 'sorties_pmu' / f'{key}.json')
    if (sorties.get('course') == key and arrivee.get('verifie_utc')
            and sorties.get('verifie_utc') == arrivee['verifie_utc']):
        arrivee['incidents_pmu'] = {str(n): row['incident_pmu']
                                  for n, row in _index(sorties.get('sorties', [])).items()
                                  if isinstance(row.get('incident_pmu'), str) and row['incident_pmu'] in INCIDENTS}
        arrivee['noms_pmu'] = {str(n): row.get('nom', '')
                              for n, row in _index(sorties.get('sorties', [])).items()}
    return arrivee


def _index(rows):
    return {int(row['numero']): row for row in rows
            if isinstance(row, dict) and str(row.get('numero', '')).isdecimal()}


def _candidat_distance(ranking):
    if len(ranking) < 4:
        return []
    numero1, numero2, n3, n4 = list(ranking)[:4]
    troisieme, quatrieme = ranking[n3], ranking[n4]
    scores = [numeric(h.get('score_direct')) for h in (troisieme, quatrieme)]
    historiques = [numeric(h.get('historique_exploitable')) for h in (troisieme, quatrieme)]
    proches = [numeric(h.get('distance_proche')) for h in (troisieme, quatrieme)]
    if (None in scores + historiques + proches or min(historiques) < 3
            or any(not 0 <= p <= h for p, h in zip(proches, historiques))):
        return []
    if (0 <= round(scores[0] - scores[1], 4) <= 0.15 and proches[1] >= 3
            and proches[1] / historiques[1] >= proches[0] / historiques[0] + 0.15):
        return [numero1, numero2, n4]
    return [numero1, numero2, n3]


def analyser(method, doc, podium, arrivee):
    """Comparer chaque erreur au dernier sélectionné dans le classement publié."""
    top = _index(doc['top3'])
    ranking = _index(doc.get('classement_complet') or [])
    if list(ranking)[:3] != list(top):
        ranking = top
    rangs = {n: i for i, n in enumerate(ranking, 1)}
    finish = _index(arrivee.get('arrivee', []))
    participants = arrivee.get('statuts_participation', {})
    incidents = arrivee.get('incidents_pmu', {})
    variables = set(doc.get('variables_modele') or [])
    inputs = _index(doc.get('entrees_modele') or [])
    if not top:
        return {'troisieme': None, 'ecarts': []}
    cutoff = next(reversed(top))
    field = 'score_direct' if method == 'direct' else 'score_non_calibre'
    seuil = numeric(top[cutoff].get(field))
    if seuil is None and method == 'ml':
        seuil = numeric(top[cutoff].get('proba_podium_estimee'))
    ecarts = []
    for n in [*(n for n in top if n not in podium), *(n for n in podium if n not in top)]:
        row = ranking.get(n, {})
        score = numeric(row.get(field))
        if score is None and method == 'ml':
            score = numeric(row.get('proba_podium_estimee'))
        if method == 'direct':
            values, reference = row, top[cutoff]
            labels = CRITERES_DIRECT
        else:
            values = inputs.get(n, {}).get('features', {})
            reference = inputs.get(cutoff, {}).get('features', {})
            labels = {key: label for key, label in CRITERES_ML.items() if key in variables}
        context = {label: [values.get(key), reference.get(key)] for key, label in labels.items()
                   if n != cutoff and (values.get(key) is not None or reference.get(key) is not None)
                   and values.get(key) != reference.get(key)}
        ecarts.append({
            'numero': n, 'nom': row.get('nom') or arrivee.get('noms_pmu', {}).get(str(n), ''),
            'type': 'PODIUM_MANQUE' if n in podium else 'SELECTION_HORS_PODIUM',
            'rang_modele': rangs.get(n), 'rang_pmu': finish.get(n, {}).get('rang'),
            'ecart_score_au_3e': round(score - seuil, 5) if score is not None and seuil is not None else None,
            'incident_pmu': incidents.get(str(n)), 'participation_pmu': participants.get(str(n)),
            'source_forme': row.get('source_forme') if method == 'direct' else None,
            'indices_vs_troisieme': context,
        })
    diagnostic = {'troisieme': cutoff, 'ecarts': ecarts}
    if method == 'direct':
        baseline_hits = len(top.keys() & set(podium))
        for nom, candidate in (
            ('rejeu_forme_meme_depart', selection_candidate_depart(doc)),
            ('rejeu_distance_v1', _candidat_distance(ranking)),
        ):
            if candidate:
                hits = len(set(candidate).intersection(podium))
                diagnostic[nom] = {'top3': candidate, 'hits': hits, 'delta': hits - baseline_hits}
    return diagnostic


def _rang(n):
    return '1er' if n == 1 else f'{n}e'


def _indice(value):
    if value is None:
        return 'N/D'
    return f'{value:.4g}' if type(value) is float else str(value)


def resume(method, diagnostic):
    titre = 'Direct' if method == 'direct' else 'ML'
    if diagnostic['troisieme'] is None:
        return f'{titre} · classement indisponible'
    lines = ([f'{titre} · référence n°{diagnostic["troisieme"]} (3e du modèle)']
             if diagnostic['ecarts'] else [f'{titre} · 3/3'])
    for row in diagnostic['ecarts']:
        numero = row['numero']
        n = f'n°{numero}' + (f' {row["nom"]}' if row['nom'] else '')
        antecedent = (f'{_rang(row["rang_modele"])} du modèle' if row['rang_modele'] is not None
                      else 'hors classement archivé')
        if row['participation_pmu'] == 'NON_PARTANT':
            observed = 'non-partant PMU'
        elif row['incident_pmu'] in INCIDENTS:
            observed = f'incident PMU : {row["incident_pmu"]}'
        elif row['rang_pmu'] is not None:
            observed = f'{_rang(row["rang_pmu"])} PMU'
        else:
            observed = 'rang et incident non documentés'
        delta = row['ecart_score_au_3e']
        indices = ' · '.join(f'{key} {_indice(a)} / {_indice(b)}'
                             for key, (a, b) in row['indices_vs_troisieme'].items())
        ecart = 'podium manqué' if row['type'] == 'PODIUM_MANQUE' else 'sélection hors podium'
        infos = [ecart, antecedent, observed]
        if delta is not None:
            infos.append(f'écart de score {delta:+.5g}')
        if row['source_forme']:
            infos.append(row['source_forme'])
        if indices:
            infos.append(indices)
        lines.append(f'{n} — ' + ', '.join(infos))
    if method == 'ml' and any(row['indices_vs_troisieme'] for row in diagnostic['ecarts']):
        lines.append('Variables archivées comparées au 3e. Contributions au score indisponibles.')
    for key, label in (('rejeu_forme_meme_depart', 'forme au même départ'),
                       ('rejeu_distance_v1', 'départage à distance comparable')):
        if replay := diagnostic.get(key):
            lines.append(f'Essai {label} : {replay["hits"]}/3 ({replay["delta"]:+d})')
    return '\n'.join(lines)
