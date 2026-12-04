"""Entraîner et comparer des modèles attelés à partir des archives en lecture seule."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .audit_ml import groupes
from .echeances_production import instant, lire, sauver
from .experience_ml import matrix
from .liaison_chevaux_v22 import nom_normalise
from .ml_v19 import dataset, numeric
from .performance_prospective import prevision_publiee
from .rapprochement_reunions import podium_officiel
from .statistiques_predictions import paired_interval, summary

CHAMPS = (
    'forme_pmu_discipline', 'age_ans', 'gains_euros', 'sexe_male', 'sexe_femelle', 'sexe_hongre',
    'ferrure_d4', 'ferrure_dp', 'ferrure_da', 'ferrure_p4', 'ferrure_pa', 'ferrure_pp',
    'forme_geny_comparable', 'jours_repos', 'podiums_120j', 'disqualifications_120j',
)
SCHEMA = 'validation-attele-logistique-v1'
MIN_COURSES, MIN_LIGNES, TAILLE_COHORTE = 150, 1500, 100
VERSION_HYBRIDE = 'direct-logistique-rangs-egaux-v1'


def corpus(source, arrete):
    lignes, _ = dataset(source, arrete)
    admises, rejets = {}, Counter()
    for cle, rows in groupes(lignes).items():
        if not all(r['capture_qualifiante'] and numeric(r['features'].get('discipline_montee')) == 0
                   for r in rows):
            rejets['DISCIPLINE_OU_CAPTURE_NON_QUALIFIEE'] += 1
            continue
        if not podium_officiel(source, cle, instant(rows[0]['depart']), arrete):
            rejets['PODIUM_NON_ATTESTE'] += 1
            continue
        if sum(numeric(r['features'].get(CHAMPS[0])) is not None for r in rows) < 3:
            rejets['FORME_ATTELEE_INSUFFISANTE'] += 1
            continue
        resultat = lire(source / 'arrivees' / f'{cle}.json')
        statuts = resultat.get('statuts_participation')
        if statuts is not None and any(statuts.get(str(r['numero'])) != 'PARTANT' for r in rows):
            rejets['PARTANTS_MODIFIES_APRES_CAPTURE'] += 1
            continue
        admises[cle] = (rows, statuts is not None)
    return admises, dict(rejets)


def direct_apparie(source, cle, rows):
    dep = instant(rows[0]['depart'])
    releve = instant(rows[0]['observation_utc'])
    identites = {r['numero']: nom_normalise(r.get('nom') or '') for r in rows}
    jalons = lire(source / 'jalons' / f'{cle}.json')
    for phase in ('H2', 'H3'):
        cert = jalons.get(phase, {})
        preuve = cert.get('versions', {}).get('direct', {})
        calc, publication = (instant(preuve.get(k)) for k in ('calcul_utc', 'publication_utc'))
        if not (calc and publication and releve <= calc <= publication < dep
                and instant(preuve.get('lecture_sheets_utc')) == publication
                and instant(preuve.get('capture_partants_utc')) == releve):
            continue
        try:
            doc, top3 = prevision_publiee(source, cle, 'direct', preuve, dep)
            classement = {int(r['numero']): nom_normalise(r['nom']) for r in doc['classement_complet']}
        except (KeyError, TypeError, ValueError):
            continue
        if (instant(doc.get('donnees_observees_utc')) == releve and all(identites.values())
                and classement == identites and top3 <= identites.keys()):
            hippodrome = preuve.get('programme_pmu', {}).get('identite', {}).get('hippodrome', '')
            ordre_direct = list(classement)
            if set(ordre_direct[:3]) == top3 and len(doc['classement_complet']) == len(classement):
                return phase, ordre_direct, preuve['sha256'], hippodrome
    return None


def empreinte(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def entrainer(lignes, identifiant, sortie, role):
    x = matrix(lignes, CHAMPS)
    modele = make_pipeline(SimpleImputer(strategy='median', add_indicator=True), StandardScaler(),
                           LogisticRegression(C=1, max_iter=500))
    modele.fit(x, [r['y'] for r in lignes])
    path = sortie / f'{role}-{identifiant}.joblib'
    joblib.dump(modele, path)
    return {
        'schema': SCHEMA, 'donnees_sha256': identifiant, 'modele_sha256': empreinte(path),
        'fichier': path.name, 'fige_utc': datetime.now(timezone.utc).isoformat(),
        'champs': list(CHAMPS), 'courses': len(groupes(lignes)), 'observations': len(lignes),
        'dernier_label_utc': max(instant(r['verifie_utc']) for r in lignes).isoformat(),
        'couverture': dict(zip(CHAMPS, np.isfinite(x).sum(axis=0).tolist())),
    }


def top3_hybride(ordre_direct, ordre_ml):
    """Combiner les rangs à poids égaux et départager avec l'ordre Direct."""
    rang_ml = {n: i for i, n in enumerate(ordre_ml)}
    return [n for _, n in sorted(enumerate(ordre_direct),
                                  key=lambda item: item[0] + rang_ml[item[1]])[:3]]


def evaluer(source, admises, modeles, sortie, hybride_fige=None):
    archives = {}
    for cle, (rows, statuts_finaux) in admises.items():
        if not statuts_finaux:
            continue
        releve = instant(rows[0]['observation_utc'])
        disponibles = {role: item for role, item in modeles.items()
                       if instant(item['fige_utc']) < releve}
        if not disponibles:
            continue
        direct = direct_apparie(source, cle, rows)
        if not direct:
            continue
        phase, ordre_direct, preuve, hippodrome = direct
        top3 = ordre_direct[:3]
        podium = {r['numero'] for r in rows if r['y']}
        datum = {
            'observation_utc': rows[0]['observation_utc'], 'arrivee_verifiee_utc': rows[0]['verifie_utc'],
            'jalon_direct': phase, 'direct_sha256': preuve, 'hippodrome': hippodrome,
            'podium': sorted(podium), 'top3_direct': top3, 'direct': len(podium & set(top3)),
        }
        archives[cle] = (rows, disponibles, podium, datum, ordre_direct, releve)

    estimateurs = {}
    for role, item in modeles.items():
        fichier = sortie / item['fichier']
        if (fichier.resolve().parent != sortie or item['schema'] != SCHEMA
                or item['champs'] != list(CHAMPS) or empreinte(fichier) != item['modele_sha256']
                or not instant(item['dernier_label_utc']) <= instant(item['fige_utc'])):
            raise ValueError(f'Intégrité du modèle {role} non vérifiée')
        estimateurs[role] = joblib.load(fichier)

    details = {}
    for cle, (rows, disponibles, podium, datum, ordre_direct, releve) in archives.items():
        for role, item in disponibles.items():
            scores = estimateurs[role].predict_proba(matrix(rows, CHAMPS))[:, 1]
            ordre_ml = [n for _, n in sorted(zip(scores, (r['numero'] for r in rows)),
                                             key=lambda p: (-p[0], p[1]))]
            selection = ordre_ml[:3]
            datum[role] = len(podium.intersection(selection))
            datum[f'top3_{role}'] = selection
            datum[f'{role}_sha256'] = item['modele_sha256']
            if role == 'reference' and hybride_fige and hybride_fige < releve:
                hybride = top3_hybride(ordre_direct, ordre_ml)
                datum.update(hybride=len(podium.intersection(hybride)), top3_hybride=hybride,
                             hybride_version=VERSION_HYBRIDE)
        details[cle] = datum
    return details


def bilan(details):
    mesures = {}
    for role in ('reference', 'candidat'):
        apparies = {cle: d for cle, d in details.items() if role in d}
        for zone, courses in (('tous', apparies), ('vincennes', {
            cle: d for cle, d in apparies.items() if 'VINCENNES' in d['hippodrome'].upper()
        })):
            gauche = {cle: d[role] for cle, d in courses.items()}
            droite = {cle: d['direct'] for cle, d in courses.items()}
            communs = {cle: d for cle, d in courses.items() if {'reference', 'candidat'} <= d.keys()}
            mesures[f'{role}_{zone}'] = {
                'ml': summary(gauche), 'direct': summary(droite),
                'ml_moins_direct': paired_interval(gauche, droite),
                'candidat_moins_reference': paired_interval(
                    {cle: d['candidat'] for cle, d in communs.items()},
                    {cle: d['reference'] for cle, d in communs.items()},
                ) if role == 'candidat' else None,
            }
    return mesures


def bilan_hybride(details, fige):
    mesures = {}
    apparies = {cle: d for cle, d in details.items() if 'hybride' in d}
    for zone, courses in (('tous', apparies), ('vincennes', {
        cle: d for cle, d in apparies.items() if 'VINCENNES' in d['hippodrome'].upper()
    })):
        score = summary({cle: d['hybride'] for cle, d in courses.items()})
        direct = summary({cle: d['direct'] for cle, d in courses.items()})
        ecart = paired_interval({cle: d['hybride'] for cle, d in courses.items()},
                                {cle: d['direct'] for cle, d in courses.items()})
        verdict = 'ECHANTILLON_INSUFFISANT'
        if len(courses) >= TAILLE_COHORTE:
            gain_etaye = ecart['ic95_bootstrap_par_course'][0] > 0
            au_moins_deux = score['au_moins_2_sur_3'] >= direct['au_moins_2_sur_3']
            verdict = 'GAIN_A_EXAMINER' if gain_etaye and au_moins_deux else 'GAIN_NON_ETABLI'
        mesures[zone] = {
            'hybride': score, 'direct': direct, 'hybride_moins_direct': ecart, 'verdict': verdict,
            'top3_modifies': sum(set(d['top3_hybride']) != set(d['top3_direct']) for d in courses.values()),
            'courses_ameliorees': sum(d['hybride'] > d['direct'] for d in courses.values()),
            'courses_degradees': sum(d['hybride'] < d['direct'] for d in courses.values()),
        }
    return {'version': VERSION_HYBRIDE, 'fige_utc': fige.isoformat(), 'mesures': mesures}


def executer(source, sortie, revision):
    source, sortie = source.resolve(), sortie.resolve()
    if source == sortie or source in sortie.parents or sortie in source.parents:
        raise ValueError('Les archives et les résultats doivent être dans des répertoires distincts')
    sortie.mkdir(parents=True, exist_ok=True)
    arrete = datetime.now(timezone.utc)
    etat = lire(sortie / 'etat.json')
    if etat and etat.get('schema') != SCHEMA:
        raise ValueError('Schéma de validation incompatible')
    modeles = etat.get('modeles', {})
    configuration = etat.get('hybride', {})
    hybride_fige = (instant(configuration.get('fige_utc'))
                    if configuration.get('version') == VERSION_HYBRIDE else None) or arrete
    admises, rejets = corpus(source, arrete)
    lignes = [r for rows, _ in admises.values() for r in rows]
    identifiant = hashlib.sha256(json.dumps({
        'schema': SCHEMA, 'exemples': [
            [r['course'], r['numero'], r['capture_utc'], r['verifie_utc'], r['y'],
             [numeric(r['features'].get(c)) for c in CHAMPS]] for r in lignes
        ],
    }, sort_keys=True).encode()).hexdigest()
    details = evaluer(source, admises, modeles, sortie, hybride_fige)
    mesures = bilan(details)
    decision = 'DONNEES_INSUFFISANTES'
    precedent = None
    if len(admises) >= MIN_COURSES and len(lignes) >= MIN_LIGNES:
        decision = 'VERSION_FIGEE_EN_VALIDATION'
        role = 'candidat' if 'reference' in modeles else 'reference'
        deja_entraine = any(item['donnees_sha256'] == identifiant for item in modeles.values())
        cohorte_ouverte = role in modeles and mesures['candidat_tous']['ml']['courses'] < TAILLE_COHORTE
        if not deja_entraine and not cohorte_ouverte:
            precedent = modeles.get(role)
            modeles[role] = entrainer(lignes, identifiant, sortie, role)
            decision = f'{role.upper()}_FIGE'
    hybride = bilan_hybride(details, hybride_fige)
    sauver(sortie / 'etat.json', {'schema': SCHEMA, 'modeles': modeles,
                                'hybride': {'version': VERSION_HYBRIDE, 'fige_utc': hybride['fige_utc']}})
    sauver(sortie / 'bilan.json', {
        'arrete_utc': arrete.isoformat(), 'revision_pmu_data': revision, 'decision': decision,
        'nature': 'REJEU_DE_CAPTURES_POSTERIEURES_AU_FIGEMENT',
        'corpus': {'courses': len(admises), 'observations': len(lignes),
                   'courses_statuts_finaux': sum(st for _, st in admises.values()), 'rejets': rejets},
        'cohorte_minimale': TAILLE_COHORTE, 'mesures': mesures, 'courses': details,
        'validation_hybride': hybride,
        'candidat_remplace': precedent,
    })
    if precedent:
        (sortie / precedent['fichier']).unlink()
    return decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--sortie', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    print(executer(args.source, args.sortie, args.revision))


if __name__ == '__main__':
    main()
