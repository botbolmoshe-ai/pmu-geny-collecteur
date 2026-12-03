"""Repères textuels pour la lecture des avis éditoriaux du registre."""
import re

REGLES = {
    'Préparation passée': r'\bcourses? de remise en jambes\b',
    'Préparation annoncée': r'\b(?:servira|doit servir) (?:de préparation|à préparer)\b',
    'Objectif évoqué': r'\b(?:a visé|vise|a pour objectif|s’est fixé comme objectif)\b',
    'Ambition évoquée': r'\b(?:renouer avec la victoire|ambitionne (?:la victoire|le podium)|vise (?:la victoire|le podium))\b',
    'Progression évoquée': r'\b(?:sur la montante|(?:devrait|va certainement) progresser)\b',
    'Réserve exprimée': r'\b(?:manque (?:encore )?de condition|reste à confirmer|ne sera pas à 100\s*%)',
    'Engagement favorable évoqué': r'\b(?:bel engagement|engagement favorable|idéalement engagé(?:e)?)\b',
    'Ferrure mentionnée': r'\b(?:évoluer pieds nus|déferré(?:e)? des quatre pieds)\b',
}


def relever_mentions(avis):
    if not isinstance(avis, str):
        return {}
    texte = ' '.join(avis.replace("'", "’").split())
    return {libelle: match[0] for libelle, motif in REGLES.items()
            if (match := re.search(motif, texte, re.IGNORECASE))}
