"""Réconcilier les preuves métier sur la clé PMU historique date_RnCn."""
from functools import lru_cache
from pathlib import Path
import re

from .echeances_production import PHASES, STATUTS_PUBLIES, course_annulee, course_ouverte, echeances_en_fenetre, instant, inventaire_pmu, jalons_du_jour, lire, reunions_du_jour, selection_predictive, statut_selection
from .rapprochement_reunions import DELAI, rapprochement_termine


def perimetre_du_jour(cache, day, now):
    cache = Path(cache)
    programme = lire(cache/'sources_pmu'/f'programme_{day}.json')
    acquisition = instant(programme.get('date_controle_utc'))
    inventaire = inventaire_pmu(programme)
    retenues = selection_predictive(programme)
    orchestration = lire(cache/'orchestration'/f'{day}.json').get('courses', {})
    courses = {c['code']: c for c in inventaire}
    reunions = {r['reunion']: r for r in reunions_du_jour(cache, day, programme=programme, inventaire=inventaire)}

    reference, _, _ = jalons_du_jour(cache, day, list(reunions.values()))

    @lru_cache(maxsize=None)
    def preuve_rapprochement(key):
        return lire(cache/'rapprochements'/f'{key}.json')

    def horodatage(valeur, avant=None):
        stamp = instant(valeur)
        return stamp if stamp and stamp <= now and (avant is None or stamp < avant) else None

    for code in sorted(courses.keys() | orchestration.keys()):
        match = re.fullmatch(r'(R[1-9]\d*)C[1-9]\d*', code)
        if not match:
            continue
        key = f'{day}_{code}'
        reunion_key = f'{day}_{match[1]}'
        reunion = reunions.get(reunion_key, {})
        course = courses.get(code, {})
        depart = instant(course.get('depart'))
        last = reunion.get('dernier_depart')
        attendue = bool(reunion and code in retenues and not course_annulee(course))
        profil = lire(cache/'partants_actuels'/f'{key}.json')
        preparation = horodatage(profil.get('capture_utc'), depart) if profil.get('chevaux') else None
        phases = lire(cache/'jalons'/f'{key}.json')
        rapprochement = preuve_rapprochement(reunion_key)
        publication = lire(cache/'publications'/f'{key}.json')
        stamps = [horodatage(phase.get('publication_utc'), depart)
                  for phase in (publication, *phases.values())
                  if {'direct', 'ml'}.issubset(phase.get('versions', {}))]
        # La publication hors jalon porte l'heure dans chaque preuve de méthode.
        versions = publication.get('versions', {})
        if {'direct', 'ml'}.issubset(versions):
            preuves = [horodatage(v.get('lecture_sheets_utc'), depart) for v in versions.values()]
            if all(preuves):
                stamps.append(max(preuves))
        dates_publication = [stamp for stamp in stamps if stamp]
        figes = {phase: stamp for phase, cert in phases.items()
                 if cert.get('statut') in STATUTS_PUBLIES
                 and (stamp := horodatage(cert.get('publication_utc'), depart))}
        if not preparation:
            captures = [horodatage(version.get('capture_partants_utc'), depart)
                        for cert in (*phases.values(), publication)
                        for version in cert.get('versions', {}).values()]
            preparation = max((stamp for stamp in captures if stamp), default=None)
        row = rapprochement.get('courses', {}).get(code, {})
        relu = horodatage(rapprochement.get('publication_sheets_utc'))
        scores = row.get('scores', {})
        evalue = next((phase for phase in ('H2', 'H3', 'H1')
                       if relu and all(f'{phase}_{method}' in scores for method in ('direct', 'ml'))), '')
        motifs = []
        if code not in courses:
            motifs.append('ABSENT_DU_PROGRAMME_COURANT')
        elif not attendue:
            motifs.append('COURSE_ANNULEE' if course_annulee(course)
                          else 'HORS_PERIMETRE_JALONS')
        if reunion and not reunion['coherente']:
            motifs.append('PROGRAMME_REUNION_INCOHERENT')
        if attendue and not preparation:
            motifs.append('PARTANTS_AVANT_DEPART_NON_PROUVES')
        if attendue and not dates_publication:
            motifs.append('PUBLICATION_DIRECT_ML_NON_PROUVEE')
        if attendue and depart and now >= depart and statut_selection(programme, code, depart) != 'EXIGIBLE':
            motifs.append('ELIGIBILITE_ATTESTEE_APRES_DEPART')
        exigibles = set()
        if attendue and reference:
            for phase, deadline in echeances_en_fenetre(reference).items():
                statut = statut_selection(programme, code, deadline)
                if statut != 'EXIGIBLE':
                    motifs.append(f'{phase}_{statut}')
                    continue
                exigibles.add(phase)
                if phase not in figes and now >= deadline:
                    ouvert = course_ouverte(cache, day, course, now)
                    motifs.append(f"{phase}_{'REPRISE_AVANT_DEPART' if ouvert else 'DEPART_PASSE'}")
        if attendue and last and last + DELAI <= now and not rapprochement_termine(reunion_key, rapprochement, reunion['courses']):
            motifs.append('RAPPROCHEMENT_A_REPRENDRE')
        elif attendue and relu and not evalue:
            motifs.append('AUCUNE_PAIRE_FIGEE_EVALUEE')
        yield {
            'cle': key, 'course': course, 'capture': horodatage(acquisition),
            'decouverte': code in courses, 'retenue': code in retenues, 'attendue': attendue,
            'preparation': preparation, 'publication': max(dates_publication, default=None),
            'figees': figes, 'jalons_exigibles': exigibles, 'resultat_relu': relu if row else None, 'evaluation': evalue if attendue else '',
            'motifs': motifs,
        }
