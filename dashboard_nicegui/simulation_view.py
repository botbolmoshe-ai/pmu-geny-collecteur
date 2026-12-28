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

def summary(rows):
    # One row per race; ambiguous duplicates excluded, not counted twice.
    counts = {}
    for row in rows:
        key = row.get('Clé course (technique)')
        if key:
            counts.setdefault(key, []).append(row)
    bets = [group[0] for group in counts.values() if len(group) == 1
            and number(group[0].get(LABELS['sim_mise'])) == 5]
    settled = [r for r in bets if r.get(LABELS['sim_statut']) in SETTLED
               and number(r.get(LABELS['sim_net'])) is not None]
    decided = [r for r in settled if r[LABELS['sim_statut']] != 'REMBOURSE']
    net = round(sum(number(r[LABELS['sim_net']]) for r in settled), 2)
    return dict(n=len(bets), pending=len(bets)-len(settled), stake=5*len(settled), net=net,
                roi=100*net/(5*len(settled)) if settled else None,
                success=100*sum(r[LABELS['sim_statut']]=='GAGNE' for r in decided)/len(decided) if decided else None)
