"""Variables expérimentales issues des avis Geny observés avant course."""
import re

from .rapprochement_v20_6 import norm

STATUTS = {'Favori': 'favori', 'Opposant': 'opposant', 'Outsider': 'outsider', 'Délaissé': 'delaisse'}
STATUT_FEATURES = tuple(f'avis_geny_{label}' for label in STATUTS.values())
MENTIONS = {
    'avis_geny_aptitude_parcours': re.compile(
        r'\b(?:a deja brille|a deja gagne|s est deja impose) sur ce (?:parcours|trace)\b'),
    'avis_geny_risque_faute': re.compile(
        r'\b(?:question de sagesse|s il reste sage|doit rester sage|risque de faute)\b'),
    'avis_geny_preparation': re.compile(
        r'\b(?:prepare (?:ses|un|son) objectifs?|course de preparation|va effectuer sa rentree)\b'),
}
AVIS_FEATURES = tuple(MENTIONS)


def variables(doc):
    statut = doc.get('statut_geny_avis')
    avis = norm(doc.get('avis_geny_synthetise'))
    resultat = ({f'avis_geny_{etiquette}': int(nom == statut) for nom, etiquette in STATUTS.items()}
                if statut in STATUTS else {})
    if avis:
        resultat.update({nom: int(bool(motif.search(avis))) for nom, motif in MENTIONS.items()})
    return resultat


def priorite_direct(features):
    if not features:
        return 0
    return (features.get('avis_geny_favori', 0) + features.get('avis_geny_aptitude_parcours', 0)
            - features.get('avis_geny_risque_faute', 0) - features.get('avis_geny_preparation', 0))
