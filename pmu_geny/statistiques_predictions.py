"""Scores de classement et bootstrap par course sans dépendances ML."""
from collections import Counter
from random import Random


def summary(hits):
    values = list(hits.values())
    return {'courses': len(values), 'chevaux_retrouves': sum(values),
            'moyenne': sum(values) / len(values) if values else None,
            'au_moins_2_sur_3': sum(v >= 2 for v in values),
            'exact_3_sur_3': values.count(3),
            'distribution': dict(sorted(Counter(values).items()))}


def paired_interval(left, right):
    common = sorted(left.keys() & right.keys())
    if not common:
        return None
    delta = [left[key] - right[key] for key in common]
    n = len(delta)
    population, weights = zip(*sorted(Counter(delta).items()))
    if len(population) == 1:
        bounds = [float(population[0])] * 2
    else:
        rng = Random(42)
        samples = sorted(sum(rng.choices(population, weights=weights, k=n)) / n for _ in range(10_000))
        bounds = []
        for q in (0.025, 0.975):
            x = q * (len(samples) - 1)
            lower = int(x)
            bounds.append(samples[lower] + (samples[lower + 1] - samples[lower]) * (x - lower))
    return {'courses': n, 'ecart_moyen': sum(delta) / n, 'ic95_bootstrap_par_course': bounds}


def top3_hybride(ordre_direct, ordre_ml):
    """Combiner les rangs à poids égaux et départager avec l'ordre Direct."""
    rang_ml = {n: i for i, n in enumerate(ordre_ml)}
    return [n for _, n in sorted(enumerate(ordre_direct),
                                  key=lambda item: item[0] + rang_ml[item[1]])[:3]]
