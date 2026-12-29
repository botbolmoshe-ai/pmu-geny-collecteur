"""Read-only views of already published Sheets data (no model or source calls).

Kept identical to dashboard_nicegui/registry_views.py for standalone deployments.
"""
from datetime import datetime

PROFILES = ('Grand Champion', 'Crack confirmé', 'Candidat Crack', 'Performeur Régulier', 'Haut potentiel')
COMMENTS = {
    'PMU': 'Avis expert PMU',
    'Geny': 'Avis synthétisé',
    'ZEturf': 'ZEturf · Commentaire avant course',
}
DETAIL = ('Statut Geny', *COMMENTS.values(), 'ZEturf · Bruit d’écurie',
          'ZEturf · Source et capture UTC', 'Source PMU · URL et collecte UTC',
          'Driver / Jockey', 'Cheval–driver · Courses attestées (365 j)',
          'Cheval–driver · Podiums (%, 365 j)', 'Cheval–driver · Source ou état',
          'Engagement ML · Marge au plafond de gains (€)')
REF = 'Référentiel chevaux'
TANDEM = 'Tandem cheval–driver'
COMPARE = 'Comparatif ML – Top 3'
VIEWS = {
    REF: ('AB', ('ID Geny', 'Cheval', 'Nature du cheval')),
    TANDEM: ('X', ('Cheval', 'ID historique', 'Discipline')),
    COMPARE: ('P', ('Date', 'Course', 'Prix', 'Départ (Paris)')),
}
REF_FIELDS = ('Cheval', 'ID Geny', 'Nature du cheval', 'Profil · Indices',
              'Carrière · Sorties documentées', 'Carrière · Résultats connus',
              'Carrière · Victoires', 'Carrière · Taux de victoires',
              'Carrière · Podiums', 'Carrière · Taux de podiums',
              'Carrière · Réserve palmarès', 'Gains carrière (€)', 'Âge au dernier relevé',
              'Dernier relevé PMU (Paris)', 'Profil · Relevé Paris', 'État historique')
TANDEM_FIELDS = ('Cheval', 'ID historique', 'Discipline', 'Sorties cheval',
                 'Sorties driver renseigné', 'Victoires cheval', 'Podiums cheval',
                 'Tandem qui ressort · Victoires', 'Tandem qui ressort · Podiums',
                 'Qualité', 'Driver · victoires', 'Victoires duo', 'Sorties duo (V)',
                 'Victoires / sorties du duo', 'Hippodrome · V', 'Distance · V (m)',
                 'Driver · podiums', 'Podiums duo', 'Sorties duo (P)',
                 'Podiums / sorties du duo', 'Hippodrome · P', 'Distance · P (m)')
COMPARE_FIELDS = ('Date', 'Course', 'Prix', 'Départ (Paris)', 'ML Gradient Boosting',
                  'ML LightGBM', 'Arrivée officielle', 'Podiums GB /3',
                  'Podiums LightGBM /3', 'Photo H−2', 'Calcul LightGBM (Paris)', 'Statut',
                  'ML Plackett-Luce', 'Podiums Plackett-Luce /3', 'Calcul Plackett-Luce (Paris)', 'Statut Plackett-Luce')
FIELDS = {REF: REF_FIELDS, TANDEM: TANDEM_FIELDS, COMPARE: COMPARE_FIELDS}


def parse_view(tab, values):
    """Locate header by exact keys, not preamble height; keep formatted values."""
    _, required = VIEWS[tab]
    if not values:
        return []
    for i, header in enumerate(values[:12]):
        if tuple(header[:len(required)]) == required:
            if len(set(header)) != len(header):
                raise ValueError(f'En-têtes ambigus : {tab}')
            return [dict(zip(header, row)) for row in values[i+1:]
                    if row and row[0] not in ('', None)]
    raise ValueError(f'En-têtes absents : {tab}')


def coverage_comments(rows):
    partants = [r for r in rows if r.get('Non-partant (NP)') == 'PARTANT']
    return {source: (sum(bool(str(r.get(field) or '').strip()) for r in partants), len(partants))
            for source, field in COMMENTS.items()}


def profiles_in(value):
    aliases = {p.casefold(): p for p in PROFILES}
    aliases['crack'] = 'Crack confirmé'
    return tuple(aliases.get(p.strip().casefold(), p.strip())
                 for p in str(value or '').split(' + ') if p.strip())


def date_iso(value):
    for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
        try:
            return datetime.strptime(str(value), fmt).date().isoformat()
        except ValueError:
            pass
    return ''


def filter_view(tab, rows, *, day='', horse='', profile='Tous'):
    query = horse.strip().casefold()
    if tab == COMPARE:
        return [r for r in rows if not day or date_iso(r.get('Date')) == day]
    return [r for r in rows if (not query or query in str(r.get('Cheval', '')).casefold()
                              or query == str(r.get('ID Geny') or r.get('ID historique') or ''))
            and (tab != REF or profile == 'Tous' or profile in profiles_in(r.get('Nature du cheval')))]
