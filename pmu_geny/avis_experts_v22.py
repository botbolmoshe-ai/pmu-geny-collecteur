"""Vocabulaire des avis experts (positif / neutre / négatif).

Les anciens parseurs Zone-Turf de ce module ont été retirés : la collecte
d'avis est désormais PMU seul (voir `sources_experts_v23`). Seule la table de
correspondance utilisée par `ml_v19` est conservée.
"""

POSITIVE = {'positif': 'POSITIF', 'positive': 'POSITIF', 'neutre': 'NEUTRE',
            'negatif': 'NEGATIF', 'négatif': 'NEGATIF'}
