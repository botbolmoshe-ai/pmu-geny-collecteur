"""Mesurer les critères sur leurs preuves immuables, sans reconstruire une prévision."""
from collections import Counter, defaultdict
from statistics import median

from .criteres_ml import CANDIDATS, ETATS, INVALIDE, NON_APPLICABLE, NON_VERIFIE, QUALIFIE
from .echeances_production import instant
from .ml_v19 import ACTIVE_FEATURES, CHRONO_RESEARCH, FERRURE_RESEARCH, MODEL_SCHEMA, load, numeric
from .profils_partants import LIENS_VERIFIES
from .signaux_geny import FIELDS as GENY_FIELDS
from dashboard.trot_analytics.quality import CRITERES_PREFIX, CRITERES_SECTION

FERRURES = ('ferrure_d4', 'ferrure_dp', 'ferrure_da', 'ferrure_p4', 'ferrure_pa', 'ferrure_pp')
# Champs nécessaires à la couverture composite, source au relevé et utilisation effective.
CRITERES = {
    'historique': ('Historique Geny', (), 'Geny lié et daté, Direct et ML'),
    'forme_pmu': ('Forme PMU', ('pmu_score_direct', 'forme_pmu_discipline'), 'Musique PMU, Direct et ML'),
    'forme_geny': ('Forme comparable Geny', ('forme_geny_comparable', 'sorties_geny_comparables_120j'), 'Geny, Direct contextuel et ML'),
    'repos': ('Repos', ('jours_repos',), 'Geny, ML'),
    'disqualifications': ('Disqualifications historiques', ('disqualifications_120j',), 'Geny, ML actif'),
    'disqualifications_documentees': ('Disqualifications documentées (candidat)', CANDIDATS['disqualifications'], 'Geny, candidat'),
    'hippodrome': ('Aptitude hippodrome', ('aptitude_hippodrome',), 'Geny + programme PMU, ML actif'),
    'aptitude_hippodrome_normalisee': ('Aptitude hippodrome normalisée (candidat)', CANDIDATS['hippodrome'], 'Geny + programme PMU, candidat'),
    'ferrure_courante': ('Ferrure courante', FERRURES, 'Code ou convention documentée du flux PMU, Direct et ML'),
    'ferrure_historique': ('Ferrure comparable', ('forme_ferrure_actuelle',), 'Code Geny structuré comparé à la ferrure PMU, Direct et ML'),
    'chronos': ('Chronos comparables', CHRONO_RESEARCH, 'Chronométrie Geny, ML actif'),
    'driver': ('Driver', ('driver_score',), 'Identité PMU et podiums antérieurs, ML'),
    'entraineur': ('Entraîneur', ('entraineur_score',), 'Identité PMU et podiums antérieurs, ML'),
    'tandem': ('Affinité cheval–driver', ('tandem_courses', 'tandem_podium_lisse'), 'Identité cheval/driver et podiums antérieurs, ML'),
    'mode_depart': ('Mode de départ', ('depart_autostart',), 'Programme PMU, ML et Direct expérimental au même départ'),
    'position_autostart': ('Position autostart', ('position_autostart_absolue',), 'placeCorde PMU, ML'),
    'ligne_autostart': ('Ligne autostart', ('ligne_autostart', 'position_autostart_relative'), 'Position + capacité sourcée, ML'),
    'recul': ('Recul', ('recul_depart_m',), 'handicapDistance PMU, ML'),
    'categorie_pmu': ('Catégorie PMU', (), 'Programme PMU, traçabilité'),
    'groupe_pmu': ('Groupe PMU (candidat)', (), 'En-tête de la course PMU, candidat'),
    'classe_pmu': ('Classe PMU (candidat)', (), 'En-tête de la course PMU, candidat'),
    'parcours_pmu': ('Parcours PMU (candidat)', CANDIDATS['piste'], 'Programme PMU, candidat et contexte Direct/Geny'),
    'surface_pmu': ('Surface de piste', (), 'typePiste PMU, traçabilité'),
    'corde_pmu': ('Corde', (), 'Programme PMU, traçabilité'),
    'engagement': ('Dist., discipline, âge, sexe et gains', ('distance_m', 'discipline_montee', 'age_ans', 'sexe_hongre', 'gains_euros'), 'Programme et participants PMU, ML'),
    'meteo': ('Météo', ('meteo_pluie_mm', 'meteo_vent_kmh', 'meteo_temperature_c', 'meteo_humidite_pct'), 'Contexte daté, ML'),
    'avis': ('Avis PMU structuré', ('avis_pmu_structure',), 'Polarité structurée du flux PMU, ML'),
    'crack': ('Crack confirmé', ('est_crack',), 'Geny et gains PMU, badge Direct et ML expérimental actif'),
    'haut_potentiel': ('Haut potentiel', ('est_haut_potentiel',), 'Geny et âge PMU, badge Direct et ML expérimental actif'),
    'ipr': ('IPR', (), 'IPR certifié, observation'),
}
GENY = {'historique', 'forme_geny', 'repos', 'disqualifications', 'disqualifications_documentees',
        'hippodrome', 'aptitude_hippodrome_normalisee', 'ferrure_historique', 'chronos', 'crack', 'haut_potentiel'}
BINAIRES = {*FERRURES, 'est_crack', 'est_haut_potentiel', 'discipline_montee',
            'depart_autostart', 'autostart_pmu_atteste', 'sexe_hongre', 'sexe_femelle', 'sexe_male'}
LIMITES = {'chrono_comparable_mediane_sec_km': (60, 110), 'chrono_comparable_nb_sorties': (2, 5),
           'position_autostart_absolue': (1, 18), 'position_auto_pmu_attestee': (1, 18),
           'ligne_autostart': (1, 2), 'ligne_auto_pmu_attestee': (1, 2),
           'position_autostart_relative': (0, 1), 'position_relative_auto_pmu_attestee': (0, 1), 'tandem_podium_lisse': (0, 1),
           'tandem_courses': (1, float('inf')), 'avis_pmu_structure': (-1, 1)}


def qualifie_valeur(field, value):
    nombre = numeric(value)
    if nombre is None:
        return False
    if field in BINAIRES:
        return nombre in (0, 1)
    if field in LIMITES:
        minimum, maximum = LIMITES[field]
        return minimum <= nombre <= maximum
    return True


def qualifier(cle, champs, row, observation):
    features = row.get('features') or {}
    preuve = (row.get('qualite_criteres') or {}).get(cle)
    hist = instant(row.get('historique_extrait_utc'))
    source_geny = (hist and hist <= observation and row.get('methode_liaison') in LIENS_VERIFIES
                   and str(row.get('source_historique') or '').startswith(('https://www.geny.com/', 'https://geny.com/')))
    if cle in GENY and hist and hist > observation:
        return INVALIDE, None
    mode = features.get('autostart_pmu_atteste', features.get('depart_autostart'))
    if cle == 'mode_depart' and 'autostart_pmu_atteste' in features:
        champs = ('autostart_pmu_atteste',)
    if cle in ('position_autostart', 'ligne_autostart') and mode == 0:
        return NON_APPLICABLE, None
    if cle == 'recul' and mode == 1:
        return NON_APPLICABLE, None
    if cle in ('crack', 'haut_potentiel') and features.get('discipline_montee') == 1:
        return NON_APPLICABLE, None
    if preuve in ETATS and preuve != QUALIFIE:
        return preuve, None
    if cle == 'position_autostart' and 'position_auto_pmu_attestee' in features:
        champs = ('position_auto_pmu_attestee',)
    if cle == 'ligne_autostart' and 'ligne_auto_pmu_attestee' in features:
        champs = ('ligne_auto_pmu_attestee', 'position_relative_auto_pmu_attestee')
    if any(features.get(f) not in ('', None) and not qualifie_valeur(f, features.get(f)) for f in champs):
        return INVALIDE, None
    # Un ancien recul encodé sans mode documenté ne distingue pas un autostart.
    if cle == 'recul' and mode != 0 and preuve != QUALIFIE:
        if not (numeric(features.get('recul_depart_m')) or 0) > 0:
            return NON_VERIFIE, None
    renseigne = (all(qualifie_valeur(f, features.get(f)) for f in champs) if champs
                 else source_geny if cle == 'historique' else preuve == QUALIFIE)
    if not renseigne or (cle in GENY and not source_geny):
        return NON_VERIFIE, None
    age = (observation - hist).total_seconds() / 3600 if cle in GENY else None
    return QUALIFIE, age


def bilan(cache, arrete, *, detail=True):
    comptes = defaultdict(Counter)
    ages = defaultdict(list)
    champs_candidats = tuple(f for champs in CANDIDATS.values() for f in champs)
    variables = {f: Counter() for f in dict.fromkeys((*ACTIVE_FEATURES, *GENY_FIELDS, *champs_candidats))} if detail else {}
    n = 0
    for path in (cache / 'ml/instantanes').glob('*.json'):
        doc = load(path, {})
        if not isinstance(doc, dict) or doc.get('features_schema') != MODEL_SCHEMA:
            continue
        depart, capture, observation = (instant(doc.get(f)) for f in ('depart', 'capture_utc', 'observation_utc'))
        if (not all((depart, capture, observation)) or not observation <= capture < depart or capture > arrete
                or doc.get('source') != 'PMU_API_PARTICIPANTS' or doc.get('np_non_verifies')
                or path.stem != f"{doc.get('date')}_{doc.get('code')}"):
            continue
        rows = doc.get('chevaux') or []
        nums = [r.get('numero') for r in rows if isinstance(r, dict)]
        if (len(nums) != len(rows) or len(set(nums)) != len(rows) or len(nums) < 3
                or any(type(x) is not int or x < 1 for x in nums)):
            continue
        n += len(rows)
        for row in rows:
            for cle, (_, champs, _) in CRITERES.items():
                if cle == 'ipr':
                    continue
                etat, age = qualifier(cle, champs, row, observation)
                comptes[cle][etat] += 1
                if age is not None:
                    ages[cle].append(age)
            for champ, counter in variables.items():
                v = (row.get('features') or {}).get(champ)
                if qualifie_valeur(champ, v):
                    counter['renseignees'] += 1
                    counter['zeros'] += numeric(v) == 0
                elif v not in ('', None):
                    counter['invalides'] += 1
    # Dernier jalon certifié par course, indépendant du corpus des captures ML.
    relus = {}
    for path in (cache / 'ipr/jalons').glob('*.json'):
        cert = load(path, {})
        doc = cert.get('prevision', {})
        obs, calc, depart = (instant(doc.get(f)) for f in ('observation_utc', 'calcul_utc', 'depart'))
        stamp = instant(cert.get('publication_utc'))
        if not all((obs, calc, depart, stamp)) or not obs <= calc <= stamp < depart or stamp > arrete:
            continue
        if doc.get('preparation') or not doc.get('version'):
            continue
        key = doc.get('date'), doc.get('course')
        if key not in relus or relus[key][0] < stamp:
            relus[key] = stamp, doc
    for _, doc in relus.values():
        obs = instant(doc['observation_utc'])
        for numero in set(doc.get('partants', [])):
            row = (doc.get('chevaux') or {}).get(numero, {})
            valeur = numeric(row.get('ipr_score'))
            historique = instant(row.get('historique_extrait_utc'))
            if valeur is not None and not 0 <= valeur <= 100:
                comptes['ipr'][INVALIDE] += 1
            elif historique and historique > obs:
                comptes['ipr'][INVALIDE] += 1
            elif valeur is not None and historique and row.get('source'):
                comptes['ipr'][QUALIFIE] += 1
                ages['ipr'].append((obs - historique).total_seconds() / 3600)
            else:
                comptes['ipr'][NON_VERIFIE] += 1

    actif = load(cache / 'ml/modele_experimental_actif.json', {}) if detail else {}
    modele = set(actif.get('variables_modele') or [])
    return {'arrete_utc': arrete.isoformat(), 'observations_ml': n, 'courses_ipr_certifiees': len(relus),
            'criteres': {cle: {'libelle': libelle, 'source_usage': provenance,
                               'etats': {e: comptes[cle][e] for e in ETATS},
                               'age_geny_median_heures': round(median(ages[cle]), 2) if ages[cle] else None}
                         for cle, (libelle, _, provenance) in CRITERES.items()},
            'variables_archivees': {k: {
                **{etat: v[etat] for etat in ('renseignees', 'zeros', 'invalides')},
                'manquantes': n - v['renseignees'] - v['invalides'],
                'contrat': 'ML expérimental actif' if k in ACTIVE_FEATURES else 'ML candidat',
                'dans_le_modele_actif_archive': k in modele if actif else None,
                'renseignees_dernier_fit_actif': (actif.get('couverture_variables') or {}).get(k),
            } for k, v in variables.items()}}


def kpi_criteres(cache, maintenant):
    rapport = bilan(cache, maintenant, detail=False)
    if not rapport['observations_ml'] and not rapport['courses_ipr_certifiees']:
        return {}
    metrics = {}
    for critere in rapport['criteres'].values():
        q = critere['etats']
        total = sum(q.values()) - q[NON_APPLICABLE]
        age = critere['age_geny_median_heures']
        definition = (f"{critere['source_usage']}. {q[QUALIFIE]} qualifiés / {total} applicables ou à vérifier"
                      f" · Non applicables {q['NON_APPLICABLE']} · Absence prouvée {q['INEXISTANT']}"
                      f" · Non collectés {q['NON_COLLECTE']} · Invalides {q['INVALIDE']}"
                      f" · Non vérifiés {q['NON_VERIFIE']}")
        if age is not None:
            definition += f' · Âge médian Geny au relevé {age:g} h'
        metrics[CRITERES_PREFIX + critere['libelle']] = (q[QUALIFIE] / total if total else '', definition, total)
    return metrics
