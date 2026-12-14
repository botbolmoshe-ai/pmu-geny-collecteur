"""Incidents de préparation et preuve du réessai, projetés depuis le cache."""
from datetime import timedelta

from dashboard.trot_analytics.dates import PARIS
from .echeances_production import instant, lire

ONGLET = 'Incidents préparation'
ENTETES = ('Dernier constat (Paris)', 'Workflow', 'Course / date', 'Étape', 'Cheval',
           'Motif', 'État', 'Traitement', 'Prochain essai (Paris)')


def observer(incidents, course, etape, motif, now):
    cle = f'{course}|{etape}'
    if motif:
        incidents[cle] = {'utc': now.isoformat(), 'course': course, 'etape': etape,
                          'motif': str(motif), 'etat': 'À reprendre'}
    elif cle in incidents and incidents[cle]['etat'] != 'Résolu':
        incidents[cle].update(utc=now.isoformat(), etat='Résolu')


def lignes(cache, now):
    def paris(stamp):
        return stamp.astimezone(PARIS).strftime('%d/%m/%Y %H:%M') if stamp else ''

    result = []
    debut = now.astimezone(PARIS).date() - timedelta(days=7)
    for path in (cache/'orchestration').glob('????-??-??.json'):
        if path.stem < debut.isoformat():
            continue
        for incident in lire(path).get('incidents_preparation', {}).values():
            if incident.get('etape') == 'Météo':
                continue
            stamp = instant(incident.get('utc'))
            if stamp:
                etat = incident['etat']
                action = 'Contrôle réussi au réessai' if etat == 'Résolu' else 'Suite du cycle · réessai automatique'
                result.append((stamp, 'W01', incident['course'], incident['etape'], '',
                               incident['motif'], etat, action, ''))
    file = lire(cache/'collecte_incrementale/etat.json')
    for cheval in file.get('chevaux', {}).values():
        echec = cheval.get('dernier_echec_collecte') or {}
        stamp = instant(echec.get('utc'))
        if stamp is None or stamp.astimezone(PARIS).date() < debut:
            continue
        reprise = instant(cheval.get('prochain_essai_utc'))
        capture = instant(cheval.get('historique_complet_au_utc'))
        resolu = bool(capture and capture > stamp)
        result.append((stamp, 'W02', cheval.get('engagement', ''), 'Historique Geny',
                       cheval.get('nom', ''), echec.get('erreur') or echec.get('statut', ''),
                       'Résolu' if resolu else 'À reprendre',
                       'Nouvelle capture attestée' if resolu else 'Tâche suivante éligible · réessai selon la file',
                       paris(reprise) if not resolu else ''))
    nuit = lire(cache/'rattrapage_historiques/etat.json').get('dernier_controle_nocturne') or {}
    stamp = instant(nuit.get('utc'))
    if stamp and (nuit.get('refus_geny_observe') or nuit.get('alerte_emise')):
        reprise = instant(nuit.get('prochain_acces_geny_utc'))
        result.append((stamp, 'W03', nuit.get('nuit', ''), 'Rattrapage Geny', '',
                       nuit.get('motif', ''), 'À reprendre', 'Reprise au prochain créneau autorisé', paris(reprise)))
    return [list(ENTETES), *[[paris(stamp), *cols] for stamp, *cols in sorted(result, reverse=True)]]
