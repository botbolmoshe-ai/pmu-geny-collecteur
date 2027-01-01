"""Synchronisation idempotente pmu-data -> Google Sheets (3 onglets existants).

Aucune information inventée; les champs absents restent vides. Utilise un compte de service
partagé comme éditeur sur le Google Sheet. Les secrets ne sont jamais loggés.
"""
import csv
from collections import defaultdict
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from .selection_metier_v20_4 import hippodrome_exclu, hors_perimetre_restreint
from datetime import datetime, timezone

from dashboard.trot_analytics.correspondance_geny import CHAMP as STATUT_GENY, COLONNE as LIBELLE_GENY
from dashboard.trot_analytics.dates import date_kind, depuis_nombre, instant_iso, meme_date_sheets
from dashboard.trot_analytics.usages import GENY_HISTORIQUE, IPR
from .structure_geny import FIELDS, PROVENANCE, est_url, structurer
from .engagement_ml import LIBELLES as ENGAGEMENT_ML
from .statistiques_driver import ArchivesDriver, LIBELLES as STATS_DRIVER, NUMERIQUES as STATS_DRIVER_NUMERIC

from . import avis_zeturf
from dashboard_nicegui.simulation_view import LABELS as SIM_LABELS, NUMERIC as SIM_NUMERIC

SHEET_TABS = ('Courses & Prévisions', 'Historique chevaux', 'Résultats & Analyse')
# Nouvelle base visuelle : ne pas republier les anciennes courses apres le nettoyage.
# Les fichiers bruts, les audits et tous les historiques sont conserves dans pmu-data.
LIVE_RESET_DATE = '2026-11-12'
RETIRED_EXPERT_COLUMNS = frozenset({'avis_equidia','avis_zeturf','prono_equidia','prono_zeturf',
                                   'source_equidia','source_zeturf'})
RETIRED_SHEET_COLUMNS = {
    'Courses & Prévisions':RETIRED_EXPERT_COLUMNS | frozenset({
        'ml_proba_podium','synthese_actualite','divergences_sources',
        'avis_24h_trot','source_24h_trot','Paris · 24H au Trot · Source et lecture',
        'meteo_resume','meteo_statut','Météo · Synthèse','Météo · État'}),
    'Historique chevaux':frozenset({'rncn','nombre_partants','gains_course_eur',
        'driver_jockey','entraineur','date_source'}),
    'Résultats & Analyse':frozenset({'top3_cotes_numeros','score_cotes',
        'analyse_comparative','derniere_sync_utc'}),
}
SHEET_HEADER_LABELS = {
    'Courses & Prévisions':{'actuel_statut':'PMU · État ferrure',
        'couverture_experts':'PMU · Disponibilité avis/pronostic'},
    'Historique chevaux':{'extraction_utc':'Capture historique · UTC'},
}
AVIS_GENY_COLUMNS = ('statut_geny_avis', 'avis_geny_synthetise')
EXPERT_COLUMNS = ('avis_pmu','prono_pmu','source_pmu','couverture_experts',
                  'conditions_course','age_ans','sexe','gains_euros')
PROFILE_COLUMNS = ('profil_partant', 'profil_partant_indices')
COURSE_PMU_COLUMNS = ('course_nom_pmu', 'course_categorie_pmu', 'course_ages_admis',
                      'course_allocation_eur', 'course_parcours', 'course_mode_depart')
REPORT_NAME_COLUMNS = {'top3_direct_numeros': 'top3_direct_noms',
                       'top3_ml_numeros': 'top3_ml_noms',
                       'arrivee_officielle_numeros': 'arrivee_officielle_noms'}
DEPART_COLUMNS = ('position_autostart', 'ligne_autostart', 'capacite_autostart', 'recul_depart_m')
WINNER_SELECTION_COLUMNS = ('gagnant_direct_selection', 'gagnant_ml_selection')
WINNER_REPORT_COLUMNS = tuple(
    f'gagnant_{mode}_{field}'
    for mode in ('direct', 'ml')
    for field in ('numero', 'nom', 'rang', 'verdict')
)
COTES_COLUMNS = ('top3_cotes_valeur', 'cote_releve_utc', 'cote_rapport_utc',
                 'top3_cotes_top3', 'top3_cotes_rang', 'top3_cotes_statut', 'top3_cotes_utc')
COMPARE_COLUMNS = PROFILE_COLUMNS + EXPERT_COLUMNS + AVIS_GENY_COLUMNS + ('ml_modele_statut','top3_direct_rang','top3_direct_score','top3_direct_top3','top3_direct_statut','ml_score_non_calibre','top3_direct_utc','version_ml_utc','ml_rang','ml_top3','arrivee_rang') + COURSE_PMU_COLUMNS + WINNER_SELECTION_COLUMNS + COTES_COLUMNS + DEPART_COLUMNS + tuple(ENGAGEMENT_ML) + tuple(STATS_DRIVER) + (STATUT_GENY,)
SCORE_JALON_COLUMNS = tuple(
    f'score_{phase}_{kind}' for phase in ('h3', 'h2', 'h1') for kind in ('direct', 'ml'))
ETAT_JALON_COLUMNS = tuple(
    f'jalon_{phase}_{field}' for phase in ('h3', 'h2')
    for field in ('statut', 'echeance_utc', 'publication_utc'))
DETAILS_JALONS = frozenset(SCORE_JALON_COLUMNS + ETAT_JALON_COLUMNS)
RAPPROCHEMENT_SYNTHESE = ('reunion_pmu', 'rapprochement_statut', 'rapprochement_arrivee_statut',
                         'rapprochement_declenchement_utc', 'jalon_compare')
RAPPROCHEMENT_COLUMNS = RAPPROCHEMENT_SYNTHESE + SCORE_JALON_COLUMNS + ETAT_JALON_COLUMNS
REPORT_COLUMNS = ('course_key','date_course','hippodrome','rncn','heure_depart_paris',
                  'top3_direct_numeros','top3_direct_noms','top3_direct_calcule_utc','score_direct',
                  'top3_ml_numeros','top3_ml_noms','score_ml','etat_ml',
                  'arrivee_officielle_numeros','arrivee_officielle_noms','arrivee_verifiee_utc',
                  'statut_evaluation','conclusion','matching_direct_pct','matching_ml_pct',
                  'motif_ml_non_evaluable','top3_ml_calcule_utc') + WINNER_REPORT_COLUMNS + RAPPROCHEMENT_COLUMNS + ('analyse_ecarts_podium',) + tuple(SIM_LABELS)
REPORT_PUBLICATION_COLUMNS = tuple(field for field in REPORT_COLUMNS if field not in DETAILS_JALONS)
PREVISIONS_EN_ATTENTE = 'PREVISIONS_EN_ATTENTE_ARRIVEE'
NUMERIC_SCORES = frozenset({'score_direct','score_cotes','score_ml','score_sur_3',
                            'score_baseline','score_baseline_final', *SCORE_JALON_COLUMNS})
MATCHING_COLUMNS = frozenset({'matching_direct_pct','matching_ml_pct'})
CLEARABLE_COLUMNS = frozenset(PROFILE_COLUMNS + DEPART_COLUMNS + tuple(ENGAGEMENT_ML) + tuple(STATS_DRIVER)) | MATCHING_COLUMNS | frozenset(EXPERT_COLUMNS) | frozenset({
    *RETIRED_EXPERT_COLUMNS,  # Lecture/nettoyage des anciens formats uniquement.
    'top3_direct_rang','top3_direct_score','top3_direct_top3',
    *COTES_COLUMNS,'ml_rang','ml_top3',
    'ml_proba_podium','ml_score_non_calibre',
    'top3_direct_source_forme','top3_direct_qualite','top3_direct_historiques_exploites',
    'motif_ml_non_evaluable', 'top3_ml_calcule_utc', *REPORT_NAME_COLUMNS.values(), *WINNER_SELECTION_COLUMNS, *WINNER_REPORT_COLUMNS,
    'jalon_compare', 'historique_maj_utc', *ETAT_JALON_COLUMNS})
PARTANT_PMU_COLUMNS = frozenset({'driver_jockey','entraineur','proprietaire','ferrure','musique_pmu'})
IPR_NUMERIC = frozenset({'ipr_score', 'ipr_rang_shadow', 'ipr_n_historiques_comparables', 'ipr_couverture'})

def sheet_value(field, value):
    if value is None:return ''
    if field in SIM_NUMERIC:
        return value if type(value) in (int,float) else ''
    if field in IPR_NUMERIC or field in ENGAGEMENT_ML or field in STATS_DRIVER_NUMERIC:
        return value if type(value) in (int, float) else ''
    if field == 'top3_cotes_valeur':
        from .cotes_v19 import cote_valide
        return cote_valide(value) or ''
    if field == 'course_allocation_eur':
        return value if type(value) is int and value > 0 else ''
    if field in MATCHING_COLUMNS:
        return value if isinstance(value,(int,float)) and not isinstance(value,bool) and 0<=value<=100 else ''
    if field in NUMERIC_SCORES and str(value) in ('0','1','2','3'):
        return int(value)
    return str(value)
HIST_MAPPING = {'identifiant_cheval':'cheval_id','cheval':'nom','date_course_historique':'date',
                'hippodrome':'hippodrome','discipline':'discipline','distance_m':'distance_m',
                'classement':'classement','chrono':'chrono','source_url':'texte_source',
                'ferrure':'ferrure','extraction_utc':'_capture_historique_utc'}


# Les libelles Google Sheets sont independants des noms techniques Python.
# Une seule correspondance stable permet de conserver la synchronisation idempotente.
DISPLAY_NAMES = {
    **avis_zeturf.LIBELLES,
    STATUT_GENY:LIBELLE_GENY,
    'course_key':'Clé course (technique)',
    'date_course':'Date',
    'hippodrome':'Hippodrome',
    'rncn':'Course R/C',
    'heure_depart_paris':'Départ (Paris)',
    'discipline':'Discipline',
    'distance_m':'Distance (m)',
    'numero':'N°',
    'cheval':'Cheval',
    'profil_partant':'Profil du cheval',
    'profil_partant_indices':'Profil · Indices',
    'top3_direct_rang':'TOP3 direct · Rang',
    'top3_direct_score':'TOP3 direct · Score',
    'top3_direct_top3':'TOP3 direct · Sélection',
    'top3_direct_statut':'TOP3 direct · Couverture',
    'top3_direct_source_forme':'TOP3 direct · Source de forme',
    'top3_direct_qualite':'TOP3 direct · Qualité du contexte',
    'top3_direct_historiques_exploites':'TOP3 direct · Performances comparées',
    'musique_pmu':'Musique PMU',
    'driver_jockey':'Driver / Jockey',
    'entraineur':'Entraîneur',
    'proprietaire':'Propriétaire',
    'ferrure':'Ferrure · Course du jour',
    'top3_direct_numeros':'TOP3 direct · Chevaux',
    'top3_direct_noms':'TOP3 direct · Noms',
    'top3_direct_calcule_utc':'TOP3 direct · Heure calcul UTC',
    'score_direct':'TOP3 direct · Chevaux à l’arrivée (0–3)',
    'top3_cotes_numeros':'TOP3 cotes · Chevaux',
    'score_cotes':'TOP3 cotes · Chevaux à l’arrivée (0–3)',
    'top3_ml_numeros':'TOP3 ML · Chevaux',
    'top3_ml_noms':'TOP3 ML · Noms',
    'score_ml':'TOP3 ML · Chevaux à l’arrivée (0–3)',
    'matching_direct_pct':'TOP3 direct · Matching (%)',
    'matching_ml_pct':'TOP3 ML · Matching (%)',
    'motif_ml_non_evaluable':'ML · Motif non évalué',
    'top3_ml_calcule_utc':'TOP3 ML · Heure calcul UTC',
    'gagnant_direct_selection':'Gagnant potentiel direct · Sélection',
    'gagnant_ml_selection':'Gagnant potentiel ML · Sélection',
    'gagnant_direct_numero':'Gagnant potentiel direct · N°',
    'gagnant_direct_nom':'Gagnant potentiel direct · Nom',
    'gagnant_direct_rang':'Gagnant potentiel direct · Rang officiel',
    'gagnant_direct_verdict':'Gagnant potentiel direct · Verdict',
    'gagnant_ml_numero':'Gagnant potentiel ML · N°',
    'gagnant_ml_nom':'Gagnant potentiel ML · Nom',
    'gagnant_ml_rang':'Gagnant potentiel ML · Rang officiel',
    'gagnant_ml_verdict':'Gagnant potentiel ML · Verdict',
    'etat_ml':'ML · Statut',
    'arrivee_officielle_numeros':'Arrivée · N° officiels',
    'arrivee_officielle_noms':'Arrivée · Noms officiels',
    'arrivee_verifiee_utc':'Arrivée · Vérifiée UTC',
    'statut_evaluation':'Évaluation · État',
    'analyse_comparative':'Évaluation · Comparatif 3 méthodes',
    'conclusion':'Évaluation · Conclusion',
    'analyse_ecarts_podium':'Écarts au podium · Diagnostic',
    'derniere_sync_utc':'Dernière synchronisation UTC',

    'age_ans':'Âge (ans)',
    'sexe':'Sexe',
    'gains_euros':'Gains carrière (€)',
    'non_partant':'Non-partant (NP)',
    'historique_statut':'Historique · État',
    'historique_nb_courses_datees':'Historique · Nb performances récupérées',
    'historique_maj_utc':'Historique · Mise à jour UTC',
    'actuel_statut':'PMU · État ferrure',
    'actuel_maj_utc':'Données actuelles · Mise à jour UTC',
    'statut_prevision':'Prévisions · État',
    'avis_24h_trot':'24H au Trot · Article avant course',
    'source_24h_trot':'24H au Trot · Source et lecture UTC',
    'avis_pmu':'Avis expert PMU',
    'statut_geny_avis':'Statut Geny',
    'avis_geny_synthetise':'Avis synthétisé',
    'avis_equidia':'Avis expert Equidia',
    'avis_zeturf':'Avis expert ZEturf',
    'prono_pmu':'Pronostic PMU · Ordre publié',
    'prono_equidia':'Pronostic Equidia · Ordre publié',
    'prono_zeturf':'Pronostic ZEturf · Ordre publié',
    'source_pmu':'Source PMU · URL et collecte UTC',
    'source_equidia':'Source Equidia · URL et collecte UTC',
    'source_zeturf':'Source ZEturf · URL et collecte UTC',
    'couverture_experts':'PMU · Disponibilité avis/pronostic',
    'divergences_sources':'Sources · Divergences / avis identiques',
    'conditions_course':'Conditions de course',
    'course_nom_pmu':'Course · Nom PMU',
    'course_categorie_pmu':'Course · Catégorie PMU',
    'course_ages_admis':'Course · Âges admis',
    'course_allocation_eur':'Course · Allocation (€)',
    'course_parcours':'Course · Parcours',
    'course_mode_depart':'Course · Mode de départ',
    'position_autostart':'Autostart · Position assignée',
    'ligne_autostart':'Autostart · Ligne',
    'capacite_autostart':'Autostart · Capacité première ligne',
    'recul_depart_m':'Départ · Recul (m)',
    'synthese_actualite':'Synthèse des avis',
    'ml_modele_statut':'ML · État du modèle',
    'ml_rang':'ML · Rang',
    'version_ml_utc':'ML · Calcul UTC',
    'ml_top3':'ML · Sélection',
    'ml_proba_podium':'ML · Probabilité calibrée',
    'ml_score_non_calibre':'ML · Score non calibré',
    'top3_cotes_valeur':'Cotes · Valeur',
    'cote_releve_utc':'Cotes · Relevé UTC',
    'cote_rapport_utc':'Cotes · Rapport PMU UTC',
    'top3_cotes_top3':'Cotes · Sélection',
    'top3_cotes_rang':'Cotes · Rang',
    'top3_cotes_statut':'Cotes · État',
    'top3_direct_utc':'TOP3 direct · Calcul UTC',
    'top3_cotes_utc':'TOP3 cotes · Calcul UTC',
    'arrivee_rang':'Arrivée · Rang officiel',
    'extraction_utc':'Capture historique · UTC',
}
DISPLAY_NAMES.update({
    'reunion_pmu': 'Réunion PMU',
    'rapprochement_statut': 'État du rapprochement',
    'rapprochement_arrivee_statut': 'État de l’arrivée PMU',
    'rapprochement_declenchement_utc': 'Rapprochement · Déclenchement UTC',
    'jalon_compare': 'Jalon comparé',
    **{f'score_{phase}_{kind}': f'Score H-{phase[1:]} · {kind.upper() if kind == "ml" else "Direct"}'
       for phase in ('h3', 'h2', 'h1') for kind in ('direct', 'ml')},
    **{f'jalon_{phase}_{field}': f'H-{phase[1:]} · {label}'
       for phase in ('h3', 'h2') for field, label in (
           ('statut', 'État'), ('echeance_utc', 'Échéance UTC'), ('publication_utc', 'Publication UTC'))},
})
DISPLAY_NAMES.update(SIM_LABELS)
DISPLAY_NAMES.update(ENGAGEMENT_ML)
DISPLAY_NAMES.update(STATS_DRIVER)
DISPLAY_NAMES.update(IPR.libelles)
DISPLAY_NAMES.update(GENY_HISTORIQUE.libelles)
INVERSE_NAMES = {label:key for key,label in DISPLAY_NAMES.items()}
assert len(INVERSE_NAMES)==len(DISPLAY_NAMES)
INVERSE_NAMES.update({'Ferrure':'ferrure', 'PMU · Complétude fiche':'actuel_statut',
                      'Experts · Disponibilité par source':'couverture_experts'})


def canonical_headers(visible):
    return [INVERSE_NAMES.get(name,name) for name in visible]


def read_csv(path):
    with open(path,encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f,delimiter=';'))


def load_json(path):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError): return {}


def colname(n):
    s=''
    while n:
        n,r=divmod(n-1,26);s=chr(65+r)+s
    return s


def course_info(cache,code,date):
    from .echeances_production import inventaire_pmu

    data = load_json(cache/'sources_pmu'/f'programme_{date}.json')
    return next((c for c in inventaire_pmu(data) if c.get('code') == code),
                next((c for c in data.get('programme', []) if c.get('code') == code), {}))


def champs_course_pmu(info):
    params = info.get('parametres_pmu') or {}
    conditions = params.get('conditions')
    if not isinstance(conditions, str):
        conditions = ''
    category = re.search(r'\b(?:Groupe [IVX]+|Course [A-Z])\b', conditions, re.IGNORECASE)
    ages = re.search(
        r'\bPour\b[^,.;]{0,100}?\b(\d{1,2}(?:(?:\s*(?:à|et)\s*|\s*,\s*)\d{1,2})*)\s+ans\b',
        conditions, re.IGNORECASE)
    from .departs_trot import mode_pmu
    mode, _ = mode_pmu(info)
    return {
        'course_nom_pmu': info.get('nom') or '',
        **({'conditions_course': conditions} if conditions.strip() else {}),
        'course_categorie_pmu': category.group() if category else '',
        'course_ages_admis': f'{ages.group(1)} ans' if ages else '',
        'course_allocation_eur': info.get('allocation_eur') or params.get('montantPrix'),
        'course_parcours': (params.get('parcours') or '').capitalize(),
        'course_mode_depart': mode,
    }


def course_key(date,hippodrome,code):
    hip=str(hippodrome).strip().upper()
    for prefix in ('HIPPODROME DE PARIS-', 'HIPPODROME DE ', "HIPPODROME D'", 'HIPPODROME DU ', 'HIPPODROME DES '):
        if hip.startswith(prefix):hip=hip[len(prefix):];break
    return '|'.join([date,hip,code])


def identite_cle_registre(key):
    parts = str(key or '').split('|')
    if (len(parts) == 3 and re.fullmatch(r'\d{4}-\d{2}-\d{2}', parts[0])
            and re.fullmatch(r'R[1-9]\d*C[1-9]\d*', parts[2])):
        return f'{parts[0]}_{parts[2]}'
    return None


def stabiliser_cles_courses(existing, incoming, *, participations=False):
    """Garder la clé déjà publiée si seul le libellé de l'hippodrome a changé."""
    aliases = defaultdict(set)
    for row in existing:
        key = row.get('course_key')
        if identite := identite_cle_registre(key):
            aliases[identite].add(key)
    output = {}
    for key, row in incoming.items():
        course = row.get('course_key')
        published = aliases.get(identite_cle_registre(course), set())
        if len(published) > 1:
            raise ValueError('CLES_REGISTRE_PMU_AMBIGUES : ' + str(course))
        if published and course not in published:
            course, = published
            row = {**row, 'course_key': course}
            key = f"{course}|{row['numero']}" if participations else course
        if key in output:
            raise ValueError('DOUBLON_CLE_REGISTRE_PMU : ' + str(key))
        output[key] = row
    return output


def selection_predepart(prediction, departure, now):
    """Numéros du TOP3 enregistré, dans l'ordre de la prévision."""
    from .echeances_production import instant
    depart = instant(departure)
    created = instant(prediction.get('calcul_utc'))
    if not depart or not created or not now.tzinfo or not created < depart or created > now:
        return []
    try:
        selected = [int(h['numero']) for h in prediction['top3']]
        withdrawn = {int(n) for n in prediction.get('non_partants_confirmes', [])}
    except (KeyError, TypeError, ValueError, OverflowError):
        return []
    if len(selected) != 3 or len(set(selected)) != 3 or set(selected) & withdrawn:
        return []
    return selected if all(1 <= n <= 30 for n in selected) else []


def matching_pct(prediction, arrival, departure, now=None):
    """Score 0–100, uniquement avec preuves temporelles et podium unique."""
    from .echeances_production import instant
    now = now or datetime.now(timezone.utc)
    depart = instant(departure)
    checked = instant(arrival.get('verifie_utc'))
    if not depart or not checked or not now.tzinfo or not depart < checked <= now:
        return ''
    selected = selection_predepart(prediction, departure, now)
    if not selected:
        return ''
    try:
        from .resultats_v18 import classement_podium
        actual = set(classement_podium(arrival['arrivee']))
        if not actual:
            return ''
        return round(100*len(actual&set(selected))/3,2)
    except (KeyError,TypeError,ValueError,OverflowError):
        return ''


def conclusion_methodes(scores):
    """Comparer exclusivement les scores temporellement vérifiés, sans faux gagnant."""
    valid={name:round(value*3/100) for name,value in scores.items()
           if isinstance(value,(int,float)) and value in (0,33.33,66.67,100)}
    if not valid:
        return 'Aucune prévision indépendante évaluable avant cette arrivée'
    if len(valid)==1:
        name,hits=next(iter(valid.items()))
        return f'{name} : {hits}/3 ; aucune autre méthode évaluable'
    best=max(valid.values())
    names=', '.join(name for name,hits in valid.items() if hits==best)
    if best==0:
        return 'Échec commun : aucun cheval retrouvé (0/3)'
    if sum(hits==best for hits in valid.values())>1:
        return f'Égalité en tête : {names} ({best}/3)'
    return f'Meilleure méthode : {names} ({best}/3)'


def source_rows(cache, *, now=None):
    from .partants_actuels_v21 import profil_pmu_exclusif
    from .cotes_v19 import cote_valide, dernier_releve
    from .identites_chevaux import IndexGeny, TentativesGeny
    from .ipr import actif as ipr_actif
    publier_ipr = ipr_actif()
    identites_geny = IndexGeny(cache)
    courses, reports = {}, {}
    now = now or datetime.now(timezone.utc)
    from .identites_chevaux import champs_correspondance_geny
    tentatives_geny = TentativesGeny(cache, now)
    archives_driver = ArchivesDriver(cache, now, load_json, course_info)
    from .palmares_officiel import charger_palmares
    palmares_officiel = charger_palmares(cache, now)
    from .crack_series import charger as charger_cracks, pour_cheval as crack_du_cheval, indice as indice_crack
    classement_crack = charger_cracks(cache, now)

    def correspondance(date, code, numero, nom, pmu_id, geny_id, methode):
        tentative = tentatives_geny.retrouver(f'{date}_{code}', numero, nom, pmu_id)
        return champs_correspondance_geny(tentative, pmu_id, geny_id, methode)

    from .cycle_ml_actif import modele_disponible,STATUT
    candidat_disponible=modele_disponible(cache) is not None
    def statut_ml(document,depart):
        if document.get('statut'):return document['statut']
        if candidat_disponible:
            departure = instant_iso(depart)
            if departure and departure <= now:
                return 'ML_NON_PUBLIE_AVANT_DEPART'
            return STATUT+'_SANS_PREVISION'
        return 'ML_NON_ENTRAINE'
    from .sources_experts_v23 import champs_sheet
    from .avis_geny import champs_sheet as champs_avis_geny
    observations_zeturf = {}
    statut_carrieres = load_json(cache / 'etat_persistant.json').get('chevaux', {})

    for path in sorted((cache/'exports').glob('GENY-*/comparatif_predictions.csv')):
        try: comparisons=read_csv(path)
        except (OSError,ValueError):continue
        for r in comparisons:
            date=r.get('date','');code=r.get('course','');n=r.get('numero','')
            if not date or not code or not n:continue
            info=course_info(cache,code,date)
            if not info or hippodrome_exclu(info.get('hippodrome')) or hors_perimetre_restreint(info):continue
            hip=info.get('hippodrome','')
            k=course_key(date,hip,code);row_key=f'{k}|{n}'
            cid=path.parent.name
            manifest=load_json(cache/'manifestes'/f'{cid}.json')
            horses=(manifest.get('courses') or [{}])[0].get('partants',[])
            horse=next((h for h in horses if str(h.get('numero'))==str(n)),{})
            participant=load_json(cache/'partants_actuels'/f'{date}_{code}.json')
            actual=profil_pmu_exclusif((participant.get('chevaux') or {}).get(str(n),{}))
            suivi_path=cache/'exports'/cid/'suivi_chevaux.csv'
            try: suivi=read_csv(suivi_path)
            except (OSError,ValueError):suivi=[]
            historique=next((h for h in suivi if str(h.get('numero'))==str(n)),{})
            frozen=load_json(cache/'pronostics'/f'{date}_{code}_top3.json')
            latest=load_json(cache/'pronostics'/f'{date}_{code}_baseline_latest.json')
            ml=load_json(cache/'pronostics'/f'{date}_{code}_ml_latest.json')
            depart=str(r.get('depart',''))
            official=load_json(cache/'arrivees'/f'{date}_{code}.json')
            has_historical=bool(frozen.get('top3'))
            has_ml=bool(ml.get('top3'))
            forecast_state=('FIGE_HISTORIQUE' if has_historical else
                            'ML_SEUL_DISPONIBLE' if has_ml else 'TOP3_NON_FIGE')
            doc={'course_key':k,'date_course':date,'hippodrome':hip,'rncn':code,
                 **champs_course_pmu(info),
                 'heure_depart_paris':depart,'discipline':info.get('discipline',''),
                 'distance_m':info.get('distance_m',''),'numero':n,'cheval':r.get('nom',''),
                 'driver_jockey':actual.get('driver_jockey',''),
                 'entraineur':actual.get('entraineur',''),
                 'proprietaire':actual.get('proprietaire',''),
                 'ferrure':actual.get('ferrure',''),
                 'non_partant':r.get('statut_np',''),
                 'historique_statut':historique.get('historique_statut',''),
                 'historique_nb_courses_datees':historique.get('nombre_performances_persistantes',''),
                 'historique_maj_utc':historique.get('historique_maj_utc',''),
                 'actuel_statut':actual.get('ferrure_qualification') or ('PMU_FERRURE_DISPONIBLE' if (actual or {}).get('ferrure') else 'PMU_FERRURE_NON_RECUPEREE') if actual else 'PMU_PARTANTS_NON_RECUPERES',
                 'actuel_maj_utc':participant.get('capture_utc',''),
                 'statut_prevision':forecast_state,
                 'fige_utc':frozen.get('frozen_at',''),
                 'mode_calcul_top3':'BASELINE_HISTORIQUE' if has_historical else ('ML' if has_ml else 'NON_CALCULE'),
                 'historique_modele_statut':'FIGE' if has_historical else 'NON_CALCULE',
                 'ml_modele_statut':statut_ml(ml,depart),
                 'secours_statut':'NON_CALCULE',
                 'baseline_top3':'OUI' if any(str(h.get('numero'))==str(n) for h in frozen.get('top3',[])) else '',
                 'baseline_final_top3':'OUI' if any(str(h.get('numero'))==str(n) for h in (latest or frozen).get('top3',[])) else '',
                 'rang_top3':r.get('baseline_final_rang','') if r.get('baseline_final_top3')=='OUI' else ''}
            link, method = identites_geny.resoudre(doc['cheval'], cid, n, id_pmu=actual.get('id_pmu'))
            doc.update(correspondance(date, code, n, doc['cheval'], actual.get('id_pmu'), link.get('id'), method))
            for c in COMPARE_COLUMNS:
                 if c not in doc and c not in PROFILE_COLUMNS:doc[c]=r.get(c,'')
            # Un score brut ML n'est pas une probabilite calibree.
            if ml.get('statut')!='ML_ENTRAINE_CALIBRE':
                doc['ml_score_non_calibre']=r.get('ml_proba_podium','')
                doc['ml_proba_podium']=''
            courses[row_key]=doc
            if official.get('arrivee'):
                positions=[str(x.get('numero')) for x in sorted(official['arrivee'],key=lambda x:x.get('rang',999)) if x.get('rang') in (1,2,3)]
                if len(positions)!=3:continue
                comparison_present=bool(has_historical or has_ml)
                reports[k]={'course_key':k,'date_course':date,'hippodrome':hip,'rncn':code,
                            'heure_depart_paris':depart,
                            'top3_prevu_numeros':','.join(str(x.get('numero')) for x in (latest or frozen).get('top3',[])) if has_historical else '',
                            'fige_utc':frozen.get('frozen_at',''),
                            'arrivee_officielle_numeros':','.join(positions),
                            'source_arrivee_url':'PMU_API_PARTICIPANTS',
                            'arrivee_verifiee_utc':official.get('verifie_utc',''),
                            'score_baseline':r.get('baseline_hits_course',''),
                            'score_baseline_final':r.get('baseline_final_hits_course',''),
                            'score_ml':r.get('ml_hits_course',''),
                            'score_sur_3':r.get('baseline_final_hits_course','') if has_historical else '',
                            'etat_ml':statut_ml(ml,depart),
                            'source_export':str(path.relative_to(cache)),
                            'derniere_sync_utc':datetime.now(timezone.utc).isoformat(),
                            'statut_evaluation':'EVALUE' if comparison_present and r.get('baseline_final_hits_course') else 'ARRIVEE_SANS_TOP3_FIGE'}
    # PMU seul : creer la fiche de chaque partant meme sans manifeste/historique Geny.
    # Les trois paliers sont independants; aucun score n'est invente.
    course_files = {path.name for folder in ('partants_actuels', 'cotes')
                    for path in (cache/folder).glob('????-??-??_R*C*.json')}
    for filename in sorted(course_files):
        match=re.fullmatch(r'(\d{4}-\d{2}-\d{2})_(R\d+C\d+)\.json',filename)
        if not match:continue
        date,code=match.groups()
        info=course_info(cache,code,date)
        if not info or hippodrome_exclu(info.get('hippodrome')) or hors_perimetre_restreint(info):continue
        participant=load_json(cache/'partants_actuels'/filename)
        official=load_json(cache/'arrivees'/f'{date}_{code}.json')
        official_ranks={str(h.get('numero')):h['rang'] for h in official.get('arrivee',[])
                        if isinstance(h.get('rang'),int) and h['rang']>0}
        direct=load_json(cache/'pronostics'/f'{date}_{code}_direct.json')
        marche=load_json(cache/'pronostics'/f'{date}_{code}_cotes.json')
        cotes_source = dernier_releve(cache, {**info, 'date': date, 'code': code})
        cotes_releve = {str(h['numero']): h for h in cotes_source.get('chevaux', [])}
        participants = {n: {'nom': h.get('nom'), 'statut_np': h.get('statut_np')}
                        for n, h in cotes_releve.items()}
        participants.update(participant.get('chevaux') or {})
        selection_cotes = {n: rank for rank, n in enumerate(
            selection_predepart(marche, info.get('depart', ''), now), start=1)}
        cotes_etat = marche.get('statut', '') if selection_cotes else (
            'DONNEES_INSUFFISANTES' if marche or cotes_source else 'PAS_DE_RELEVE')
        ml=load_json(cache/'pronostics'/f'{date}_{code}_ml_latest.json')
        avis_experts=load_json(cache/'avis_experts'/f'{date}_{code}.json')
        hip=info.get('hippodrome','')
        k=course_key(date,hip,code)
        criteres = champs_course_pmu(info)
        ranks={}
        for mode,document in (('direct',direct),('cotes',marche if selection_cotes else {}),('ml',ml)):
            ranks[mode]={str(h.get('numero')):(i,h) for i,h in
                         enumerate(document.get('classement_complet',[]),start=1)}
        from .echeances_production import instant
        from .liaison_chevaux_v22 import etablir, nom_normalise
        from .profils_partants import afficher_profils, evaluer_profils
        calcul = instant(direct.get('calcul_utc'))
        depart = instant(info.get('depart'))
        from .engagement_ml import calculer as calculer_engagement
        observe = instant(participant.get('capture_utc'))
        pmu_atteste = (participant.get('source') == 'PMU_API_PARTICIPANTS' and observe and observe <= now
                       and depart and observe < depart
                       and (participant.get('date'), participant.get('course')) == (date, code))
        engagement_ml = calculer_engagement(info, participant.get('chevaux') or {}, observe) if pmu_atteste else {}
        leaders = {}
        ipr = load_json(cache/'ipr'/filename) if publier_ipr else {}
        stamp_ipr = instant(ipr.get('calcul_utc'))
        ipr_eligible = (stamp_ipr and depart and stamp_ipr < depart and stamp_ipr <= now
                        and (ipr.get('date'), ipr.get('course')) == (date, code)
                        and instant(ipr.get('depart')) == depart and ipr.get('usage') == IPR.usage)
        for mode, document in (('direct', direct), ('ml', ml)):
            selection = selection_predepart(document, info.get('depart', ''), now)
            if selection:
                leaders[mode] = str(selection[0])
        profils_predits = direct.get('profils_partants', {}) if (
            direct.get('version_profils') and calcul and depart and calcul < depart
            and instant(direct.get('depart')) == depart) else {}
        liens=etablir(cache,{'date':date,'code':code},[
            {'numero':n,'nom':v.get('nom',''),'age_ans':v.get('age_ans'),'id_pmu':v.get('id_pmu')}
            for n,v in participants.items()
        ],index=identites_geny)
        # Qualification courante séparée des prédictions archivées.
        # Le relevé PMU reste attesté; les historiques peuvent avoir été enrichis
        # depuis ce relevé, mais jamais après la date réelle de qualification.
        liens_profils = etablir(cache, {'date':date,'code':code}, [
            {'numero':n,'nom':v.get('nom',''),'age_ans':v.get('age_ans'),'id_pmu':v.get('id_pmu')}
            for n,v in (participant.get('chevaux') or {}).items()
        ], index=identites_geny, observation=now) if pmu_atteste and now < depart else {}
        for n,act in participants.items():
            act=profil_pmu_exclusif(act)
            krow=f'{k}|{n}'
            existing=courses.get(krow,{})
            direct_rank,direct_h=ranks['direct'].get(str(n),('',{}))
            cote_observee = cotes_releve.get(str(n), {})
            statut_np = act.get('statut_np') or cote_observee.get('statut_np') or 'NP_NON_VERIFIE'
            if cote_observee.get('statut_np') == 'NON_PARTANT':
                statut_np = 'NON_PARTANT'
            cote_heure = instant(cote_observee.get('heure_utc'))
            valeur_cote = cote_valide(cote_observee.get('cote')) if (
                statut_np != 'NON_PARTANT' and cote_heure and depart and cote_heure < depart
                and cote_heure <= now) else None
            depart_trot = act.get('depart_trot', {})
            capture_depart = instant(depart_trot.get('capture_utc'))
            if not (depart_trot.get('source') == 'PMU_API_PARTICIPANTS' and capture_depart
                    and depart and capture_depart < depart and capture_depart <= now
                    and statut_np == 'PARTANT'):
                depart_trot = {}
            ml_rank,ml_h=ranks['ml'].get(str(n),('',{}))
            avis=(avis_experts.get('chevaux') or {}).get(str(n),{})
            link=liens.get(str(n),{})
            link_method=link.get('methode','NON_ASSOCIE')
            hist=link.get('historique',{})
            hist_status=(
                'HISTO_PARTIEL_GENY' if hist.get('statut') in ('PARTIEL', 'PARTIEL_HISTORIQUE')
                else 'HISTO_OK_AVEC_RESERVE' if hist.get('tolerance_ecart_unitaire')
                else 'GENY_IDENTIFIE_CARRIERE_MANQUANTE' if link.get('cheval_id') and not hist
                else 'HISTO_OK_NOM_ID' if link_method in ('NOM_EXACT_ET_ID_GENY_CONFIRME','NOM_AMBIGU_ID_CONFIRME','ID_GENY_MANIFESTE_VERIFIE')
                else 'HISTO_OK_NOM' if link_method=='NOM_EXACT_UNIQUE'
                else 'HISTO_AMBIGU' if link_method=='NOM_AMBIGU'
                else 'HISTO_NON_COLLECTE')
            stats_driver = archives_driver.champs(info, act, link, now) if (
                pmu_atteste and now < depart and statut_np == 'PARTANT') else {}
            effacer_stats_driver = pmu_atteste and now < depart and statut_np == 'NON_PARTANT'
            engagement = f'{date}_{code}'
            if engagement not in observations_zeturf:
                observations_zeturf[engagement] = avis_zeturf.observations(cache, engagement, depart, now)
            current={
                **(avis_zeturf.champs_partant(observations_zeturf[engagement], n, act.get('nom'))
                   if statut_np == 'PARTANT' else {}),
                **({field: stats_driver.get(field, '') for field in STATS_DRIVER}
                   if stats_driver or effacer_stats_driver else {}),
                **champs_sheet(avis_experts,n,act.get('nom','')),
                **(champs_avis_geny(cache, f'{date}_{code}', n, act, depart, now) if statut_np == 'PARTANT' else {}),
                **criteres,
                **({champ: engagement_ml.get(n, {}).get(champ, '') if statut_np == 'PARTANT' else ''
                    for champ in ENGAGEMENT_ML} if pmu_atteste else {}),
                'historique_statut':hist_status,
                'historique_nb_courses_datees':len(hist.get('performances',[])) if hist else '',
                'historique_maj_utc':statut_carrieres.get(link.get('cheval_id'),{}).get('maj_utc','') if hist else '',
                'course_key':k,'date_course':date,'hippodrome':hip,'rncn':code,
                'heure_depart_paris':info.get('depart',''),
                'discipline':info.get('discipline',''),
                'distance_m':info.get('distance_m',''),
                'numero':str(n),'cheval':act.get('nom','') or cote_observee.get('nom') or existing.get('cheval',''),
                'driver_jockey':act.get('driver_jockey',''),
                'entraineur':act.get('entraineur',''),
                'proprietaire':act.get('proprietaire',''),
                'ferrure':act.get('ferrure',''),
                'musique_pmu':act.get('musique_pmu',''),
                'age_ans':act.get('age_ans') if act.get('age_ans') is not None else '',
                'sexe':act.get('sexe',''),
                'gains_euros':act.get('gains_euros') if act.get('gains_euros') is not None else '',
                'non_partant':statut_np,
                'arrivee_rang':official_ranks.get(str(n),''),
                'actuel_statut':act.get('ferrure_qualification') or ('FERRURE_DISPONIBLE_SOURCEE' if act.get('ferrure') else 'FERRURE_NON_RECUPEREE') if act else 'PMU_PARTANTS_NON_RECUPERES',
                'actuel_maj_utc':participant.get('capture_utc',''),
                'top3_direct_rang':direct_rank,
                'top3_direct_score':direct_h.get('score_direct',''),
                'top3_direct_top3':'OUI' if direct_rank and direct_rank<=3 else '',
                'top3_direct_statut':direct.get('statut','NON_CALCULE'),
                'top3_direct_source_forme':direct_h.get('source_forme',''),
                'top3_direct_qualite':direct_h.get('qualite_score',''),
                'top3_direct_historiques_exploites':direct_h.get('historique_exploitable','') if direct_rank else '',
                'position_autostart':depart_trot.get('position', ''),
                'ligne_autostart':depart_trot.get('ligne', ''),
                'capacite_autostart':depart_trot.get('capacite', ''),
                'recul_depart_m':depart_trot.get('recul_m', ''),
                'top3_cotes_valeur':valeur_cote if valeur_cote is not None else '',
                'cote_releve_utc':cote_observee.get('heure_utc', '') if valeur_cote is not None else '',
                'cote_rapport_utc':cote_observee.get('date_rapport_utc', '') if valeur_cote is not None else '',
                'top3_cotes_top3':'OUI' if int(n) in selection_cotes and statut_np != 'NON_PARTANT' else '',
                'top3_cotes_rang':selection_cotes.get(int(n), '') if statut_np != 'NON_PARTANT' else '',
                'top3_cotes_statut':cotes_etat,
                'ml_rang':ml_rank,
                'ml_score_non_calibre':ml_h.get('score_non_calibre',ml_h.get('proba_podium_estimee','')),
                'ml_top3':'OUI' if ml_rank and ml_rank<=3 else '',
                'ml_modele_statut':statut_ml(ml,info.get('depart','')),
                'statut_prevision':'PREVISIONS_DISPONIBLES' if any(ranks[mode] for mode in ('direct','cotes','ml')) else existing.get('statut_prevision','TOP3_NON_CALCULE'),
                'mode_calcul_top3':'DIRECT+COTES+ML_SEPARES' if any(ranks[mode] for mode in ('direct','cotes','ml')) else existing.get('mode_calcul_top3','NON_CALCULE'),
                'top3_direct_utc':direct.get('calcul_utc',''),
                'top3_cotes_utc':marche.get('calcul_utc','') if selection_cotes else '',
                'version_ml_utc':ml.get('calcul_utc',''),
            }
            facts=act.get('divergences_sources',[])
            if facts:
                current['divergences_sources']+=' ; '+ '; '.join(f"{x['champ']}: {x['valeur_retenue']} / {x['source']}={x['valeur_tiers']}" for x in facts)
            # Une version prédictive présente fait foi, y compris pour les
            # champs vides (retrait NP, sélection devenue insuffisante).
            # Un fichier absent, en revanche, n'autorise pas un effacement.
            authoritative=set(EXPERT_COLUMNS)
            if stats_driver or effacer_stats_driver:
                authoritative.update(STATS_DRIVER)
            for mode, document in (('direct', direct), ('ml', ml)):
                field = f'gagnant_{mode}_selection'
                if document or act.get('statut_np') == 'NON_PARTANT':
                    current[field] = ('OUI' if str(n) == leaders.get(mode)
                                      and act.get('statut_np') == 'PARTANT' else '')
                    authoritative.add(field)
            if direct:
                authoritative.update(('top3_direct_rang','top3_direct_score','top3_direct_top3',
                    'top3_direct_source_forme','top3_direct_qualite','top3_direct_historiques_exploites'))
            signal = profils_predits.get(str(n))
            nom = nom_normalise(act.get('nom'))
            np = act.get('statut_np') == 'NON_PARTANT' or any(
                str(numero) == str(n) for numero in direct.get('non_partants_confirmes', []))
            if (pmu_atteste and now < depart and not np and statut_np == 'PARTANT'
                    and nom and str(n) in liens_profils
                    and str(n) in (participant.get('chevaux') or {})):
                lien_profil = liens_profils[str(n)]
                capture_historique = instant((lien_profil.get('historique') or {}).get('extrait_utc'))
                # Horodater les preuves, pas le passage de synchronisation.
                # A données identiques, la projection reste strictement identique.
                observation_profil = max(observe, capture_historique) if (
                    capture_historique and capture_historique <= now) else observe
                signal = evaluer_profils({**info, 'date':date, 'code':code},
                    lien_profil, {**act, 'statut_np':statut_np}, observation_profil)
            if np or (signal and nom):
                identite_confirmee = signal and nom == nom_normalise(signal.get('nom'))
                current['profil_partant'], current['profil_partant_indices'] = (
                    afficher_profils(signal, palmares_officiel.get((str(signal.get('identifiant_historique')), nom), ()))
                    if identite_confirmee and not np else ('', ''))
                if (identite_confirmee and not np and pmu_atteste and now < depart
                        and statut_np == 'PARTANT'):
                    crack = crack_du_cheval(classement_crack, signal.get('identifiant_historique'), nom)
                    if crack:
                        profile = current['profil_partant']
                        current['profil_partant_indices'] = '\n'.join(filter(None, (
                            current['profil_partant_indices'], indice_crack(crack))))
                        if crack['rang'] <= 10 and 'Crack confirmé' not in profile:
                            current['profil_partant'] = 'Candidat Crack' + (
                                ' + ' + profile if profile and profile not in ('Non évaluable', 'Aucun profil') else '')
                authoritative.update(PROFILE_COLUMNS)
            if marche or cotes_source or statut_np == 'NON_PARTANT':
                authoritative.update(('top3_cotes_top3', 'top3_cotes_rang', 'top3_cotes_utc'))
            if cotes_source or statut_np == 'NON_PARTANT':
                authoritative.update(('top3_cotes_valeur', 'cote_releve_utc', 'cote_rapport_utc'))
            if depart_trot or statut_np == 'NON_PARTANT':
                authoritative.update(DEPART_COLUMNS)
            if ml:
                authoritative.update(('ml_rang','ml_top3','ml_score_non_calibre'))
            ipr_row = ipr.get('chevaux', {}).get(str(n), {}) if ipr_eligible else {}
            if ipr_row and nom and nom == nom_normalise(ipr_row.get('nom')):
                current.update({field: ipr_row[field] if ipr_row.get(field) is not None else ''
                                for field in IPR.libelles})
                if statut_np != ipr_row.get('statut_np'):
                    current.update(ipr_rang_shadow='', ipr_score='', ipr_confiance='NON ÉVALUABLE',
                                   ipr_motifs='Participation non confirmée au dernier relevé PMU')
                authoritative.update(IPR.libelles)
            current.update(correspondance(date, code, n, act.get('nom'), act.get('id_pmu'),
                                           link.get('cheval_id'), link_method))
            courses[krow]={**existing,**{key:value for key,value in current.items()
                                         if value is not None and (value!='' or key in authoritative)}}
        # La synthèse reprend les pronostics déjà calculés, sans attendre la réunion
        # ni attribuer un score ou une arrivée. L'arrivée et le rapprochement ci-dessous
        # restent prioritaires et utilisent exactement la même clé de course.
        if depart and now < depart:
            preview = {}
            for mode, document in (('direct', direct), ('ml', ml)):
                if not document or (document.get('date', date), document.get('course', code)) != (date, code):
                    continue
                if document.get('depart') and instant(document['depart']) != depart:
                    continue
                selection = selection_predepart(document, info.get('depart', ''), now)
                if not selection:
                    continue
                names = [str(courses.get(f'{k}|{n}', {}).get('cheval') or '').strip()
                         for n in selection]
                if not all(names):
                    continue
                preview.update({f'top3_{mode}_numeros': ','.join(map(str, selection)),
                                f'top3_{mode}_noms': ' · '.join(names),
                                f'top3_{mode}_calcule_utc': document['calcul_utc'],
                                f'gagnant_{mode}_numero': selection[0],
                                f'gagnant_{mode}_nom': names[0]})
            if preview and k not in reports:
                reports[k] = {'course_key': k, 'date_course': date, 'hippodrome': hip,
                              'rncn': code, 'heure_depart_paris': info.get('depart', ''),
                              'etat_ml': statut_ml(ml, info.get('depart', '')),
                              'statut_evaluation': PREVISIONS_EN_ATTENTE, **preview}
    from .resultats_v18 import classement_podium

    # Les arrivees PMU officielles peuvent exister sans manifeste Geny.
    # Enregistrer une ligne bilan par course meme sans TOP3.
    for arrival_file in sorted((cache/'arrivees').glob('????-??-??_R*C*.json')):
        match=re.fullmatch(r'(\d{4}-\d{2}-\d{2})_(R\d+C\d+)\.json',arrival_file.name)
        if not match:continue
        date,code=match.groups()
        info=course_info(cache,code,date)
        if not info:continue
        arrivee=load_json(arrival_file)
        podium=sorted(
            (x for x in arrivee.get('arrivee',[]) if x.get('rang') in (1,2,3)),
            key=lambda x:(x['rang'], int(x['numero'])))
        if not classement_podium(podium):
            continue
        k=course_key(date,info.get('hippodrome',''),code)
        existing=reports.get(k,{})
        forecast=load_json(cache/'pronostics'/f'{date}_{code}_top3.json')
        latest=load_json(cache/'pronostics'/f'{date}_{code}_baseline_latest.json')
        predicted=(latest or forecast).get('top3',[])
        nums=[str(x['numero']) for x in predicted]
        scores=len(set(nums)&{str(x['numero']) for x in podium}) if len(nums)==3 else ''
        direct=load_json(cache/'pronostics'/f'{date}_{code}_direct.json')
        marche=load_json(cache/'pronostics'/f'{date}_{code}_cotes.json')
        ml=load_json(cache/'pronostics'/f'{date}_{code}_ml_latest.json')
        def _eval_podium(doc):
            nums=[str(x['numero']) for x in doc.get('top3',[])]
            return (','.join(nums),len(set(nums)&{str(x['numero']) for x in podium})) if len(nums)==3 else ('','')
        direct_nums,direct_hits=_eval_podium(direct)
        cote_nums,cote_hits=_eval_podium(marche)
        ml_nums,ml_hits=_eval_podium(ml)
        scores_by_mode = {
            name:matching_pct(doc,arrivee,info.get('depart',''),now)
            for name,doc in (('Direct',direct),('ML',ml))}
        conclusion=conclusion_methodes(scores_by_mode)
        reports[k]={**existing,
                    'etat_ml':statut_ml(ml,info.get('depart','')),
                    'top3_direct_calcule_utc':direct.get('calcul_utc',''),
                    'conclusion':conclusion,
                    'top3_direct_numeros':direct_nums,'score_direct':direct_hits,
                    'top3_cotes_numeros':cote_nums,'score_cotes':cote_hits,
                    'top3_ml_numeros':ml_nums,'score_ml':ml_hits,
                    'matching_direct_pct':scores_by_mode['Direct'],
                    'matching_ml_pct':scores_by_mode['ML'],
                    'analyse_comparative':('DIRECT='+str(direct_hits)+'; COTES='+str(cote_hits)+'; ML='+str(ml_hits)),
                    'course_key':k,'date_course':date,'hippodrome':info.get('hippodrome',''),
                    'rncn':code,'heure_depart_paris':info.get('depart',''),
                    'top3_prevu_numeros':','.join(nums),
                    'fige_utc':forecast.get('frozen_at',''),
                    'arrivee_officielle_numeros':','.join(str(x['numero']) for x in podium),
                    'source_arrivee_url':arrivee.get('source','PMU_API_PARTICIPANTS'),
                    'arrivee_verifiee_utc':arrivee.get('verifie_utc',''),
                    'score_sur_3':scores,
                    'statut_evaluation':'EVALUE' if any(x!='' for x in (scores,direct_hits,cote_hits,ml_hits)) else 'ARRIVEE_SANS_TOP3_FIGE'}
        def nom_partant(numero):
            return str(courses.get(f'{k}|{numero}', {}).get('cheval') or '').strip()

        for numeros, noms in REPORT_NAME_COLUMNS.items():
            selection = reports[k].get(numeros)
            if selection:
                ordered_names = [nom_partant(n) for n in selection.split(',')]
                if all(ordered_names):
                    reports[k][noms] = ' · '.join(ordered_names)
        for mode, document, matching_value in (
            ('direct', direct, scores_by_mode['Direct']), ('ml', ml, scores_by_mode['ML'])
        ):
            prefix = f'gagnant_{mode}_'
            if matching_value == '':
                reports[k].update({prefix + field: '' for field in ('numero', 'nom', 'rang', 'verdict')})
                continue
            number = int(document['top3'][0]['numero'])
            name = nom_partant(number)
            if name:
                reports[k][prefix + 'nom'] = name
            ranks = [h['rang'] for h in arrivee['arrivee']
                     if str(h.get('numero')) == str(number) and type(h.get('rang')) is int and h['rang'] > 0]
            reports[k].update({
                prefix + 'numero': number,
                prefix + 'rang': ranks[0] if len(ranks) == 1 else '',
                prefix + 'verdict': 'Trouvé' if ranks == [1] else 'Non trouvé',
            })
    from .echeances_production import instant
    from .echeances_production import filtre_evaluation
    from .analyse_ecarts_podium import arrivee_documentee, resume
    from .rapprochement_reunions import comparer, podium_officiel

    admissible = filtre_evaluation(cache)

    for file in sorted((cache/'rapprochements').glob('????-??-??_R*.json')):
        report = load_json(file)
        date = report.get('date', '')
        for code, row in report.get('courses', {}).items():
            info = course_info(cache, code, date)
            if not info:
                continue
            key = course_key(date, info.get('hippodrome', ''), code)
            report_row = reports.setdefault(key, {
                'course_key': key, 'date_course': date, 'rncn': code,
                'hippodrome': info.get('hippodrome', ''), 'heure_depart_paris': info.get('depart', '')})
            report_row.update(reunion_pmu=report['reunion'], rapprochement_statut=report['statut'],
                              rapprochement_arrivee_statut=row['statut'],
                              rapprochement_declenchement_utc=report['declenchement_utc'])
            if not admissible(f'{date}_{code}'):
                continue
            archived = row['scores']
            departure = instant(info.get('depart'))
            archive_key = f'{date}_{code}'
            certificate = load_json(cache/'jalons'/f'{archive_key}.json')
            podium = podium_officiel(cache, archive_key, departure, now) if departure else None
            rejets = row.get('rejets', {})
            diagnostic_scores = archived
            if (podium and any(proof.get('versions') for proof in certificate.values())
                    and ('rejets' not in row or any('diagnostic' not in score for score in archived.values()))):
                official = arrivee_documentee(cache, archive_key)
                replay = comparer(cache, archive_key, departure, podium, certificate,
                                  rejets=rejets if 'rejets' not in row else None, course=info, arrivee=official)
                if 'rejets' not in row:
                    archived = replay
                diagnostic_scores = {
                    label: replay[label] if label in replay and replay[label]['sha256'] == score['sha256'] else score
                    for label, score in archived.items()
                }
            for label, score in archived.items():
                report_row['score_' + label.lower()] = score['hits_top3']
            # L'ordre inverse garde la dernière paire attestée, y compris pour les anciens bilans.
            pairs = ((phase, (archived.get(f'{phase}_direct'), archived.get(f'{phase}_ml')))
                     for phase in ('H2', 'H3', 'H1'))
            phase, pair = next(((phase, pair) for phase, pair in pairs if all(pair)), (None, None))
            report_row['jalon_compare'] = f'H-{phase[1:]}' if phase else ''
            if podium:
                sections = []
                for method in ('direct', 'ml'):
                    candidates = (phase,) if phase else ('H2', 'H3', 'H1')
                    for jalon in candidates:
                        diagnostic = diagnostic_scores.get(f'{jalon}_{method}', {}).get('diagnostic')
                        if diagnostic is not None:
                            sections.append(f'H-{jalon[1:]} · ' + resume(method, diagnostic))
                            break
                report_row['analyse_ecarts_podium'] = ('\n\n'.join(sections) if sections
                                                        else 'Diagnostic indisponible · version publiée non vérifiable')
            if not pair:
                official = row['statut'] == 'ARRIVEE_OFFICIELLE'
                direct_score = report_row.get('matching_direct_pct', '') if official else ''
                status = ('COURSE_ANNULEE' if row['statut'] == 'COURSE_ANNULEE' else 'ARRIVEE_NON_VERIFIEE')
                if official:
                    status = 'EVALUE_DIRECT' if direct_score != '' else 'ARRIVEE_SANS_TOP3_PUBLIE'
                motif = 'Course annulée par le PMU' if status == 'COURSE_ANNULEE' else 'Arrivée officielle non vérifiée'
                if official:
                    motif = ('Départ de la prévision H2 différent du départ enregistré'
                             if rejets.get('H2_ml') == 'COURSE_INCOHERENTE'
                             else 'Aucune paire Direct/ML publiée et vérifiable pour le départ enregistré')
                report_row.update(statut_evaluation=status, matching_direct_pct=direct_score,
                                  matching_ml_pct='',
                                  motif_ml_non_evaluable=motif,
                                  top3_ml_calcule_utc='',
                                  conclusion=conclusion_methodes({'Direct': direct_score}))
                for method in ('direct', 'ml'):
                    if method == 'ml' or direct_score == '':
                        report_row.update({f'gagnant_{method}_{field}': ''
                                           for field in ('numero', 'nom', 'rang', 'verdict')})
            else:
                scores = {}
                official = load_json(cache/'arrivees'/f'{date}_{code}.json')
                ranks = {horse['numero']: horse['rang'] for horse in official.get('arrivee', [])}
                for method, item in zip(('direct', 'ml'), pair):
                    numbers = item['numeros']
                    report_row[f'top3_{method}_numeros'] = ','.join(map(str, numbers))
                    report_row[f'score_{method}'] = item['hits_top3']
                    score = round(item['hits_top3'] * 100 / 3, 2)
                    report_row[f'matching_{method}_pct'] = score
                    scores[method.upper() if method == 'ml' else 'Direct'] = score
                    names = [courses.get(f'{key}|{n}', {}).get('cheval', '') for n in numbers]
                    report_row[f'top3_{method}_noms'] = ' · '.join(names) if all(names) else ''
                    report_row.update({
                        f'gagnant_{method}_numero': numbers[0],
                        f'gagnant_{method}_nom': names[0],
                        f'gagnant_{method}_rang': ranks.get(numbers[0], ''),
                        f'gagnant_{method}_verdict': 'Trouvé' if ranks.get(numbers[0]) == 1 else 'Non trouvé',
                    })
                report_row.update(etat_ml=pair[1]['statut_modele'],
                                  top3_direct_calcule_utc=pair[0]['calcul_utc'],
                                  top3_ml_calcule_utc=pair[1]['calcul_utc'], motif_ml_non_evaluable='',
                                  statut_evaluation='EVALUE', conclusion=conclusion_methodes(scores))
    from .echeances_production import PHASES
    for report_key, report_row in list(reports.items()):
        key = f"{report_row['date_course']}_{report_row['rncn']}"
        if not admissible(key):
            if report_row.get('statut_evaluation') == PREVISIONS_EN_ATTENTE:
                del reports[report_key]
                continue
            report_row.update(dict.fromkeys(NUMERIC_SCORES | MATCHING_COLUMNS, ''))
            report_row.update(statut_evaluation='HORS_PERIMETRE_P1_P2', conclusion='', jalon_compare='', analyse_ecarts_podium='')
            continue
        certificate = load_json(cache/'jalons'/f'{key}.json')
        for phase in PHASES:
            if proof := certificate.get(phase):
                prefix = f'jalon_{phase.lower()}_'
                report_row.update({prefix + 'statut': proof.get('statut', ''),
                                   prefix + 'echeance_utc': proof.get('echeance', ''),
                                   prefix + 'publication_utc': proof.get('publication_utc', '')
                                   if proof.get('statut') in ('PUBLIE_A_TEMPS', 'PUBLIE_EN_RETARD') else ''})
    return {'Courses & Prévisions': courses, 'Historique chevaux': source_historique(cache),
            'Résultats & Analyse': reports}


def source_historique(cache, identifiants=None):
    """Construire les mêmes lignes d’historique pour un lot ou pour le registre complet."""
    from .partants_actuels_v21 import ferrure_historique_explicite

    # V31: la provenance textuelle (URL ou descriptif) n'est PAS une
    # identite de course. Les memes performances sont presentes dans les
    # exports de course et les captures persistantes par cheval.
    # Ne jamais doubler un historique lorsque la provenance change.
    grouped={}
    history={}

    def identite_sportive(r):
        """Champs stables d'une performance, independants de sa provenance Geny."""
        return tuple(str(r.get(field) or '').strip().upper() for field in
                     ('discipline', 'distance_m', 'classement', 'chrono'))

    def qualite_source(value):
        s=str(value or '').strip()
        return (bool(s) and not s.lower().startswith(('http://', 'https://')), len(s))

    def ajouter_performance(ident, r):
        r=dict(r)
        r.setdefault('_statut_verification','EXTRACTION_GENY')
        date=str(r.get('date') or '').strip()
        hip=str(r.get('hippodrome') or '').strip()
        if not ident or not date or not hip or identifiants is not None and ident not in identifiants:
            return
        base=f'{ident}|{date}|{hip.upper()}'
        identite=identite_sportive(r)
        variants=grouped.setdefault(base,{})
        if identite not in variants:
            variants[identite]=dict(r)
            return
        # Fusion non destructive : completer les champs absents, donner la
        # priorite au descriptif detaille par rapport a l'URL contextuelle.
        saved=variants[identite]
        old_source=saved.get('texte_source','')
        if r.get('_capture_complete_persistante'):
            saved['_statut_verification']=r['_statut_verification']
        for field,value in r.items():
            if value is not None and str(value) and not str(saved.get(field) or ''):
                saved[field]=value
        if qualite_source(r.get('texte_source'))>qualite_source(old_source):
            saved['texte_source']=r['texte_source']

    for path in sorted((cache/'exports').glob('GENY-*/performances.csv')):
        try: perfs=read_csv(path)
        except (OSError,ValueError):continue
        for r in perfs:
            ajouter_performance(str(r.get('cheval_id') or '').strip(),r)
    # Les captures persistantes contiennent les memes courses mais parfois
    # un texte plus riche. Elles enrichissent plutot qu'elles ne dupliquent.
    journal=load_json(cache/'etat_persistant.json').get('chevaux',{})
    for folder in ('historiques', 'historiques_partiels'):
        root = cache / folder
        files = (sorted(root.glob('*/historique_geny.json')) if identifiants is None else
                 [root / ident / 'historique_geny.json' for ident in sorted(identifiants)])
        for file in files:
            if not file.is_file():
                continue
            ident=file.parent.name
            doc=load_json(file)
            partial=file.parent.parent.name=='historiques_partiels'
            if (doc.get('statut')!=('PARTIEL_HISTORIQUE' if partial else 'COMPLET')
                    or partial and doc.get('identite_verifiee') is not True
                    or not isinstance(doc.get('performances'),list)):
                continue
            cheval=journal.get(ident,{}).get('nom','')
            stamp = instant_iso(doc.get('extrait_utc'))
            captured = stamp.astimezone(timezone.utc).isoformat() if stamp else ''
            for perf in doc['performances']:
                row={'cheval_id':ident,'nom':cheval,'url_source_geny':doc.get('source_url',''),**perf,'_capture_historique_utc':captured,
                     '_capture_complete_persistante': not partial,
                     '_statut_verification': ('EXTRACTION_GENY_PARTIELLE' if partial else
                         'EXTRACTION_GENY_AVEC_RESERVE' if doc.get('tolerance_ecart_unitaire') else 'EXTRACTION_GENY')}
                if not row.get('ferrure'):
                    row['ferrure']=ferrure_historique_explicite(perf.get('texte_source',''))
                ajouter_performance(ident,row)
    for base,variants in grouped.items():
        # Reprendre l'ordre historique par provenance pour garder les cles
        # secondaires existantes si deux vraies courses ont eu lieu le meme jour.
        ordered=sorted(variants.values(),key=lambda r:str(r.get('texte_source') or ''))
        for n,r in enumerate(ordered,start=1):
            if n==1:
                k=base
            else:
                source=' '.join(str(r.get('texte_source','')).split())
                signature=source or '|'.join(str(r.get(field,'')) for field in
                                            ('discipline','distance_m','classement','chrono'))
                suffix=hashlib.sha256(signature.encode('utf-8')).hexdigest()[:16]
                k=f'{base}|{suffix}'
            doc={out:r.get(inn,'') for out,inn in HIST_MAPPING.items()}
            if not doc.get('ferrure'):
                doc['ferrure']=ferrure_historique_explicite(r.get('texte_source',''))
            legacy = r.get('texte_source', '')
            url = r.get('url_source_geny') or r.get('source_url') or legacy
            if est_url(url):
                doc['url_source_geny'] = url
            if legacy and not est_url(legacy):
                doc['texte_source'] = legacy
                if r.get('course_geny'):
                    doc.update({k: r[k] for k in FIELDS if k in r})
                    # La preuve structurée prime ; le texte peut compléter un driver absent.
                    if not doc.get('driver_geny') and (driver := structurer(legacy).get('driver_geny')):
                        doc['driver_geny'] = driver
                else:
                    doc.update(structurer(legacy))
            doc['cle_performance']=k
            doc['statut_verification']=r.get('_statut_verification','EXTRACTION_GENY')
            history[k]=doc
    from .sorties_pmu import charger, projeter
    sorties = charger(cache)
    if identifiants is not None:
        sorties = [row for row in sorties if row['id_geny'] in identifiants]
    deltas = projeter(cache, sorties, history)
    history.update(deltas)
    return history


def ensure_headers(existing, additions):
    return existing + [x for x in additions if x not in existing]


def plan_sheet(existing_headers,existing_rows,new_items,tab,now=None):
    """Planning sans mutation: met à jour uniquement les colonnes propriétaires du bridge."""
    if tab=='Historique chevaux':
        from .controle_sync_sheets import verifier_source
        verifier_source(new_items)
    keys={'Courses & Prévisions':('course_key','numero'),
          'Historique chevaux':('cle_performance',),
          'Résultats & Analyse':('course_key',)}[tab]
    additions=COMPARE_COLUMNS if tab=='Courses & Prévisions' else REPORT_PUBLICATION_COLUMNS if tab=='Résultats & Analyse' else ()
    if tab == SHEET_TABS[1] and any(row.get('cle_sortie_pmu') for row in new_items.values()):
        from .sorties_pmu import COLONNES
        additions += COLONNES
    if tab == SHEET_TABS[0]:
        from .ipr import actif
        if any(avis_zeturf.SOURCE in row for row in new_items.values()):
            additions += tuple(avis_zeturf.LIBELLES)
        if actif():
            additions += tuple(IPR.libelles)
    headers=ensure_headers(existing_headers,tuple(additions))
    columns = {}
    for index, name in enumerate(headers, 1):
        columns.setdefault(name, index)
    if not all(x in columns for x in keys):raise ValueError(f'Colonnes cle manquantes pour {tab}: {keys}')
    def rowkey(row):return '|'.join(str(row.get(x,'')).strip() for x in keys)
    present={rowkey(r):idx+2 for idx,r in enumerate(existing_rows) if all(str(r.get(k,'')).strip() for k in keys)}
    # Plusieurs variantes conservées pour une même performance ne doivent pas
    # être arbitrées en écrasant silencieusement la dernière ligne rencontrée.
    ambiguous=set()
    if tab in ('Historique chevaux', SHEET_TABS[0]):
        seen=set()
        for row in existing_rows:
            if not all(str(row.get(k,'')).strip() for k in keys):continue
            key=rowkey(row)
            if key in seen:ambiguous.add(key)
            seen.add(key)
    changes=[];append=[]
    for item in new_items.values():
        k=rowkey(item)
        if k in present:
            if k in ambiguous and tab=='Historique chevaux':continue
            row_number = present[k]
            old = existing_rows[row_number - 2]
            if tab == SHEET_TABS[2] and any(name in SIM_LABELS for name in item) and 'statut_evaluation' not in item:
                # La simulation ne modifie jamais le départ ni le bilan sportif déjà publiés.
                item = {name: val for name, val in item.items() if name in SIM_LABELS}
            if tab == SHEET_TABS[2] and item.get('statut_evaluation') == PREVISIONS_EN_ATTENTE:
                # Ne jamais rouvrir un résultat déjà traité si une archive manque.
                if (old.get('arrivee_officielle_numeros') or old.get('rapprochement_statut')
                        or old.get('statut_evaluation') not in ('', None, PREVISIONS_EN_ATTENTE)):
                    continue
                # Une reprise tardive ne doit pas écraser un TOP3 plus récent.
                champs_anciens = set()
                for mode in ('direct', 'ml'):
                    champ = f'top3_{mode}_calcule_utc'
                    ancien, nouveau = instant_iso(old.get(champ)), instant_iso(item.get(champ))
                    if ancien and nouveau and ancien > nouveau:
                        champs_anciens.update(field for field in item if
                            field.startswith((f'top3_{mode}_', f'gagnant_{mode}_')))
                        if mode == 'ml':
                            champs_anciens.add('etat_ml')
                if not item.get('top3_ml_numeros') and old.get('top3_ml_numeros'):
                    champs_anciens.add('etat_ml')
                item = {field: value for field, value in item.items() if field not in champs_anciens}
            # writes only values actually present/nonempty; leaves other cells untouched.
            for name,val in item.items():
                if k in ambiguous and (name in IPR.libelles or name in AVIS_GENY_COLUMNS or name in avis_zeturf.LIBELLES or name in STATS_DRIVER):
                    continue
                column = columns.get(name)
                if column is None:
                    continue
                value=sheet_value(name,val)
                before=old.get(name,'')
                if (tab == SHEET_TABS[1] and item.get('cle_sortie_pmu')
                        and item.get('statut_verification') == 'PMU confirmé'
                        and name in ('chrono', 'ferrure') and before not in ('', None)):
                    continue  # Un complément PMU ne remplace jamais une valeur historique renseignée.
                if tab == SHEET_TABS[1] and (
                        (name in FIELDS + PROVENANCE and before not in ('', None))
                        or (name == 'source_url' and est_url(before))):
                    continue
                differs=((before!=value or (isinstance(value,int) and
                           (not isinstance(before,(int,float)) or isinstance(before,bool))))
                         if name in NUMERIC_SCORES or name == 'top3_cotes_valeur' else (before!=value or (isinstance(before,bool) and not isinstance(value,bool)) if name in MATCHING_COLUMNS else str(before)!=str(value)))
                if date_kind(name):
                    if tab != 'Historique chevaux' and date_kind(name) == 'DATE_TIME' and value and not instant_iso(value):
                        continue
                    differs = not meme_date_sheets(name, before, value)
                if name == 'course_allocation_eur':
                    differs = ''.join(str(before).split()) != str(value)
                    if not value:
                        continue
                if name in SIM_NUMERIC or name in IPR_NUMERIC or name in ENGAGEMENT_ML or name in STATS_DRIVER_NUMERIC:
                    differs = before != value or type(before) is bool
                # Nettoyage ciblé de l'ancien scan texte : PP de petite piste,
                # DA du nom Da Costa. Une vraie ferrure sourcée reste prioritaire.
                if tab=='Historique chevaux' and name=='ferrure' and val=='':
                    from .partants_actuels_v21 import faux_code_ferrure_historique
                    if (str(old.get('source_url',''))==str(item.get('source_url',''))
                            and faux_code_ferrure_historique(item.get('source_url'),before)):
                        changes.append((row_number,column,''))
                        continue
                if (val is not None and (str(val)!='' or name in CLEARABLE_COLUMNS or name in IPR.libelles
                        or name == 'motif_verification_sortie' and item.get('cle_sortie_pmu')
                        or tab == SHEET_TABS[2] and item.get('statut_evaluation') == 'HORS_PERIMETRE_P1_P2'
                        and name in NUMERIC_SCORES | MATCHING_COLUMNS | {'conclusion', 'jalon_compare', 'analyse_ecarts_podium'}
                        or tab=='Courses & Prévisions' and name in PARTANT_PMU_COLUMNS)
                        and differs):
                    changes.append((row_number,column,value))
        else:
            append.append([sheet_value(h,item.get(h,'')) for h in headers]);present[k]=-1
    return headers,changes,append



def reconcilier_cles_historiques(existing_rows, incoming):
    """Rejouer sous la cle deja publiee si la signature technique a evolue.

    Evite les nouveaux doublons lorsque le texte Geny change ou lorsqu'un
    second hippodrome/course est decouvert au fil des captures.
    """
    from .controle_sync_sheets import cle_sportive
    from .identites_chevaux import canoniser_ligne,cle_inter_sources
    from .sorties_pmu import conditions, contexte_sortie, resultat_geny, COLONNES
    from .liaison_chevaux_v22 import nom_normalise
    from collections import defaultdict
    pmu = {row['cle_sortie_pmu']: row['cle_performance'] for row in existing_rows
           if row.get('cle_sortie_pmu')}
    legacy = {}
    if any(row.get('cle_sortie_pmu') for row in incoming.values()):
        from collections import defaultdict
        legacy = defaultdict(list)
        for row in existing_rows:
            if not row.get('cle_sortie_pmu'):
                legacy[(str(row.get('identifiant_cheval')), contexte_sortie(row))].append(row)
    aliases=[(row,canoniser_ligne(row)) for row in existing_rows]
    aliases=[(old,new) for old,new in aliases if str(old.get('identifiant_cheval'))!=str(new.get('identifiant_cheval'))]
    incoming_ids={str(row.get('identifiant_cheval')) for row in incoming.values()}
    alias_ids={str(new['identifiant_cheval']) for old,new in aliases}&incoming_ids
    alias_keys={str(old.get('cle_performance')) for old,new in aliases if str(new['identifiant_cheval']) in alias_ids}
    # Chaque ancienne ligne doit correspondre exactement à une performance
    # canonique avant de modifier son ID ou d'ajouter le reste de la carrière.
    for old,new in aliases:
        if str(new['identifiant_cheval']) not in alias_ids:continue
        matches=[row for row in incoming.values() if cle_inter_sources(row)==cle_inter_sources(new)]
        if len(matches)!=1:
            raise ValueError('PERFORMANCE_INTERSOURCE_NON_CONCORDANTE: '+str(old.get('cle_performance')))
        if old.get('ferrure') and matches[0].get('ferrure') and old['ferrure']!=matches[0]['ferrure']:
            raise ValueError('FERRURE_INTERSOURCE_NON_CONCORDANTE: '+str(old.get('cle_performance')))
    def identity_for(row):
        if str(row.get('identifiant_cheval')) in alias_ids or str(row.get('cle_performance')) in alias_keys:
            return cle_inter_sources(row)
        return cle_sportive(row)
    known={}
    occupied=set()
    sorties_pmu_connues=defaultdict(list)
    sorties_pmu_par_cle={}
    for row in existing_rows:
        if row.get("cle_sortie_pmu"):
            sorties_pmu_par_cle[row["cle_performance"]]=row
        sorties_pmu_connues[(str(row.get("identifiant_cheval")), contexte_sortie(row))].append(row)
        identity=identity_for(row)
        key=str(row.get('cle_performance') or '').strip()
        occupied.add(key)
        if identity is not None:
            if identity in known and identity[0] in alias_ids:
                raise ValueError('CORRESPONDANCE_HISTORIQUE_AMBIGUE')
            known[identity]=key
    output={}
    unmatched=[]
    for row in incoming.values():
        candidate=dict(row)
        identity=identity_for(candidate)
        if stable := candidate.get('cle_sortie_pmu'):
            key = pmu.get(stable) or (stable if stable in occupied else None)
            if not key:
                context = legacy.get((str(candidate['identifiant_cheval']), contexte_sortie(candidate)), [])
                matches = [old for old in context if conditions(old) == conditions(candidate)]
                if len(matches) == 1:
                    key = matches[0]['cle_performance']
                elif not matches and len(context) == 1 and candidate.get('motif_verification_sortie'):
                    key = context[0]['cle_performance']
            if key:
                if key in output:
                    raise ValueError('DOUBLON_CLE_APRES_RAPPROCHEMENT_HISTORIQUE: '+key)
                candidate['cle_performance'] = key
                output[key] = candidate
                continue
            unmatched.append(candidate)
            continue
        if identity not in known:
            # TRACE_DIAGNOSTIC_HISTORIQUE : une sortie PMU peut avoir été publiée
            # avant que Geny fournisse le chrono. Même cheval, contexte, résultat
            # et conditions vérifiés : enrichir la clé existante, pas créer un doublon.
            context=sorties_pmu_connues.get((str(candidate.get('identifiant_cheval')), contexte_sortie(candidate)), ())
            same=[old for old in context if old.get("cle_sortie_pmu") and conditions(old)==conditions(candidate)
                  and resultat_geny(old) and resultat_geny(old)==resultat_geny(candidate)
                  and nom_normalise(old.get('cheval'))
                  and nom_normalise(old.get('cheval'))==nom_normalise(candidate.get('cheval'))
                  and (not old.get('chrono') or not candidate.get('chrono')
                       or str(old['chrono']).strip()==str(candidate['chrono']).strip())]
            # Un contexte pluriel peut contenir deux courses différentes le même jour.
            if len(context)!=1 or len(same)!=1:
                unmatched.append(candidate)
                continue
            old=same[0]
            key=old['cle_performance']
            print(f'RAPPROCHEMENT_SORTIE_PMU_EXISTANTE cle_conservee={key} cle_geny={candidate.get("cle_performance")}', flush=True)
        else:
            key=known[identity]
        if old := sorties_pmu_par_cle.get(key):
            candidate.update({field:old[field] for field in COLONNES
                              if old.get(field) not in ('', None)})
        if key in output:
            raise ValueError('DOUBLON_CLE_APRES_RAPPROCHEMENT_HISTORIQUE: '+key)
        candidate['cle_performance']=key
        output[key]=candidate
    matched=set(output)
    proposed={str(row.get('cle_performance') or '').strip() for row in unmatched}
    for candidate in unmatched:
        key=str(candidate.get('cle_performance') or '').strip()
        if key in matched:
            # L'ordre du texte peut attribuer la clé courte à une autre course.
            # La ligne relue garde sa clé et la nouvelle variante obtient un suffixe sportif.
            sport=cle_sportive(candidate)
            existing_sport=cle_sportive(output[key])
            if not sport or not existing_sport or sport[:3]!=existing_sport[:3] or sport==existing_sport:
                raise ValueError('DOUBLON_CLE_APRES_RAPPROCHEMENT_HISTORIQUE: '+key)
            signature=json.dumps(sport, ensure_ascii=False).encode('utf-8')
            variant=f"{'|'.join(sport[:3])}|{hashlib.sha256(signature).hexdigest()[:16]}"
            if variant in occupied or variant in proposed or variant in output:
                raise ValueError('DOUBLON_CLE_APRES_RAPPROCHEMENT_HISTORIQUE: '+variant)
            print(f'VARIANTE_HISTORIQUE_CLE_DISTINCTE cle_conservee={key} cle_attribuee={variant}', flush=True)
            key=variant
            candidate['cle_performance']=key
        if key in output:
            raise ValueError('DOUBLON_CLE_APRES_RAPPROCHEMENT_HISTORIQUE: '+key)
        output[key]=candidate
    return output


def limiter_cours_registre(source, date_debut=LIVE_RESET_DATE):
    """Ne filtre que les onglets operationnels; ne touche jamais aux historiques."""
    result=dict(source)
    for onglet in ('Courses & Prévisions', 'Résultats & Analyse'):
        result[onglet]={key:row for key,row in source[onglet].items()
                        if str(row.get('date_course',''))>=date_debut}
    return result


def lire_feuille_complete(session, base, tab, properties, page_rows=2000, *, raw_dates=False, render_option='UNFORMATTED_VALUE'):
    """Lire toutes les lignes sans perdre les positions des plages vides.

    Une lecture limitée aux 5000 premières lignes faisait réinsérer les clés
    déjà présentes plus bas. La pagination borne la taille des réponses API.
    Aucune écriture n'est autorisée si une page n'a pas pu être lue.
    """
    from .lectures_sheets import get_lecture
    grid=properties.get('gridProperties',{})
    height=grid.get('rowCount',0);width=grid.get('columnCount',0)
    if height<1 or width<1 or page_rows<1:
        raise ValueError('Dimensions de feuille absentes ou invalides')
    values=[];pages=[]
    for start in range(1,height+1,page_rows):
        end=min(height,start+page_rows-1)
        name="'"+tab.replace("'","''")+"'!A"+str(start)+":"+colname(width)+str(end)
        pages.append((name,start,end))
    # Les historiques sont étroits et contiennent souvent des pages vides.
    # Regrouper davantage de pages dans ce cas en bornant le nombre de
    # cellules demandé. Le contrôle indépendant des clés reste séparé.
    pages_par_appel = max(1, min(10, 360_000 // (width * page_rows)))
    for offset in range(0,len(pages),pages_par_appel):
        group=pages[offset:offset+pages_par_appel]
        params = {'ranges': [p[0] for p in group], 'majorDimension': 'ROWS'}
        params['valueRenderOption'] = render_option
        response=get_lecture(session,base+'/values:batchGet',params=params,timeout=60)
        if response.status_code!=200:
            raise RuntimeError(f'Lecture incomplete {tab} lignes {group[0][1]}:{group[-1][2]}, HTTP {response.status_code}')
        ranges=response.json().get('valueRanges')
        if not isinstance(ranges,list) or len(ranges)!=len(group):
            raise ValueError('Lecture Sheets incomplète : plages absentes')
        for (name,start,end),data in zip(group,ranges):
            if not isinstance(data,dict):raise ValueError('Plage Sheets incohérente')
            actual=str(data.get('range','')).rsplit('!',1)
            sheet=actual[0]
            if sheet.startswith("'") and sheet.endswith("'"):sheet=sheet[1:-1].replace("''", "'")
            if (len(actual)!=2 or sheet!=tab or actual[1]!=name.rsplit('!',1)[1]
                    or data.get('majorDimension','ROWS')!='ROWS'):
                raise ValueError('Lecture Sheets incohérente : plage différente')
            rows=data.get('values',[])
            if (not isinstance(rows,list) or any(not isinstance(r,list) for r in rows)
                    or len(rows)>end-start+1):raise ValueError('Page Sheets incohérente')
            values.extend(rows)
            values.extend([[] for _ in range(end-start+1-len(rows))])
    while values and not values[-1]:values.pop()
    if values:
        headers = canonical_headers(values[0])
        if tab == SHEET_TABS[0] and (
                not all(isinstance(field, str) for field in headers)
                or headers.count('course_key') != 1 or headers.count('numero') != 1):
            for index, row in enumerate(values[1:], start=2):
                if 'course_key' in row or DISPLAY_NAMES['course_key'] in row:
                    candidate = canonical_headers(row)
                    if candidate.count('course_key') == 1 and candidate.count('numero') == 1:
                        raise ValueError(f'En-têtes de « {tab} » détectés en ligne {index}. La ligne 1 est attendue.')
            raise ValueError(f'En-têtes invalides en ligne 1 de « {tab} ».')
        if not raw_dates:
            values[1:] = [[depuis_nombre(field, cell) for field, cell in zip(headers, row)] + row[len(headers):]
                          for row in values[1:]]
    return values


def publier_plan(engine, plan, *, publications=None, erreurs_rapprochements=None, now=None,
                 clock=lambda: datetime.now(timezone.utc)):
    """Publier toutes les obligations du plan et relire les résultats ciblés."""
    from time import sleep
    from requests.exceptions import ConnectionError, Timeout
    from .moteur_sheets import ErreurSheetsTemporaire, ErreurSynchronisation
    from .sorties_pmu import confirmer_reprise_archivee, reprise_archivee_a_publier

    mode = plan.get('mode')
    courses, historique, resultats = SHEET_TABS
    reunions = {row['reunion'] for row in plan.get('rapprochements_dus', [])}
    publie_partants = mode in ('JALONS', 'GLOBAL', 'PREPARATION_J1')
    source = engine.source() if reunions or publie_partants else {}
    scope = {key: row for key, row in source.get(resultats, {}).items()
             if row.get('reunion_pmu') in reunions}
    tables = {}
    if publie_partants:
        from .reconciliation_historiques import CHAMPS_HISTORIQUE
        restitution = CHAMPS_HISTORIQUE | {STATUT_GENY, '_note_correspondance_geny'}
        participants = source[courses]
        if mode == 'JALONS':
            from .echeances_production import course_ouverte, jalons_du_jour

            codes = set(plan['selection'])
            if now is not None:
                _, programme, _ = jalons_du_jour(engine.cache, plan['date'])
                codes &= programme.keys()
            participants = {key: row for key, row in participants.items()
                            if row.get('date_course') == plan['date'] and row.get('rncn') in codes}
        if mode == 'PREPARATION_J1':
            from .preparation_j1 import courses_attendues

            date = plan['preparation_j1']['date']
            codes = courses_attendues(engine.cache, date)
            participants = {key: row for key, row in participants.items()
                            if row.get('date_course') == date and row.get('rncn') in codes}
        tables[courses] = {key: {field: val for field, val in row.items() if field not in restitution}
                           for key, row in participants.items()}
    if not publie_partants and mode != 'RAPPROCHEMENT' and not reunions:
        engine.synchroniser_cycle(include_kpi=False)
        return set()
    if mode == 'GLOBAL':
        tables[resultats] = source[resultats]
    else:
        previsions = {}
        if publie_partants:
            keys = {row.get('course_key') for row in tables[courses].values()}
            previsions = {key: row for key, row in source.get(resultats, {}).items()
                          if row.get('course_key') in keys
                          and row.get('statut_evaluation') == PREVISIONS_EN_ATTENTE}
        if previsions or scope:
            tables[resultats] = {**previsions, **scope}
    lignes_historiques = source.get(historique, {})
    reprises_archivees = set()
    if mode == 'GLOBAL' and any(row.get('cle_sortie_pmu') for row in lignes_historiques.values()):
        reprises_archivees = reprise_archivee_a_publier(engine.cache)
    if reunions or mode == 'GLOBAL':
        courses_pmu = {f"{row['date_course']}_{row['rncn']}" for row in scope.values()
                       if row.get('rapprochement_arrivee_statut') == 'ARRIVEE_OFFICIELLE'}
        jour_global = plan.get('date') if mode == 'GLOBAL' else None
        deltas = {key: row for key, row in lignes_historiques.items()
                  if (stable := row.get('cle_sortie_pmu'))
                  and (stable in reprises_archivees or stable.split('|', 2)[1] in courses_pmu
                       or row['date_course_historique'] == jour_global)}
        if deltas:
            tables[historique] = deltas
    def publier_onglet(tab, rows, instant_publication):
        if tab == courses and instant_publication is not None:
            if mode == 'JALONS':
                rows = {key: row for key, row in rows.items()
                        if course_ouverte(engine.cache, plan['date'], programme[row['rncn']], instant_publication)}
            elif mode == 'GLOBAL':
                from .echeances_production import instant

                def champs_actifs(row):
                    depart = instant(row.get('heure_depart_paris'))
                    if not depart or instant_publication < depart:
                        return row
                    return {field: val for field, val in row.items() if not (
                        field.startswith(('top3_direct_', 'ml_', 'version_ml_', 'gagnant_direct_', 'gagnant_ml_'))
                        or field in {'statut_prevision', 'mode_calcul_top3'})}

                rows = {key: champs_actifs(row) for key, row in rows.items()}
        if tab == resultats and instant_publication is not None:
            rows = {key: row for key, row in rows.items()
                    if row.get('statut_evaluation') != PREVISIONS_EN_ATTENTE
                    or (instant_iso(row.get('heure_depart_paris')) or instant_publication) > instant_publication}
        engine.synchroniser_tables({tab: rows}, scope='CYCLE_PMU' if mode == 'GLOBAL' else mode,
                                   full_source=mode == 'GLOBAL' and tab != historique,
                                   allow_structure=tab != historique, **({'lot': True} if tab == historique else {}))
        if tab == courses and instant_publication is not None:
            from .echeances_production import PARIS, instant
            from .moteur_sheets import verrou_local
            from .sync_tandem import actualiser_nouvelles_courses

            try:
                prochains = [row for row in rows.values()
                    if (depart := instant(row.get('heure_depart_paris'))) and depart > instant_publication]
                if prochains:
                    with verrou_local(engine.spreadsheet):
                        n = actualiser_nouvelles_courses(
                            engine, prochains, instant_publication.astimezone(PARIS).date())
                    if n:
                        print(f'TANDEM_PARTANTS cellules_actualisees={n}', flush=True)
            except Exception as exc:
                print(f'::warning title=Tandem cheval-driver::{type(exc).__name__} (publication non bloquée)',
                      flush=True)

    for tab, rows in tables.items():
        try:
            try:
                publier_onglet(tab, rows, now)
            except (ErreurSheetsTemporaire, ConnectionError, Timeout) as exc:
                delay = exc.delay if isinstance(exc, ErreurSheetsTemporaire) else 2
                if delay > 15 or now is None:
                    raise
                print(f'::warning title=Reprise Sheets::{tab} : nouvelle lecture dans {delay:g} s', flush=True)
                sleep(delay)
                # Replanifier les écritures depuis les clés relues, même si le premier appel a écrit.
                publier_onglet(tab, rows, clock())
        except (ErreurSynchronisation, ValueError, RuntimeError, OSError) as exc:
            if publications is None:
                raise
            publications[tab] = False
            print(f'::error title=Publication Sheets::{tab} : {exc}', flush=True)
        else:
            if tab == historique and reprises_archivees:
                confirmees = reprises_archivees & {row['cle_sortie_pmu'] for row in rows.values()}
                confirmer_reprise_archivee(engine.cache, confirmees)
            if publications is not None:
                publications[tab] = True
    if publications is not None and publications.get(resultats) is False:
        return set()
    try:
        relues = verifier_rapprochements_sheets(engine, resultats, reunions, scope,
                                               erreurs=erreurs_rapprochements)
        if publications is not None and publications.get(historique) is False:
            courses_en_echec = {row['cle_sortie_pmu'].split('|', 2)[1]
                               for row in tables[historique].values()}
            for row in scope.values():
                if f"{row['date_course']}_{row['rncn']}" in courses_en_echec:
                    reunion = row['reunion_pmu']
                    relues.discard(reunion)
                    if erreurs_rapprochements is not None:
                        erreurs_rapprochements[reunion] = 'Publication des sorties PMU à reprendre'
        if relues and historique in tables and now is not None:
            from .moteur_sheets import verrou_local
            from .sync_profils_hiver import actualiser

            try:
                engagements = {f"{row['date_course']}_{row['rncn']}" for row in scope.values()
                               if row['reunion_pmu'] in relues
                               and row.get('rapprochement_arrivee_statut') == 'ARRIVEE_OFFICIELLE'}
                if engagements:
                    with verrou_local(engine.spreadsheet):
                        nombre = actualiser(engine, lignes_historiques.values(), engagements, clock())
                    print(f'PROFILS_APRES_ARRIVEE courses={len(engagements)} profils_actualises={nombre}', flush=True)
            except Exception as exc:
                print(f'::warning title=Référentiel chevaux::{type(exc).__name__} (résultats non bloqués)', flush=True)
        return relues
    except (ErreurSynchronisation, ValueError, RuntimeError, OSError) as exc:
        if publications is None:
            raise
        publications[resultats] = False
        print(f'::error title=Relecture des rapprochements::{exc}', flush=True)
        return set()


def verifier_rapprochements_sheets(engine, resultats, reunions, scope, *, erreurs=None):
    from .moteur_sheets import ErreurSynchronisation

    def signaler(reunion, message):
        if erreurs is None:
            raise ErreurSynchronisation(message)
        erreurs[reunion] = message
        invalides.add(reunion)

    invalides = set()
    for reunion in reunions:
        record = load_json(engine.cache / 'rapprochements' / f'{reunion}.json')
        codes = {row['rncn'] for row in scope.values() if row['reunion_pmu'] == reunion}
        if record and codes != set(record.get('courses', {})):
            signaler(reunion, 'Périmètre des résultats incomplet : ' + reunion)
    if not scope:
        return set()
    values = lire_feuille_complete(engine.session, engine.base, resultats, engine.metadata()[resultats],
                                   raw_dates=True)
    if not values:
        raise ErreurSynchronisation('Relecture des rapprochements vide')
    headers = canonical_headers(values[0])
    expected_by_key = {identite_cle_registre(key) or key: row for key, row in scope.items()}
    visible = {}
    for values_row in values[1:]:
        row = dict(zip(headers, values_row))
        original = row.get('course_key')
        key = identite_cle_registre(original) or original
        if key in expected_by_key and key in visible:
            signaler(expected_by_key[key]['reunion_pmu'], 'Doublon de résultat dans Sheets : ' + key)
        visible[key] = row
    evidence = ('arrivee_officielle_numeros', 'arrivee_verifiee_utc', 'statut_evaluation',
                'matching_direct_pct', 'matching_ml_pct', 'motif_ml_non_evaluable', 'analyse_ecarts_podium')
    fields_to_check = (*[field for field in RAPPROCHEMENT_COLUMNS
                         if field not in DETAILS_JALONS or field in headers],
                       *evidence)
    for key, expected in expected_by_key.items():
        actual = visible.get(key, {})
        if not actual or any(field not in headers for field in evidence if expected.get(field) not in (None, '')) or any(
                not meme_date_sheets(field, sheet_value(field, expected[field]), actual.get(field, ''))
                             for field in fields_to_check if field in expected):
            signaler(expected['reunion_pmu'], 'Rapprochement non confirmé dans Sheets : ' + key)
    return {row['reunion_pmu'] for row in scope.values()} - invalides


def main():
    from .moteur_sheets import ErreurSynchronisation, SynchroniseurSheets
    cache=Path(os.getenv('PMU_CACHE','cache_pmu'))
    spreadsheet=os.getenv('GOOGLE_SHEETS_ID','1BjzDzC6NsLRMax2XjrCIcCIIgz6hyCJ1YTWOa5hiGLo')
    supervision = os.getenv('PMU_SUPERVISION_ONLY')
    if not os.getenv('GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON'):
        print('SYNC_GOOGLE_SHEETS=NON_CONFIGURE: secret absent')
        return int(bool(supervision or os.getenv('PMU_PREUVE_SHEETS')))
    engine=None
    try:
        engine=SynchroniseurSheets(cache,spreadsheet)
        if supervision:
            from .supervision_sheets import synchroniser
            synchroniser(engine, avec_referentiel=supervision == 'referentiel',
                         supervision_seule=supervision == 'supervision')
        elif os.getenv('PMU_KPI_ONLY')=='true':engine.synchroniser_kpi()
        elif os.getenv('PMU_KPI_DIFFERE')=='true':
            plan = load_json(Path(os.environ['PMU_PLAN'])) if os.getenv('PMU_PLAN') else {}
            publications = {}
            erreurs_rapprochements = {}
            reunions_verifiees = publier_plan(engine, plan, publications=publications,
                                               erreurs_rapprochements=erreurs_rapprochements, now=datetime.now(timezone.utc))
            from .echeances_production import preuves_sheets, sauver
            if os.getenv('PMU_PREUVE_SHEETS'):
                if plan.get('mode') in ('GLOBAL', 'JALONS', 'PREPARATION_J1') and publications.get(SHEET_TABS[0]):
                    try:
                        rows = engine.lire_courses(engine.metadata())
                    except (ErreurSynchronisation, ValueError, RuntimeError, OSError) as exc:
                        publications[SHEET_TABS[0]] = False
                        print(f'::error title=Relecture des courses::{exc}', flush=True)
                        rows = []
                else:
                    rows = []
                preuves = preuves_sheets(rows, datetime.now(timezone.utc),
                                        observations_verifiees=engine.observations_verifiees)
                if plan.get('mode') == 'PREPARATION_J1' and publications.get(SHEET_TABS[0]):
                    from .preparation_j1 import relire_partants

                    preuves['preparation_j1'] = relire_partants(cache, plan['preparation_j1']['date'], rows)
                preuves['rapprochements_verifies'] = sorted(reunions_verifiees)
                preuves['publications'] = publications
                preuves['erreurs_rapprochements'] = erreurs_rapprochements
                sauver(os.environ['PMU_PREUVE_SHEETS'], preuves)
            if not all(publications.values()) or erreurs_rapprochements:
                return 1
        else:engine.synchroniser_cycle()
        return 0
    except ErreurSynchronisation as exc:
        print(f'::error title=Synchronisation Sheets::{exc}')
        return 1
    except Exception as exc:
        print(f'::error title=Synchronisation Sheets::Echec du moteur unique : {type(exc).__name__}')
        return 1
    finally:
        if engine:engine.fermer()

if __name__=='__main__':sys.exit(main())


