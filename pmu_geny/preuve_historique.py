"""Preuve d'une performance officielle ajoutée au relevé Geny avant décision."""
import re
from .echeances_production import PARIS, instant


def pmu_avant_decision(ligne, jour, observation):
    """La provenance et l'horodatage sont ceux du résultat, pas du relevé Geny."""
    if not observation or not observation.tzinfo:
        return False
    cle = str(ligne.get('course_pmu') or '')
    preuve = instant(ligne.get('verifie_utc'))
    return (re.fullmatch(re.escape(jour.isoformat()) + r'_R\d+C\d+', cle) is not None
            and str(ligne.get('source_url') or '').startswith('https://online.turfinfo.api.pmu.fr/')
            and preuve is not None and preuve <= observation
            and jour <= preuve.astimezone(PARIS).date()
            and jour < observation.astimezone(PARIS).date())
