"""Affichage du registre courant, compatible avec les modules déjà chargés par Streamlit."""
from .logic import number, timestamp
from .profils import AUCUN_PROFIL, COLONNE_INDICES, COLONNE_PROFIL, NON_EVALUABLE, libelles_profils


def cote_affichee(row, depart, now):
    """Lire le rapport PMU publié, sans inventer ni prolonger une cote."""
    stamp = timestamp(row.get('Cotes · Rapport PMU UTC', row.get('Cotes · Relevé UTC')))
    value = number(row.get('Cotes · Valeur'))
    if (row.get('Non-partant (NP)') == 'PARTANT' and value is not None
            and value > 0 and stamp and depart and stamp < depart and stamp <= now):
        return value, stamp
    return None, None


HORS_PERIMETRE = 'Hors périmètre · attelé uniquement'


def profils_ligne(row):
    """Distinguer absence de qualification et absence de preuve."""
    if row.get('Non-partant (NP)') == 'NON_PARTANT':
        return ()
    if profils := libelles_profils(row.get(COLONNE_PROFIL)):
        return profils
    indices = set(str(row.get(COLONNE_INDICES) or '').splitlines())
    if 'Évalué · aucun profil confirmé' in indices:
        return (AUCUN_PROFIL,)
    if HORS_PERIMETRE in indices:
        return (HORS_PERIMETRE,)
    return (NON_EVALUABLE,)
