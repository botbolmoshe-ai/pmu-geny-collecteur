"""Suivi durable d'un passage de collecte sur tous les chevaux d'un hippodrome."""
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
import re

from .liaison_chevaux_v22 import nom_normalise

PUBLICATIONS_A_REPRENDRE = frozenset({'A_PUBLIER', 'PUBLICATION_A_REPRENDRE', 'PUBLICATION_NON_PROUVEE'})


MOTIFS_REPRENABLES = frozenset({
    'BUDGET_TEMPS_ATTEINT', 'ECHEANCE_PMU_PRIORITAIRE',
    'CADENCE_GENY_DIFFEREE', 'PUBLICATION_DIFFEREE', 'COOLDOWN',
})


def date_reprise(suivi, now):
    if suivi['motif_fin_passage'] == 'COOLDOWN':
        return suivi.get('prochain_acces_geny_utc')
    if suivi['motif_fin_passage'] in MOTIFS_REPRENABLES:
        return (now + timedelta(minutes=15)).isoformat()
    return None


def prochain_recensement(cache, now):
    from .historiques_incrementaux import instant, lire

    eligibles = []
    for path in (cache/'collecte_incrementale/recensements').glob('*.json'):
        suivi = lire(path)
        motif = suivi.get('motif_fin_passage')
        if motif and motif not in MOTIFS_REPRENABLES:
            continue
        if not any(ligne['statut'] in PUBLICATIONS_A_REPRENDRE | {'A_EXAMINER'}
                   for ligne in suivi.get('chevaux', {}).values()):
            continue
        # Pour un checkpoint antérieur ou un passage interrompu, repartir de sa dernière preuve.
        due = instant(suivi.get('reprise_utc')) or instant(suivi.get('controle_utc'))
        if due and due <= now:
            eligibles.append((due, path.name, suivi))
    if eligibles:
        return min(eligibles)[2]
    return {}


def ouvrir(cache, jour, hippodrome):
    from .echeances_production import course_annulee
    from .historiques_incrementaux import lire

    if date.fromisoformat(jour).isoformat() != jour:
        raise ValueError('Date des courses attendue au format AAAA-MM-JJ')
    lieu = nom_normalise(hippodrome)
    if not lieu:
        raise ValueError('Hippodrome obligatoire')
    from .selection_metier_v20_4 import hippodrome_exclu
    if hippodrome_exclu(hippodrome):
        raise ValueError('Hippodrome exclu du périmètre')
    archive = lire(cache/'sources_pmu'/f'programme_{jour}.json')
    # Le programme actif peut perdre des courses après leur départ.
    selection = {c['code']: c for c in archive.get('programme', [])}
    reunions = {code.split('C', 1)[0] for code in selection}
    for course in archive.get('inventaire_reunions', archive.get('courses_jalons', [])):
        code = course['code']
        if (course.get('top3_attendu') is True
                or (code.split('C', 1)[0] in reunions and course.get('nombre_declares')
                    and course.get('discipline', '').startswith('TROT_'))):
            selection[code] = course
        if course_annulee(course):
            selection.pop(course['code'], None)
    programme = selection.values()
    lieux = {nom_normalise(c['hippodrome']) for c in programme if lieu in nom_normalise(c['hippodrome'])}
    if len(lieux) != 1:
        raise ValueError(f'Hippodrome absent ou ambigu dans le programme PMU du {jour}')
    lieu, = lieux
    courses = {c['code']: c for c in programme if nom_normalise(c['hippodrome']) == lieu}
    path = Path('collecte_incrementale/recensements') / f"{jour}_{re.sub(r'[^A-Z0-9]+', '_', lieu)}.json"
    ancien = lire(cache/path)
    suivi = {'date_courses': jour, 'hippodrome': lieu, 'courses': sorted(courses), 'chevaux': {}}
    for code, course in courses.items():
        engagement = f'{jour}_{code}'
        doc = lire(cache/'partants_actuels'/f'{engagement}.json')
        partants = doc.get('chevaux', {})
        if not partants or len(partants) < (course.get('nombre_declares') or 0):
            raise ValueError(f'Liste officielle absente ou incomplète pour {engagement}')
        for numero, cheval in partants.items():
            cle = f'{engagement}_{numero}'
            precedent = ancien.get('chevaux', {}).get(cle, {})
            nom = cheval.get('nom', '')
            ligne = precedent.copy() if precedent.get('nom') == nom else {'statut': 'A_EXAMINER'}
            if cheval.get('statut_np') == 'NON_PARTANT':
                ligne['statut'] = 'NON_PARTANT'
            elif ligne['statut'] == 'NON_PARTANT':
                ligne['statut'] = 'A_EXAMINER'
            suivi['chevaux'][cle] = {**ligne, 'nom': nom, 'course': code, 'numero': numero}
    return path, suivi


def tache(suivi, state, associations, pause, syncs, now, *, differer=()):
    """N'utiliser que le périmètre demandé, y compris pour les reprises Sheets."""
    from .historiques_incrementaux import historique_interrogeable, instant

    chevaux = state['chevaux']
    publication_differee = False
    for contexte, ligne in suivi['chevaux'].items():
        if ligne['statut'] not in PUBLICATIONS_A_REPRENDRE:
            continue
        cle = associations.get(contexte)
        if cle not in chevaux:
            ligne.update(statut='PUBLICATION_A_REPRENDRE', motif='IDENTITE_NON_RECONCILIEE')
            continue
        reprise = instant(chevaux[cle].get('prochaine_sync_utc'))
        if cle not in syncs and cle not in differer and (not reprise or reprise <= now):
            return cle, 'SYNC'
        publication_differee = True
    for contexte, ligne in suivi['chevaux'].items():
        if ligne['statut'] != 'A_EXAMINER':
            continue
        cle = associations.get(contexte)
        cheval = chevaux.get(cle) or {}
        if not (cheval.get('geny') or cheval.get('course_url') or cheval.get('recherche_geny_par_nom')):
            ligne['statut'] = 'IDENTITE_NON_RESOLUE'
            continue
        if not historique_interrogeable(cheval, now):
            ligne.update(statut='A_PUBLIER', capture_reutilisee=True)
            reprise = instant(cheval.get('prochaine_sync_utc'))
            if cle not in syncs and cle not in differer and (not reprise or reprise <= now):
                return cle, 'SYNC'
            publication_differee = True
            continue
        if not pause:
            return cle, 'COLLECTE'
    if publication_differee:
        return None, 'PUBLICATION_DIFFEREE'
    if any(ligne['statut'] == 'A_EXAMINER' for ligne in suivi['chevaux'].values()):
        return None, 'COOLDOWN'
    return None, 'RECENSEMENT_TERMINE'


def lignes_associees(suivi, associations, key, *statuts):
    return [ligne for contexte, ligne in suivi['chevaux'].items()
            if associations.get(contexte) == key and ligne['statut'] in statuts]


def bilan(suivi):
    chevaux = suivi['chevaux'].values()
    statuts = dict(Counter(ligne['statut'] for ligne in chevaux))
    return {'courses': len(suivi['courses']), 'chevaux': len(chevaux),
            'examines': len(chevaux) - statuts.get('A_EXAMINER', 0),
            'tentatives': sum('tentative_utc' in ligne for ligne in chevaux),
            'statuts': statuts}


def captures_a_rejouer(archive, chemin_suivi, suivi, state, associations):
    """Relire uniquement les captures complètes archivées du même passage."""
    from .historiques_incrementaux import instant, lire
    from .liaison_chevaux_v22 import nom_geny_concordant
    from .rattrapage_historiques import url_cheval

    precedent = lire(archive/'cache_pmu'/chemin_suivi)
    controle = instant(precedent.get('controle_utc'))
    if not controle:
        raise ValueError('ARCHIVE_RECENSEMENT_NON_CONCORDANTE')
    par_id = {}
    for path in sorted((archive/'resultats/incremental').glob('*/*/resultat.json')):
        rapport = lire(path)
        geny = rapport.get('geny') or {}
        ident = str(geny.get('id') or '')
        if (rapport.get('complet') and rapport.get('identite_verifiee')
                and re.fullmatch(r'\d{4,15}', ident) and url_cheval(geny.get('url_geny'), ident)):
            dossier = path.parent/ident
            stamp = instant(lire(dossier/'historique_geny.json').get('extrait_utc'))
            if stamp and stamp <= controle:
                par_id.setdefault(ident, []).append((stamp, {**rapport, 'dossier': str(dossier)}))
    resultats = {}
    for contexte, ligne in suivi['chevaux'].items():
        cle = associations.get(contexte)
        ref = precedent.get('chevaux', {}).get(contexte, {})
        ident = ligne.get('id_geny')
        debut = instant(ligne.get('tentative_utc'))
        confirmation = (ligne['statut'] == ref.get('statut') == 'ECHEC_COLLECTE'
                        and not ligne.get('revalidation_utc') and cle in state['chevaux']
                        and ident == state['chevaux'][cle].get('id') == ref.get('id_geny')
                        and debut and ligne.get('tentative_utc') == ref.get('tentative_utc'))
        if not confirmation:
            continue
        anciens = state['chevaux'][cle].get('dernier_echec_collecte') or {}
        if anciens.get('erreur') != 'REGRESSION_HISTORIQUE_A_CONTROLER':
            continue
        valide = [rapport for stamp, rapport in par_id.get(ident, []) if debut <= stamp
                  and nom_geny_concordant(ligne['nom'], rapport['geny'])]
        if len(valide) == 1:
            resultats[cle] = valide[0]
    return resultats
