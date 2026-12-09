"""Audit en lecture seule des captures et des prévisions certifiées PMU."""
from collections import Counter, defaultdict
from functools import lru_cache
from statistics import median

from .cotes_v19 import cote_valide
from .echeances_production import PHASES, PHASES_LECTURE, STATUTS_PUBLIES, filtre_evaluation, identite_course, instant
from .statistiques_predictions import paired_interval, summary, top3_hybride
from .liaison_chevaux_v22 import nom_normalise
from .maturite_ml import CANDIDATE, CRITERIA, candidate_path, comparisons, coverage, prospective, thresholds
from .ml_v19 import ACTIVE_FEATURES, dataset, load, numeric
from .performance_prospective import prevision_publiee, selection_candidate_depart
from .profils_partants import SIGNAUX_PROFILS
from .rapprochement_reunions import depart_archive, podium_officiel
from .signaux_geny import FIELDS as GENY_FIELDS


def groupes(lignes):
    courses = defaultdict(list)
    for ligne in lignes:
        courses[ligne['course']].append(ligne)
    return dict(courses)


def audit_captures(cache, arrete):
    lignes, total = dataset(cache, arrete)
    qualifiees = [ligne for ligne in lignes if ligne['capture_qualifiante']]
    return {
        'fichiers': sum(1 for _ in (cache / 'ml/instantanes').glob('*.json')),
        'courses_admises_par_cycle': total, 'lignes_admises_par_cycle': len(lignes),
        'courses_qualifiantes': len(groupes(qualifiees)),
        'couverture_maturite': coverage(qualifiees),
        'variables': {field: {
            'renseignees': sum(numeric(row['features'].get(field)) is not None for row in qualifiees),
            'zeros': sum(numeric(row['features'].get(field)) == 0 for row in qualifiees),
        } for field in dict.fromkeys((*ACTIVE_FEATURES, *GENY_FIELDS))},
    }


def marche(cache, cle, observation, partants):
    """Rang de marché ex post, sur le même relevé complet et sans mélange de dates."""
    doc = load(cache / 'cotes' / f'{cle}.json', {})
    for releve in [*doc.get('releves', []), doc]:
        cotes = {}
        for row in releve.get('chevaux', []):
            n = row.get('numero')
            if n not in partants:
                continue
            valeur = cote_valide(row.get('cote'))
            rapport = instant(row.get('date_rapport_utc'))
            if (n in cotes or not valeur or instant(row.get('heure_utc')) != observation
                    or row.get('source') != 'PMU_API_PARTICIPANTS'
                    or (rapport and rapport > observation)):
                break
            cotes[n] = valeur
        else:
            if cotes.keys() == partants:
                return sorted(cotes, key=lambda n: (cotes[n], n))
    return []


def mesurer_selection(paires, methode):
    if not paires:
        return None
    hits = {r['course']: len(set(r[methode][:3]) & set(r['podium'])) for r in paires}
    return {**summary(hits), 'gagnant_dans_top3': sum(r['podium'][0] in r[methode][:3] for r in paires),
            'gagnant_en_tete': sum(r['podium'][0] == r[methode][0] for r in paires)}


def bilan_paires(paires, gauche='direct', droite='ml'):
    if not paires:
        return {'courses': 0}
    hits = lambda mode: {r['course']: len(set(r[mode][:3]) & set(r['podium'])) for r in paires}
    return {'courses': len(paires), gauche: mesurer_selection(paires, gauche),
            droite: mesurer_selection(paires, droite),
            'ecart_apparie': paired_interval(hits(droite), hits(gauche))}



def bilan_vincennes(paires, cohortes_ipr):
    vincennes = [p for p in paires if 'VINCENNES' in (p['hippodrome'] or '').upper()
                 and p['discipline'] == 'TROT_ATTELE']
    marche = [{**p, 'hybride_rejoue': top3_hybride(p['direct'], p['ml'])}
              for p in vincennes if p['marche']]
    depart = [p for p in vincennes if p['forme_depart']]
    cles = {p['course'] for p in vincennes}
    return {
        'paires_direct_ml': len(vincennes),
        'comparatif_marche': {
            'courses': len(marche),
            'hybride': 'REJEU_RANGS_EGAUX_SUR_VERSIONS_PUBLIEES',
            'methodes': {m: bilan_paires(marche, 'marche', m)
                         for m in ('direct', 'ml', 'hybride_rejoue')},
        },
        'forme_depart': bilan_paires(depart, 'direct', 'forme_depart'),
        'ipr': {version: bilan_paires([p for p in cohortes if p['course'] in cles], 'direct', 'ipr')
                for version, cohortes in cohortes_ipr.items()}
    }

def qualite_ml(ml, observation):
    rows = ml.get('entrees_modele') or []
    if not rows:
        return {}
    compte = Counter()
    ages = []
    for row in rows:
        fields = row.get('features', {})
        capture = instant(row.get('historique_extrait_utc'))
        if capture and capture <= observation and row.get('source_historique'):
            compte['historique_complet'] += bool(row.get('historique_complet'))
            compte['historique_partiel'] += not bool(row.get('historique_complet'))
            ages.append((observation - capture).total_seconds() / 86400)
        elif row.get('historique_ok'):
            compte['historique_sans_preuve_temporelle'] += 1
        for nom, cle in [('ferrure_courante', 'Ferrure sourcée'), ('tandem', 'Tandem cheval-driver')]:
            compte[nom] += all(numeric(fields.get(f)) is not None for f in CRITERIA[cle])
        compte['ferrure_historique'] += (numeric(fields.get('ferrures_historiques_comparees')) or 0) > 0
    return {'partants': len(rows), 'age_median_capture_geny_jours': median(ages) if ages else None,
            **{k: compte[k] for k in ('historique_complet', 'historique_partiel',
               'historique_sans_preuve_temporelle', 'ferrure_courante', 'ferrure_historique', 'tandem')}}


def relever_variables_modele(groupes_modeles, ml, course):
    """Compter les valeurs archivées parmi les seules variables déclarées par ce modèle."""
    champs = ml.get('variables_modele')
    entrees = ml.get('entrees_modele')
    empreinte = ml.get('empreinte_modele')
    if not empreinte or not champs or not entrees:
        return False
    cle = (empreinte, ml.get('features_schema'), tuple(champs))
    groupe = groupes_modeles.setdefault(cle, {'courses': 0, 'contextes': {}})
    groupe['courses'] += 1
    discipline = course.get('discipline') or 'INCONNUE'
    distance = course.get('distance_m') or 'INCONNUE'
    for row in entrees:
        features = row.get('features') or {}
        mode = {0: 'SANS_AUTOSTART', 1: 'AUTOSTART'}.get(numeric(features.get('depart_autostart')), 'INCONNU')
        contexte = groupe['contextes'].setdefault((discipline, distance, mode), {
            'partants': 0, 'variables': {champ: Counter() for champ in champs}})
        contexte['partants'] += 1
        for champ, compte in contexte['variables'].items():
            valeur = numeric(features.get(champ))
            compte['manquantes' if valeur is None else 'renseignees'] += 1
            if valeur == 0:
                compte['zeros'] += 1
    return True


def audit_publications(cache, arrete, *, detail=True):
    admissible = filtre_evaluation(cache)

    @lru_cache(maxsize=None)
    def programme(jour):
        doc = load(cache / 'sources_pmu' / f'programme_{jour}.json', {})
        return {c['code']: c for c in doc.get('inventaire_reunions', doc.get('programme', []))}

    @lru_cache(maxsize=None)
    def arrivee(cle, depart):
        doc = load(cache / 'arrivees' / f'{cle}.json', {})
        if f"{doc.get('date')}_{doc.get('course')}" != cle:
            return None
        return podium_officiel(cache, cle, depart, arrete)

    certs = defaultdict(dict)
    for path in sorted((cache / 'publications').glob('*.json')):
        certs['COURANT'][path.stem] = load(path)
    for path in sorted((cache / 'jalons').glob('*.json')):
        doc = load(path)
        for phase in PHASES_LECTURE:
            if phase in doc:
                certs[phase][path.stem] = doc[phase]

    ipr = {}
    for path in sorted((cache / 'ipr/jalons').glob('*.json')):
        cert = load(path)
        doc = cert['prevision']
        ipr.setdefault((f"{doc['date']}_{doc['course']}", cert['phase']), {})[doc['version']] = cert

    rapports = {}
    for phase, certificats in certs.items():
        paires, rejets = [], {}
        groupes_modeles, schemas_non_attestes = {}, 0
        for cle, cert in certificats.items():
            if not admissible(cle):
                rejets[cle] = 'HORS_PERIMETRE_P1_P2'
                continue
            reference = instant(cert.get('reference_utc'))
            if phase in PHASES and reference and not admissible(cle, reference - PHASES[phase]):
                rejets[cle] = 'SELECTION_NON_EXIGIBLE_AU_JALON'
                continue
            jour, code = cle.split('_', 1)
            course = programme(jour).get(code, {})
            versions = cert.get('versions', {})
            depart_cert = instant(cert.get('depart'))
            depart_pmu = instant(course.get('depart'))
            departs_versions = [instant(v.get('programme_pmu', {}).get('depart')) for v in versions.values()]
            depart = depart_pmu or depart_cert or next((d for d in departs_versions if d), None)
            derniers_departs = [d for d in (depart, depart_cert, *departs_versions) if d]
            podium = arrivee(cle, max(derniers_departs)) if derniers_departs else None
            if not podium:
                rejets[cle] = 'PODIUM_DEFINITIF_NON_PROUVE'
                continue
            try:
                if phase != 'COURANT' and cert.get('statut') not in STATUTS_PUBLIES:
                    raise ValueError('JALON_NON_PUBLIE')
                docs = {}
                identite = identite_course(course)
                for mode in ('direct', 'ml'):
                    preuve = versions.get(mode, {})
                    publication = instant(preuve.get('publication_utc'))
                    if not publication or instant(preuve.get('lecture_sheets_utc')) != publication:
                        raise ValueError('RELECTURE_SHEETS_NON_PROUVEE')
                    source = preuve.get('programme_pmu', {})
                    original = instant(source.get('depart')) if identite and source.get('identite') == identite else None
                    # Le certificat courant atteste aussi le départ associé aux deux empreintes.
                    if not original and phase == 'COURANT' and cert.get('course') == cle:
                        original = depart_cert
                    if not original and identite and not source:
                        original = depart_archive(cache, cle, mode, preuve, identite)
                    if phase != 'COURANT':
                        if reference and publication >= reference:
                            raise ValueError('JALON_PUBLIE_APRES_REFERENCE')
                    docs[mode], _ = prevision_publiee(cache, cle, mode, preuve, depart,
                                                       depart_programme=original)
                left, right = docs['direct'], docs['ml']
                observation = instant(left.get('donnees_observees_utc'))
                if (not observation or observation != instant(right.get('donnees_observees_utc'))
                        or observation > min(instant(d['calcul_utc']) for d in docs.values())):
                    raise ValueError('RELEVES_DIFFERENTS_OU_INCONNUS')
                entrainement = instant(right.get('entrainement_utc'))
                label = instant(right.get('dernier_label_entrainement_utc'))
                if not entrainement or not label or not label <= entrainement <= observation:
                    raise ValueError('CHRONOLOGIE_MODELE_NON_PROUVEE')
                rangs = {m: [int(h['numero']) for h in d['classement_complet']] for m, d in docs.items()}
                numeros = set(rangs['direct'])
                if (any(len(set(r)) != len(r) or r[:3] != [int(h['numero']) for h in docs[m]['top3']]
                        for m, r in rangs.items())):
                    raise ValueError('CLASSEMENT_INCOHERENT')
                if set(rangs['ml']) != numeros:
                    raise ValueError('LISTES_CLASSEES_DIFFERENTES')
                noms_direct = {int(h['numero']): nom_normalise(h.get('nom') or '')
                               for h in left['classement_complet']}
                noms_ml = {int(h['numero']): nom_normalise(h.get('nom') or '')
                           for h in right['classement_complet']}
                if noms_direct != noms_ml:
                    raise ValueError('IDENTITES_PARTANTS_DISCORDANTES')
                if not set(podium) <= numeros:
                    raise ValueError('PODIUM_HORS_LISTE_CLASSEE')
            except (KeyError, TypeError, ValueError) as exc:
                rejets[cle] = str(exc)
                continue
            marche_rangs = marche(cache, cle, observation, numeros) if detail else []
            if detail and not relever_variables_modele(groupes_modeles, right, course):
                schemas_non_attestes += 1
            noms = {m: {int(h['numero']): h.get('nom') for h in d['classement_complet']}
                    for m, d in docs.items()}
            paires.append({
                'course': cle, 'observation_utc': observation.isoformat(),
                'hippodrome': course.get('hippodrome'), 'discipline': course.get('discipline'),
                'podium': podium, **rangs, 'marche': marche_rangs,
                'forme_depart': selection_candidate_depart(left),
                'scores_direct': {int(h['numero']): numeric(h.get('score_direct'))
                                  for h in left['classement_complet']},
                'noms_direct': noms['direct'],
                'noms_podium': {n: noms['direct'][n] for n in podium},
                'noms_direct_ml_discordants': {n: [noms['direct'][n], noms['ml'][n]] for n in sorted(numeros)
                                              if nom_normalise(noms['direct'][n]) != nom_normalise(noms['ml'][n])},
                'outsiders_podium': [n for n in podium if n in marche_rangs[3:]] if marche_rangs else None,
                'qualite': qualite_ml(right, observation),
                'empreinte_modele': right.get('empreinte_modele'),
                'profils': {f: {
                    int(n): h[f] for n, h in (left.get('profils_partants') or {}).items()
                    if n.isdigit() and int(n) in numeros and isinstance(h.get(f), bool)
                    and instant(h.get('calcule_sur_releve_utc')) == observation
                } for f in SIGNAUX_PROFILS},
            })
        if not detail:
            rapports[phase] = {'bilan': bilan_paires(paires), 'paires': paires}
            continue
        segments = {}
        for critere in ('hippodrome', 'discipline', 'historique_complet',
                        'historique_partiel', 'ferrure_courante', 'ferrure_historique', 'tandem'):
            tranches = defaultdict(list)
            for paire in paires:
                if critere in paire:
                    label = paire[critere] or 'INCONNU'
                else:
                    qualite = paire['qualite']
                    n = qualite.get(critere)
                    label = ('INCONNU' if n is None else 'AUCUN' if not n else
                             'TOUS' if n == qualite['partants'] else 'PARTIEL')
                tranches[label].append(paire)
            segments[critere] = {k: bilan_paires(v) for k, v in tranches.items()}
        marche_complet = [p for p in paires if p['marche']]
        profils = {}
        for f in SIGNAUX_PROFILS:
            evalues = [(p, n, v) for p in paires for n, v in p['profils'][f].items()]
            positifs = [(p, n) for p, n, v in evalues if v]
            profils[f] = {'observations': len(evalues), 'positifs': len(positifs),
                          'positifs_podium': sum(n in p['podium'] for p, n in positifs)}
        cohortes_ipr = defaultdict(list)
        for p in paires:
            for version, cert in ipr.get((p['course'], phase), {}).items():
                doc = cert['prevision']
                obs, calcul, publication, depart = map(instant, (
                    doc.get('observation_utc'), doc.get('calcul_utc'), cert.get('publication_utc'), doc.get('depart')))
                top = doc.get('top3', [])
                if (all((obs, calcul, publication, depart)) and obs <= calcul <= publication < depart
                        and obs.isoformat() == p['observation_utc']
                        and set(map(int, doc['partants'])) == set(p['direct'])
                        and len(top) == len(set(top)) == 3 and set(top) <= set(p['direct'])):
                    cohortes_ipr[version].append({**p, 'ipr': top})
        rapports[phase] = {
            'certificats': len(certificats), 'bilan': bilan_paires(paires), 'segments': segments,
            'vincennes_attele': bilan_vincennes(paires, cohortes_ipr),
            'rejets': dict(Counter(rejets.values())), 'courses_rejetees': rejets,
            'couverture_inference_ml': {
                'courses_sans_schema_et_entrees_attestes': schemas_non_attestes,
                'modeles': [{
                    'empreinte': empreinte, 'schema': schema, 'variables_modele': champs,
                    'courses': groupe['courses'], 'contextes': [
                        {'discipline': discipline, 'distance_m': distance, 'mode': mode, **contexte}
                        for (discipline, distance, mode), contexte in groupe['contextes'].items()],
                } for (empreinte, schema, champs), groupe in groupes_modeles.items()],
            },
            'erreurs': {
                m: [{'course': p['course'],
                     'podium_manque': [n for n in p['podium'] if n not in p[m][:3]],
                     'selection_hors_podium': [n for n in p[m][:3] if n not in p['podium']],
                     'outsiders_podium': p['outsiders_podium'],
                     'qualite': p['qualite']} for p in paires]
                for m in ('direct', 'ml')
            },
            'marche': {m: bilan_paires(marche_complet, m, 'marche') for m in ('direct', 'ml')},
            'profils': profils, 'ipr': {v: {m: bilan_paires(c, m, 'ipr') for m in ('direct', 'ml')}
                                       for v, c in cohortes_ipr.items()},
            'paires': paires,
        }
    return rapports


def audit(cache, arrete, revision):
    candidat = load(cache / CANDIDATE, {})
    evaluations = comparisons(cache, candidat, arrete) if candidate_path(cache, candidat) else []
    def definitif(preuve):
        cle = preuve['course']
        cert = load(cache / 'ml/prospectif' / candidat['sha256'] / f'{cle}.json', {})
        depart = instant(cert.get('depart'))
        return depart and podium_officiel(cache, cle, depart, arrete)

    return {
        'revision_pmu_data': revision, 'arrete_utc': arrete.isoformat(),
        'seuils_maturite': thresholds(), 'captures': audit_captures(cache, arrete),
        'modele_actif': load(cache / 'ml/modele_experimental_actif.json', {}),
        'modele_promu_present': (cache / 'ml/modele.joblib').is_file(),
        'maturite_archivee': load(cache / 'ml/maturite.json', {}),
        'candidat_existant': {'sha256': candidat.get('sha256'), 'bilan_cycle': prospective(evaluations),
                              'bilan_podium_definitif': prospective([p for p in evaluations if definitif(p)])},
        'publications': audit_publications(cache, arrete),
    }
