"""Synthèse heuristique des avis pré-départ pour le classement Direct."""

import re
from pathlib import Path

from . import avis_geny, avis_zeturf
from .echeances_production import instant
from .liaison_chevaux_v22 import nom_normalise
from .ml_v19 import load
from .rapprochement_v20_6 import norm

# Un thème répété ne rapporte qu'une fois. L'ensemble pèse au plus 0,25 sur 5.
THEMES = {
    'parcours': (0.10, r'(?:son parcours favori|a deja (?:gagne|brille) sur ce (?:parcours|trace))',
                 r'(?:parcours peu adapte|distance trop (?:longue|courte))'),
    'engagement': (0.10, r'(?:idealement engagee?|engagement (?:ideal|favorable|interessant)|au plafond des gains)',
                    r'(?:engagement (?:defavorable|delicat)|mal engagee?)'),
    'faute': (0.12, None,
              r'(?:question de sagesse|s il reste sage|doit rester sage|risque de faute)'),
    'preparation': (0.15, None,
                    r'(?:course de preparation|prepare (?:un|son) objectif|va effectuer sa rentree|besoin de courir)'),
}
NEGATION = re.compile(r'\b(?:pas|sans|aucun|aucune|ni|jamais|plus)\s+(?:\w+\s+){0,3}$')


def _mention(motif, texte):
    return bool(motif and any(
        not NEGATION.search(texte[:match.start()])
        for match in re.finditer(r'\b' + motif + r'\b', texte)
    ))


def observations_pmu(cache, course, depart, observation):
    """Réutiliser les avis PMU déjà lus, sans requête ni fiche brute."""
    engagement = f"{course['date']}_{course['code']}"
    experts = load(Path(cache) / 'avis_experts' / f'{engagement}.json', {}) or {}
    pmu = experts.get('sources', {}).get('pmu', {})
    capture = instant(pmu.get('capture_utc'))
    return pmu if (
        experts.get('version') == 23 and experts.get('date') == course['date']
        and experts.get('course') == course['code'] and capture
        and capture < depart and capture <= observation
    ) else {}


def avis_partant_pmu(avis, numero, nom):
    pmu = avis.get('chevaux', {}).get(str(numero), {})
    identite = nom_normalise(nom)
    return pmu if identite and identite == nom_normalise(pmu.get('nom')) else {}


def variables_pmu(avis, numero, nom):
    pmu = avis_partant_pmu(avis, numero, nom)
    if not pmu:
        return {}
    result = {}
    if pronostic := avis.get('pronostic'):
        result['avis_pmu_editorial_top3'] = int(numero in pronostic[:3])
    texte = ' '.join(norm(pmu.get(champ)) for champ in ('commentaire', 'avis_entraineur')
                     if isinstance(pmu.get(champ), str)).strip()
    if texte:
        fragments = re.split(r'[.!?;,:]', ' '.join(
            pmu[champ] for champ in ('commentaire', 'avis_entraineur') if isinstance(pmu.get(champ), str)))
        result['avis_pmu_score_texte'] = round(sum(
            poids * (any(_mention(pour, norm(f)) for f in fragments)
                     - any(_mention(contre, norm(f)) for f in fragments))
            for poids, pour, contre in THEMES.values()), 4)
    return result


class AvisDirect:
    def __init__(self, cache, course, depart, observation):
        self.cache = Path(cache)
        self.engagement = f"{course['date']}_{course['code']}"
        self.depart = depart
        self.observation = observation
        self.pmu = observations_pmu(self.cache, course, depart, observation)
        self.zeturf = avis_zeturf.observations(self.cache, self.engagement, depart, observation)

    def synthese(self, numero, profil):
        pmu = avis_partant_pmu(self.pmu, numero, profil.get('nom'))
        geny = avis_geny.champs_sheet(
            self.cache, self.engagement, numero, profil, self.depart, self.observation,
        )
        zet = avis_zeturf.champs_partant(self.zeturf, numero, profil.get('nom'))
        textes = {
            'PMU': (pmu.get('commentaire'), pmu.get('avis_entraineur')),
            'Geny': (geny.get('avis_geny_synthetise'),),
            'ZEturf': (zet.get(avis_zeturf.COMMENTAIRE), zet.get(avis_zeturf.BRUIT)),
        }
        # Qualification distincte du score éditorial : une intention attribuée
        # à l'entourage, sans contradiction entre les textes déjà chargés.
        from .preparation_course import intention
        preparation, preuve = intention(tuple(
            avis for fragment in textes.values() for avis in fragment if isinstance(avis, str)))
        textes = {source: [norm(fragment) for texte in avis if isinstance(texte, str)
                           for fragment in re.split(r'[.!?;,:]', texte) if norm(fragment)]
                  for source, avis in textes.items()}
        signaux = {}
        ajustement = 0.0
        for theme, (poids, favorable, defavorable) in THEMES.items():
            pour = [source for source, avis in textes.items()
                    if any(_mention(favorable, texte) for texte in avis)]
            contre = [source for source, avis in textes.items()
                      if any(_mention(defavorable, texte) for texte in avis)]
            if pour or contre:
                signaux[theme] = {'favorable': pour, 'defavorable': contre}
                ajustement += poids * (bool(pour) - bool(contre))

        soutien = []
        if pmu and numero in self.pmu.get('pronostic', [])[:3]:
            soutien.append('PMU')
        if geny.get('statut_geny_avis') == 'Favori':
            soutien.append('Geny')
        # Un classement éditorial départage les profils proches en l'absence de signal précis.
        if soutien and not signaux:
            ajustement = 0.05
        sources = [source for source in textes if textes[source] or source in soutien]
        return {
            'sources': sources,
            'signaux': signaux,
            'soutien_editorial': soutien,
            **({'preparation_attestee': preparation} if preuve == 'ENTOURAGE_ATTRIBUE' else {}),
            **({'preparation_mention_editoriale': preparation} if preuve == 'MENTION_EDITORIALE' else {}),
            'ajustement': round(max(-0.25, min(0.25, ajustement)), 4),
        }
