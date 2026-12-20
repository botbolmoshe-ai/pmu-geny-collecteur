"""Libellés et couleurs communs au registre et à Streamlit."""

CRACK_CONFIRME = 'Crack confirmé'
HAUT_POTENTIEL = 'Haut potentiel'
NON_EVALUABLE = 'Non évaluable'
AUCUN_PROFIL = 'Aucun profil'
SEPARATEUR_PROFILS = ' + '
# Fond, texte et symbole. Le violet/or est prioritaire en cas de cumul.
PALETTE = {
    CRACK_CONFIRME: ('#4b2574', '#ffdf75', '★'),
    HAUT_POTENTIEL: ('#123b72', '#75eee1', '◆'),
}
COLONNE_PROFIL = 'Profil du cheval'
COLONNE_INDICES = 'Profil · Indices'


def libelles_profils(value):
    """Normaliser l'ancien libellé du registre à la lecture."""
    libelles = str(value or '').split(SEPARATEUR_PROFILS)
    return tuple(CRACK_CONFIRME if libelle == 'Crack' else libelle for libelle in libelles if libelle)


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
