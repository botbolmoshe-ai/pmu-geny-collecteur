"""Validation glissante des classements, exclusivement sur les captures archivées."""
from collections import defaultdict
from functools import lru_cache
from importlib.metadata import version

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss

from .audit_ml import groupes
from .cycle_ml_actif import modele_actif
from .criteres_ml import CANDIDATS
from .echeances_production import PARIS, instant
from .experience_ml import evaluate, evaluate_hybrid, matrix, paired_interval, summary
from .liaison_chevaux_v22 import nom_normalise
from .ml_v19 import ACTIVE_FEATURES, CHRONO_RESEARCH, FERRURE_RESEARCH, dataset, load, numeric
from .profils_partants import SIGNAUX_PROFILS
from .rapprochement_reunions import podium_officiel
from .signaux_geny import FIELDS as GENY_FIELDS

# Même minimum de rejeu que l'audit du ticket #112. Les seuils de promotion sont indépendants.
MIN_COURSES_REJEU = 20
FAMILLES = {
    'forme_reg_parcours': ('courses_30j', 'courses_60j', 'courses_120j', 'podiums_30j',
                           'podiums_120j', 'victoires_120j', 'disqualifications_120j',
                           'score_forme', 'forme_30j', 'forme_ancien', 'jours_repos',
                           'forme_geny_comparable', 'sorties_geny_comparables_120j',
                           'forme_pmu_discipline', 'pmu_score_direct', 'distance_ecart_m',
                           'aptitude_hippodrome', 'taux_podium_distance'),
    'chronos': CHRONO_RESEARCH,
    'engagement': ('distance_m', 'discipline_montee', 'nb_partants', 'age_ans', 'gains_euros',
                   'sexe_male', 'sexe_femelle', 'sexe_hongre'),
    'depart': ('depart_autostart', 'distance_autostart', 'position_autostart_absolue',
               'position_autostart_relative', 'ligne_autostart', 'recul_depart_m',
               'forme_geny_meme_depart', 'sorties_geny_meme_depart'),
    'ferrures': ('ferrure_d4', 'ferrure_dp', 'ferrure_da', 'ferrure_p4', 'ferrure_pa',
                 'ferrure_pp', 'ferrures_historiques_comparees', *FERRURE_RESEARCH),
    'intervenants': ('driver_score', 'entraineur_score', 'tandem_podium_lisse', 'tandem_courses'),
    'disqualifications': ('disqualifications_120j',),
    'tandem': ('tandem_podium_lisse', 'tandem_courses'),
    'ferrure_courante': ('ferrure_d4', 'ferrure_dp', 'ferrure_da', 'ferrure_p4', 'ferrure_pa', 'ferrure_pp'),
    'ferrure_historique': ('ferrures_historiques_comparees', *FERRURE_RESEARCH),
    'avis': ('avis_pmu_structure', 'avis_experts_score', 'info_ecurie_score'),
    'meteo_avis': ('meteo_pluie_mm', 'meteo_vent_kmh', 'meteo_temperature_c',
                  'meteo_humidite_pct', 'avis_pmu_structure', 'avis_experts_score', 'info_ecurie_score'),
}
BASE = tuple(f for f in ACTIVE_FEATURES if f not in SIGNAUX_PROFILS)
ENRICHIES = (*BASE, *GENY_FIELDS)
VARIANTES = {
    'actif_reentraine': ACTIVE_FEATURES, 'logistique_reference': BASE,
    'gradient_boosting_reference': BASE,
    'geny_combinees': ENRICHIES,
    'criteres_qualifies_combines': (*BASE, *(f for fields in CANDIDATS.values() for f in fields)),
    **{f'candidat_{nom}': (*BASE, *champs) for nom, champs in CANDIDATS.items()},
    **{f'avec_{f}': (*BASE, f) for f in GENY_FIELDS},
    **{f'avec_{f}': (*BASE, f) for f in SIGNAUX_PROFILS},
    **{f'sans_{nom}': tuple(f for f in BASE if f not in famille) for nom, famille in FAMILLES.items()},
}


def cohortes(cache, arrete):
    @lru_cache(maxsize=None)
    def programme(jour):
        doc = load(cache / 'sources_pmu' / f'programme_{jour}.json', {})
        return {c['code']: c for c in doc.get('inventaire_reunions', doc.get('programme', []))}

    from .echeances_production import filtre_evaluation

    rows, _ = dataset(cache, arrete)
    admissible = filtre_evaluation(cache)
    rows = [row for row in rows if admissible(row['course'])]
    acquises, rejets = {}, {}
    for cle, partants in groupes(rows).items():
        jour, code = cle.split('_', 1)
        depart = instant(partants[0]['depart'])
        arrivee = load(cache / 'arrivees' / f'{cle}.json', {})
        if f"{arrivee.get('date')}_{arrivee.get('course')}" != cle:
            rejets[cle] = 'ARRIVEE_NON_IDENTIFIEE'
            continue
        course = programme(jour).get(code, {})
        depart_actuel = instant(course.get('depart')) or depart
        obs = instant(partants[0]['observation_utc'])
        if not instant(partants[0]['capture_utc']) < min(depart, depart_actuel):
            rejets[cle] = 'CAPTURE_APRES_DEPART'
            continue
        podium = podium_officiel(cache, cle, max(depart, depart_actuel), arrete)
        if not podium:
            rejets[cle] = 'PODIUM_DEFINITIF_NON_PROUVE'
            continue
        snap = load(cache / 'ml/instantanes' / f'{cle}.json', {})
        if snap.get('source') != 'PMU_API_PARTICIPANTS':
            rejets[cle] = 'SOURCE_CAPTURE_NON_PROUVEE'
            continue
        if any((time := instant(h.get('historique_extrait_utc'))) and time > obs
               for h in snap['chevaux']):
            rejets[cle] = 'HISTORIQUE_POSTERIEUR_AU_RELEVE'
            continue
        acquises[cle] = {
            'lignes': sorted(partants, key=lambda r: r['numero']), 'observation': obs,
            'jour': depart_actuel.astimezone(PARIS).date().isoformat(),
            'label': instant(partants[0]['verifie_utc']), 'podium': podium,
            'hippodrome': course.get('hippodrome') or 'INCONNU',
            'discipline': course.get('discipline') or 'INCONNUE',
            'historique': sum(h.get('historique_complet') is True for h in snap['chevaux']),
        }
    for path in (cache / 'ml/instantanes').glob('*.json'):
        if path.stem not in acquises:
            rejets.setdefault(path.stem, 'CAPTURE_OU_ARRIVEE_NON_ADMISSIBLE')
    return acquises, rejets


def decoupage(courses):
    """Former des blocs par date de départ et appliquer les coupures sur les labels."""
    jours = defaultdict(list)
    for course in courses.values():
        jours[course['jour']].append(course)
    dates = sorted(jours)
    for i, jour in enumerate(dates):
        test = jours[jour]
        coupure_test = min(c['observation'] for c in test)
        for j in range(i - 1, -1, -1):
            validation = [c for c in jours[dates[j]] if c['label'] < coupure_test]
            if not validation:
                continue
            coupure_validation = min(c['observation'] for c in validation)
            train = [c for d in dates[:j] for c in jours[d] if c['label'] < coupure_validation]
            if len(train) >= MIN_COURSES_REJEU:
                yield jour, dates[j], train, validation, test
            break


def ajuster(nom, fields, train, modele_en_service):
    x = matrix(train, fields)
    y = [r['y'] for r in train]
    if nom == 'catboost':
        from catboost import CatBoostRanker
        model = CatBoostRanker(loss_function='PairLogit', iterations=100, depth=4,
                               verbose=False, random_seed=42, thread_count=1, allow_writing_files=False)
        model.fit(x, y, group_id=[r['course'] for r in train])
        return model.predict
    if nom == 'lightgbm':
        from lightgbm import LGBMRanker
        model = LGBMRanker(objective='lambdarank', n_estimators=100, num_leaves=15,
                           random_state=42, n_jobs=1, verbosity=-1)
        model.fit(x, y, group=[len(rows) for rows in groupes(train).values()])
        return lambda x: model.booster_.predict(x, num_threads=1)
    algo = {'actif_reentraine': modele_en_service, 'gradient_boosting_reference': 'gradient_boosting'}.get(
        nom, 'regression_logistique')
    model = modele_actif(algo).fit(x, y)
    return lambda x: model.predict_proba(x)[:, 1].round(5)


def calibration(probabilites, etiquettes):
    if not etiquettes:
        return None
    return {
        'n': len(etiquettes), 'brier': float(brier_score_loss(etiquettes, probabilites)),
        'log_loss': float(log_loss(etiquettes, probabilites, labels=[0, 1])),
        'fiabilite': [
            {'intervalle': [i / 10, (i + 1) / 10], 'n': len(vals),
             'score_moyen': float(np.mean([p for p, _ in vals])),
             'frequence_podium': float(np.mean([y for _, y in vals]))}
            for i in range(10)
            if (vals := [(p, y) for p, y in zip(probabilites, etiquettes)
                         if min(int(float(p) * 10), 9) == i])
        ],
    }


def reclasser_direct(paire, lignes, famille):
    """Corrections bornées sur les mêmes partants et à partir du score Direct figé."""
    score = paire.get('scores_direct', {})
    ordre = {n: i for i, n in enumerate(paire['direct'])}
    if set(score) != ordre.keys() or any(v is None or not 0 <= v <= 5 for v in score.values()):
        return None, 0
    valeurs = {r['numero']: r['features'] for r in lignes}
    if valeurs.keys() != ordre.keys():
        return None, 0
    corrections = {}
    for n, champs in valeurs.items():
        corrections[n] = {}
        courses = numeric(champs.get('tandem_courses')) or 0
        taux = numeric(champs.get('tandem_podium_lisse'))
        driver = numeric(champs.get('driver_score'))
        if courses >= 3 and taux is not None and driver is not None and 0 <= taux <= 1 and 0 <= driver <= 1:
            corrections[n]['tandem'] = .35 * (taux - driver)
        courses = numeric(champs.get('ferrures_historiques_comparees')) or 0
        neutre = numeric(champs.get('forme_ferrure_neutre'))
        actuelle = numeric(champs.get('forme_ferrure_actuelle'))
        if courses >= 3 and neutre is not None and actuelle is not None:
            corrections[n]['ferrure'] = max(-.4, min(.4, actuelle - neutre))
    def correction(n):
        return sum(v for nom, v in corrections[n].items() if famille in (nom, 'combine'))
    couverture = sum(any(famille in (nom, 'combine') for nom in champs) for champs in corrections.values())
    if not couverture:
        return None, 0
    ranked = sorted(ordre, key=lambda n: (-min(5, max(0, score[n] + correction(n))), ordre[n]))
    return ranked[:3], couverture


def rejeu(cache, arrete, publications, rankers=(), *, debut_test_final=None):
    courses, rejets = cohortes(cache, arrete)
    modele = load(cache / 'ml/modele_experimental_actif.json', {}).get('modele')
    if modele not in ('gradient_boosting', 'regression_logistique'):
        modele = 'regression_logistique'
    variantes = {**VARIANTES, **{nom: ENRICHIES for nom in rankers}}
    evaluations, calibrations = defaultdict(dict), defaultdict(lambda: ([], []))
    blocs, couverture_variantes = [], defaultdict(list)
    direct_couverture = defaultdict(dict)
    test_final = set()
    calibrations_finales = defaultdict(lambda: ([], []))
    blocs_disponibles = list(decoupage(courses))
    reserve = next((bloc for bloc in blocs_disponibles if bloc[0] == debut_test_final), None)
    if debut_test_final and reserve is None:
        raise ValueError('Début du test final hors des blocs admissibles')
    champs_qualifies = {f for champs in CANDIDATS.values() for f in champs}
    publiees = defaultdict(list)
    for phase, rapport in publications.items():
        for p in rapport['paires']:
            publiees[p['course']].append((phase, p))

    def lignes(bloc):
        return [r for c in sorted(bloc, key=lambda x: x['lignes'][0]['course']) for r in c['lignes']]

    for jour, jour_validation, train, validation, test in blocs_disponibles:
        if reserve and jour >= debut_test_final:
            # Figer entraînement et calibration à l’entrée dans la réserve.
            test_final.update(c['lignes'][0]['course'] for c in test)
            _, jour_validation, train, validation, _ = reserve
            if max(c['label'] for c in validation) >= min(c['observation'] for c in test):
                raise ValueError('Calibration postérieure au test final')
        a, v, t = map(lignes, (train, validation, test))
        blocs.append({'test': jour, 'validation': jour_validation, 'train_courses': len(train),
                      'validation_courses': len(validation), 'test_courses': len(test),
                      'dernier_label_train': max(c['label'] for c in train).isoformat(),
                      'premiere_observation_validation': min(c['observation'] for c in validation).isoformat(),
                      'dernier_label_validation': max(c['label'] for c in validation).isoformat(),
                      'premiere_observation_test': min(c['observation'] for c in test).isoformat()})
        direct = {}
        forme_disponible = {cle for cle, rows in groupes(t).items()
                            if all(numeric(r['features'].get('pmu_score_direct')) is not None for r in rows)}
        for cle, rows in groupes(t).items():
            for phase, p in publiees[cle]:
                if (p['observation_utc'] == courses[cle]['observation'].isoformat()
                        and set(p['direct']) == {r['numero'] for r in rows}
                        and all(r.get('nom') and p['noms_direct'].get(r['numero'])
                                and nom_normalise(r['nom']) == nom_normalise(p['noms_direct'][r['numero']])
                                for r in rows)):
                    direct[cle] = (phase, p)
                    break
        for nom, champs in variantes.items():
            modifiees = set(champs) ^ set(BASE)
            present_train = any(numeric(r['features'].get(f)) is not None for r in a for f in modifiees)
            if modifiees and present_train:
                couverture_variantes[nom].append(jour)
            if modifiees & champs_qualifies and (not present_train or not any(
                    numeric(r['features'].get(f)) is not None for r in t for f in modifiees)):
                continue
            predict = ajuster(nom, champs, a, modele)
            scores = predict(matrix(t, champs))
            evaluations[nom].update(evaluate(t, scores)['selections'])
            if nom in ('actif_reentraine', 'logistique_reference', 'gradient_boosting_reference', *rankers):
                val_scores = predict(matrix(v, champs))
                calibrateur = LogisticRegression(random_state=42).fit(val_scores.reshape(-1, 1), [r['y'] for r in v])
                p = calibrateur.predict_proba(scores.reshape(-1, 1))[:, 1]
                calibrations[nom][0].extend(p.tolist())
                calibrations[nom][1].extend(r['y'] for r in t)
                if reserve and jour >= debut_test_final:
                    calibrations_finales[nom][0].extend(p.tolist())
                    calibrations_finales[nom][1].extend(r['y'] for r in t)
            if nom == 'actif_reentraine':
                indices = [(i, r) for i, r in enumerate(t) if r['course'] in forme_disponible]
                if indices:
                    ix, rows = zip(*indices)
                    forme = [numeric(r['features']['pmu_score_direct']) for r in rows]
                    evaluations['forme_pmu_capture'].update(evaluate(rows, forme)['selections'])
                    evaluations['hybride_forme_capture'].update(evaluate_hybrid(rows, forme, scores[list(ix)])['selections'])
                indices = [(i, r) for i, r in enumerate(t) if r['course'] in direct]
                if indices:
                    ix, rows = zip(*indices)
                    valeurs = [-direct[r['course']][1]['direct'].index(r['numero']) for r in rows]
                    evaluations['hybride_direct_publie'].update(
                        evaluate_hybrid(rows, valeurs, scores[list(ix)])['selections'])
        for cle, (_, p) in direct.items():
            for famille in ('tandem', 'ferrure', 'combine'):
                selection, couverts = reclasser_direct(p, courses[cle]['lignes'], famille)
                if selection is not None:
                    nom = f'direct_{famille}'
                    evaluations[nom][cle] = selection
                    direct_couverture[nom][cle] = couverts
            evaluations['direct_publie'][cle] = p['direct'][:3]
            evaluations['ml_publie'][cle] = p['ml'][:3]

    def hits(selections):
        return {cle: len(set(sel) & set(courses[cle]['podium'])) for cle, sel in selections.items()}

    resultats = {}
    for nom, selections in evaluations.items():
        valeurs = hits(selections)
        seg = {}
        for critere in ('hippodrome', 'discipline', 'historique'):
            tranches = defaultdict(dict)
            for cle, nombre in valeurs.items():
                c = courses[cle]
                label = c[critere]
                if critere == 'historique':
                    label = 'AUCUN' if not label else 'TOUS' if label == len(c['lignes']) else 'PARTIEL'
                tranches[label][cle] = nombre
            seg[critere] = {k: summary(v) for k, v in tranches.items()}
        final = {cle: count for cle, count in valeurs.items() if cle in test_final}
        resultats[nom] = {
            'test_final': {**summary(final),
                           'calibration': calibration(*calibrations_finales[nom]),
                           'ecart_reference': paired_interval(final, hits(evaluations['logistique_reference'])),
                           'ecart_direct_publie': paired_interval(final, hits(evaluations.get('direct_publie', {})))} if final else None,
            'observations_direct_eligible': sum(direct_couverture[nom].values()) if nom in direct_couverture else None,
            **summary(valeurs),
            'gagnant_dans_top3': sum(courses[c]['podium'][0] in s for c, s in selections.items()),
            'gagnant_en_tete': sum(courses[c]['podium'][0] == s[0] for c, s in selections.items()),
            'segments': seg, 'calibration_validation_hors_test': calibration(*calibrations[nom]),
            'ecart_reference': paired_interval(valeurs, hits(evaluations['logistique_reference'])),
            'ecart_forme_pmu_capture': paired_interval(valeurs, hits(evaluations.get('forme_pmu_capture', {}))),
            'ecart_direct_publie': paired_interval(valeurs, hits(evaluations.get('direct_publie', {}))),
            'ecart_ml_publie': paired_interval(valeurs, hits(evaluations.get('ml_publie', {}))),
        }
    return {
        'nature': 'REJEU_HORS_ECHANTILLON_SANS_PROMOTION',
        'debut_test_final': debut_test_final,
        'courses_admissibles': len(courses), 'rejets_additionnels': rejets,
        'modele_actif_reentraine': modele, 'blocs': blocs,
        'dependances': {nom: version(nom) for nom in ('numpy', 'scikit-learn', *rankers)},
        'variables': variantes, 'blocs_avec_variables_modifiees_renseignees_en_train': dict(couverture_variantes),
        'statuts_criteres_candidats': {nom: 'EVALUE' if nom in resultats else 'DONNEES_HORODATEES_INSUFFISANTES'
                                    for nom, champs in variantes.items() if set(champs) & champs_qualifies},
        'resultats': resultats,
    }
