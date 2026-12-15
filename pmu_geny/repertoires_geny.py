"""Rapprochement des répertoires Geny archivés, sans client réseau ni parseur HTML."""
from .selection_metier_v20_4 import (
    HIPPODROMES_P2, normaliser_hippodrome, resoudre_hippodrome_p2, signature_hippodrome,
)


# Libellés éditoriaux attestés pour le même hippodrome.
ALIAS_HIPPODROMES = {'rouen mauquenchy': 'mauquenchy', 'cagnes mer': 'cagnes sur mer'}


def hippodrome_geny(nom):
    normalise = normaliser_hippodrome(nom)
    nom_connu = ALIAS_HIPPODROMES.get(normalise, normalise)
    p2, _ = resoudre_hippodrome_p2(nom_connu)
    return p2 or nom_connu


def cle_course(lieu, numero, heure):
    # Le numéro de réunion Geny peut différer de celui du PMU.
    return f'{hippodrome_geny(lieu)}|{numero}|{heure}'


def liens_repertoire(doc, hippodrome, numero, heure):
    cle = cle_course(hippodrome, numero, heure)
    liens = doc.get('liens', {})
    lieu, numero, heure = cle.split('|')
    # Les anciens répertoires peuvent contenir la clé sans article ou préposition.
    ancien = signature_hippodrome(lieu)
    principal = liens.get(cle)
    secondaire = liens.get(f'{ancien}|{numero}|{heure}') if lieu in HIPPODROMES_P2 and ancien != lieu else None
    if principal is not None and secondaire is not None and principal != secondaire:
        return {}
    return principal or secondaire or {}
