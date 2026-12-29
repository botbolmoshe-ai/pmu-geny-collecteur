"""Contrat commun de restitution de la simulation (aucun pari réel)."""
LABELS = {
    'sim_numero': 'Simulation · N°',
    'sim_cheval': 'Simulation · Cheval',
    'sim_type': 'Simulation · Type',
    'sim_fige': 'Simulation · Choix figé ISO',
    'sim_cote': 'Simulation · Cote gagnant PMU',
    'sim_cote_heure': 'Simulation · Cote relevée ISO',
    'sim_mise': 'Simulation · Mise (€)',
    'sim_rapport': 'Simulation · Rapport e-PMU / 1 €',
    'sim_retour': 'Simulation · Retour (€)',
    'sim_net': 'Simulation · Net (€)',
    'sim_cumule': 'Simulation · Net cumulé (€)',
    'sim_roi': 'Simulation · ROI cumulé (%)',
    'sim_reussite': 'Simulation · Réussite cumulée (%)',
    'sim_statut': 'Simulation · État',
    'sim_source': 'Simulation · Source rapport',
}
NUMERIC = frozenset(('sim_numero','sim_cote','sim_mise','sim_rapport','sim_retour','sim_net','sim_cumule','sim_roi','sim_reussite'))
FIELDS = list(LABELS.values())
SETTLED = ('GAGNE', 'PERDU', 'REMBOURSE')

def number(value):
    try:
        from math import isfinite
        v = float(str(value).replace(',', '.'))
        return v if isfinite(v) else None
    except (ValueError, TypeError):
        return None

def bet_rows(rows):
    # One row per race; ambiguous duplicates excluded, not counted twice.
    counts = {}
    for row in rows:
        key = row.get('Clé course (technique)')
        if key:
            counts.setdefault(key, []).append(row)
    return [group[0] for group in counts.values() if len(group) == 1
            and number(group[0].get(LABELS['sim_mise'])) == 5]

def summary(rows):
    bets = bet_rows(rows)
    settled = [r for r in bets if r.get(LABELS['sim_statut']) in SETTLED
               and number(r.get(LABELS['sim_net'])) is not None]
    decided = [r for r in settled if r[LABELS['sim_statut']] != 'REMBOURSE']
    net = round(sum(number(r[LABELS['sim_net']]) for r in settled), 2)
    return dict(n=len(bets), pending=len(bets)-len(settled), stake=5*len(settled), net=net,
                roi=100*net/(5*len(settled)) if settled else None,
                success=100*sum(r[LABELS['sim_statut']]=='GAGNE' for r in decided)/len(decided) if decided else None)

# Projection commune, sans modification des choix ni des rapports publiés.
CAMPAIGN_FIELDS = [
    'Date', 'Course', 'Hippodrome', 'Cheval', 'Pari', 'Critère (Top 3 enregistrés)',
    'Cote PMU gagnant', 'Mise (€)', 'État', 'Rapport / 1 €', 'Retour (€)',
    'Net (€)', 'Net cumulé (€)', 'ROI cumulé (%)', 'Réussite cumulée (%)',
    'Direct', 'ML', 'Podium officiel', 'Choix figé ISO', 'Cote relevée ISO', 'Source rapport',
]

def _top3(value):
    import re
    parts = re.split(r'\s*[,–-]\s*', str(value or '').strip())
    if len(parts) != 3 or not all(p.isdigit() and int(p) > 0 for p in parts):
        return []
    nums = [int(p) for p in parts]
    return nums if len(set(nums)) == 3 else []

def selection_reason(row):
    """Explique un choix déjà figé, seulement si les Top 3 enregistrés le corroborent."""
    direct = _top3(row.get('TOP3 direct · Chevaux'))
    ml = _top3(row.get('TOP3 ML · Chevaux'))
    n = number(row.get(LABELS['sim_numero']))
    kind = row.get(LABELS['sim_type'])
    if direct and ml and n:
        common = set(direct) & set(ml)
        if kind == 'GAGNANT' and direct[0] == ml[0] == n:
            return 'Premier des deux modèles'
        if kind == 'PLACE' and not common and ml[0] == n:
            return 'Aucun commun · premier ML'
        if kind == 'PLACE' and common and n == min(common, key=lambda x: (direct.index(x)+ml.index(x), ml.index(x), x)) and not direct[0] == ml[0] == n:
            return f'Commun · Direct {direct.index(n)+1} / ML {ml.index(n)+1}'
    return 'Critère non corroboré'

def campaign_rows(rows):
    result = []
    for row in sorted(bet_rows(rows), key=lambda r: (str(r.get('Départ (Paris)') or ''),
                                                    str(r['Clé course (technique)']))):
        val = lambda name: row.get(LABELS[name])
        n = number(val('sim_numero'))
        horse = str(val('sim_cheval') or '')
        result.append(dict(zip(CAMPAIGN_FIELDS, [
            str(row['Clé course (technique)']).split('|')[0],
            row.get('Course R/C'), row.get('Hippodrome'),
            f'{int(n)} · {horse}' if n and n.is_integer() else horse,
            {'PLACE': 'Placé', 'GAGNANT': 'Gagnant'}.get(val('sim_type'), val('sim_type')),
            selection_reason(row), number(val('sim_cote')), number(val('sim_mise')),
            val('sim_statut'), number(val('sim_rapport')), number(val('sim_retour')),
            number(val('sim_net')), number(val('sim_cumule')), number(val('sim_roi')),
            number(val('sim_reussite')), row.get('TOP3 direct · Chevaux'),
            row.get('TOP3 ML · Chevaux'), row.get('Arrivée · N° officiels'),
            val('sim_fige'), val('sim_cote_heure'), val('sim_source'),
        ])))
    return result
