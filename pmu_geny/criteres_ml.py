"""Provenance et signaux candidats calculés au relevé PMU, sans requête."""
from collections import defaultdict
from datetime import date
import re

from .engagement_ml import LIBELLES as ENGAGEMENT_ML

QUALIFIE = 'QUALIFIE'
NON_APPLICABLE = 'NON_APPLICABLE'
INEXISTANT = 'INEXISTANT'
NON_COLLECTE = 'NON_COLLECTE'
INVALIDE = 'INVALIDE'
NON_VERIFIE = 'NON_VERIFIE'
ETATS = (QUALIFIE, NON_APPLICABLE, INEXISTANT, NON_COLLECTE, INVALIDE, NON_VERIFIE)

CANDIDATS = {
    'engagement_relatif': tuple(ENGAGEMENT_ML),
    'hippodrome': ('aptitude_hippodrome_normalisee',),
    'disqualifications': ('disqualifications_120j_documentees',),
    'niveau_course': ('groupe_pmu_1', 'groupe_pmu_2', 'groupe_pmu_3',
                      *(f'classe_pmu_{c.lower()}' for c in 'ABCDEFGH')),
    'piste': ('piste_pmu_grande', 'piste_pmu_petite', 'piste_pmu_mixte'),
    'autostart': ('autostart_pmu_atteste', 'position_auto_pmu_attestee',
                  'ligne_auto_pmu_attestee', 'position_relative_auto_pmu_attestee'),
}

# Ces codes composés figurent dans les programmes PMU archivés.
MODES_COMPOSES = {'APPRENTIS_LADS_JOCKEYS_AUTOSTART', 'EUROPEENNE_AUTOSTART',
                 'INTERNATIONALE_AUTOSTART', 'NATIONALE_AUTOSTART'}
PISTES = {'grande piste': 'grande', 'petite piste': 'petite',
          'grande et petite piste': 'mixte'}


def programme_qualifie(course):
    """Extraire le niveau du bloc descriptif lui-même, jamais des conditions d'admission."""
    from .departs_trot import mode_pmu
    from .selection_metier_v20_4 import normaliser

    p = course.get('parametres_pmu') or {}
    mode, champ = mode_pmu(course)
    categorie = p.get('categorieParticularite')
    if isinstance(categorie, str) and categorie in MODES_COMPOSES:
        mode, champ = ('', '') if mode == 'Volté' else ('Autostart', 'categorieParticularite')
    conditions = p.get('conditions')
    niveau = None
    etat_niveau = NON_COLLECTE if not conditions else NON_VERIFIE
    if isinstance(conditions, str):
        # « Course n » est l'ordre du programme hippique. La référence PMU
        # RnCn peut suivre un ordre différent. Le libellé de tête fait foi.
        match = re.match(r'^\s*(.+?)\s+Course\s+[1-9]\d*\s+(?:Groupe\s+(I{1,3})|Course\s+([A-H]))\b',
                         conditions, flags=re.I)
        if match:
            nom = normaliser(course.get('nom'))
            if nom and nom == normaliser(match[1]):
                niveau = ('groupe', len(match[2])) if match[2] else ('classe', match[3].upper())
                etat_niveau = QUALIFIE
            elif nom:
                etat_niveau = INVALIDE
    piste = PISTES.get(normaliser(p.get('parcours')))
    return {'mode': mode, 'champ_mode': champ, 'niveau': niveau, 'piste': piste,
            'parcours_source': p.get('parcours'), 'surface': p.get('typePiste'), 'corde': p.get('corde'),
            'categorie': categorie, 'etat_niveau': etat_niveau}


def historique_qualifie(course, lien, observation):
    from .echeances_production import PARIS, instant
    from .formes_contextuelles_v32 import _classement, _discipline
    from .profils_partants import DISQUALIFICATIONS, LIENS_VERIFIES
    from .selection_metier_v20_4 import normaliser_hippodrome

    hist = lien.get('historique') or {}
    capture = instant(hist.get('extrait_utc'))
    depart = instant(course.get('depart'))
    if (lien.get('methode') not in LIENS_VERIFIES or not lien.get('cheval_id') or not capture or not depart
            or hist.get('statut') not in ('COMPLET', 'PARTIEL', 'PARTIEL_HISTORIQUE')
            or not observation.tzinfo or not capture <= observation < depart
            or not str(hist.get('source_url', '')).startswith(('https://www.geny.com/', 'https://geny.com/'))):
        return {}, {}
    disco = _discipline(course.get('discipline'))
    site = normaliser_hippodrome(course.get('hippodrome'))
    jour_course = depart.astimezone(PARIS).date()
    jour_preuve = capture.astimezone(PARIS).date()
    sorties = defaultdict(set)
    dates_invalides = False
    for row in hist.get('performances', []):
        if not isinstance(row, dict) or _discipline(row.get('discipline')) != disco or not disco:
            continue
        try:
            jour = date.fromisoformat(row.get('date'))
        except (TypeError, ValueError):
            dates_invalides = True
            continue
        if not jour <= jour_preuve or not 1 <= (jour_course - jour).days <= 730:
            continue
        rang = str(row.get('classement') or '').strip().casefold()
        if rang in ('np', 'non partant'):
            continue
        hippodrome = normaliser_hippodrome(row.get('hippodrome'))
        sorties[jour].add((hippodrome, rang, str(row.get('distance_m'))))

    preuves = {'historique': QUALIFIE}
    valeurs = {}
    recent = [options for jour, options in sorties.items() if (jour_course - jour).days <= 120]
    rangs = [next(iter(options))[1] for options in recent if len(options) == 1]
    if rangs and len(rangs) == len(recent) and not dates_invalides and all(
            _classement(rang) is not None and rang not in ('r', 'dist') for rang in rangs):
        valeurs['disqualifications_120j_documentees'] = sum(rang in DISQUALIFICATIONS for rang in rangs)
    visite = [options for options in sorties.values() if site and any(option[0] == site for option in options)]
    if visite and all(len(options) == 1 for options in visite):
        parcours = [next(iter(options))[1] for options in visite]
        if all(_classement(rang) is not None for rang in parcours):
            valeurs['aptitude_hippodrome_normalisee'] = sum(
                bool(re.fullmatch(r'[123](?:er|e|eme|ème)?', rang)) for rang in parcours) / len(parcours)
    if hist.get('statut') == 'COMPLET' and not dates_invalides:
        if not sorties and hist.get('performances') == []:
            preuves['historique'] = INEXISTANT
        if not recent and disco:
            preuves['disqualifications_documentees'] = INEXISTANT
        if site and not visite and all(all(option[0] for option in options) for options in sorties.values()):
            preuves['aptitude_hippodrome_normalisee'] = INEXISTANT
    return valeurs, preuves


def relever(course, programme, item, profil, lien, observation, *, champs):
    """Produire des métadonnées de qualité et des variables réservées au candidat."""
    from .departs_trot import depart_partant_pmu, entier
    from .formes_contextuelles_v32 import _discipline

    valeurs, etats = historique_qualifie(course, lien, observation)
    mode = programme['mode']
    ferrure = profil.get('ferrure_qualification')
    if ferrure in ('CODE_RECONNU', 'CONVENTION_PMU'):
        etats['ferrure_courante'] = QUALIFIE
    elif ferrure == 'CODE_INCONNU':
        etats['ferrure_courante'] = INVALIDE
    else:
        etats['ferrure_courante'] = NON_COLLECTE

    for cle, raw in (('driver', 'driver_jockey'), ('entraineur', 'entraineur')):
        if not profil.get(raw):
            etats[cle] = NON_COLLECTE
    etats['tandem'] = (QUALIFIE if 'tandem_courses' in champs else
                      NON_COLLECTE if not profil.get('driver_jockey') else NON_VERIFIE)
    if 'avis_pmu_structure' not in champs:
        avis = item.get('avisEntraineur')
        etats['avis'] = NON_COLLECTE if avis is None else NON_VERIFIE
    if _discipline(course.get('discipline')) == 'm':
        etats.update(crack=NON_APPLICABLE, haut_potentiel=NON_APPLICABLE)
    if mode:
        auto = mode == 'Autostart'
        valeurs['autostart_pmu_atteste'] = int(auto)
        etats['mode_depart'] = QUALIFIE
        if not auto:
            etats['position_autostart'] = NON_APPLICABLE
            etats['ligne_autostart'] = NON_APPLICABLE
        else:
            etats['recul'] = NON_APPLICABLE
            raw = item.get('placeCorde')
            position = entier(raw, maximum=18)
            details = profil.get('depart_trot') or {}
            if details.get('mode') != 'Autostart':
                params = {**(course.get('parametres_pmu') or {}), 'typeDepart': 'Autostart'}
                details = depart_partant_pmu({**course, 'parametres_pmu': params}, item)
            capacity = details.get('capacite')
            if position is not None and (not capacity or position <= 2 * capacity):
                valeurs['position_auto_pmu_attestee'] = position
                etats['position_autostart'] = QUALIFIE
                if details.get('ligne') in (1, 2) and capacity:
                    valeurs['ligne_auto_pmu_attestee'] = details['ligne']
                    valeurs['position_relative_auto_pmu_attestee'] = ((position - 1) % capacity) / capacity
                    etats['ligne_autostart'] = QUALIFIE
            else:
                etats['position_autostart'] = NON_COLLECTE if raw is None else INVALIDE
    niveau = programme['niveau']
    if niveau:
        groupe, code = niveau
        etats['groupe_pmu'] = QUALIFIE if groupe == 'groupe' else INEXISTANT
        etats['classe_pmu'] = QUALIFIE if groupe == 'classe' else NON_APPLICABLE
        cible = f'{groupe}_pmu_{str(code).lower()}'
        valeurs.update({f: int(f == cible) for f in CANDIDATS['niveau_course']})
    else:
        etats.update(groupe_pmu=programme['etat_niveau'], classe_pmu=programme['etat_niveau'])
    if piste := programme['piste']:
        etats['parcours_pmu'] = QUALIFIE
        valeurs.update({f: int(f == 'piste_pmu_' + piste) for f in CANDIDATS['piste']})
    elif not programme['parcours_source']:
        etats['parcours_pmu'] = NON_COLLECTE
    for critere, valeur in (('surface_pmu', programme['surface']), ('corde_pmu', programme['corde']),
                            ('categorie_pmu', programme['categorie'])):
        if isinstance(valeur, str) and valeur.strip() and valeur != 'INCONNU':
            etats[critere] = QUALIFIE
        else:
            etats[critere] = NON_VERIFIE if valeur else NON_COLLECTE
    return valeurs, etats
