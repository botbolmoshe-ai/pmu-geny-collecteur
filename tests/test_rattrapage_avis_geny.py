from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pmu_geny import avis_geny as avis
from pmu_geny import publier_avis_geny as sheets
from pmu_geny import rattrapage_avis_geny as back
from pmu_geny.echeances_production import sauver

JOUR = '2026-12-04'
ENGAGEMENT = JOUR + '_R1C1'
CLE = JOUR + '|VINCENNES|R1C1'
NOW = datetime(2026, 12, 5, 18, tzinfo=timezone.utc)
PARTANT = {'nom': 'Cheval Exemple', 'statut_np': 'PARTANT', 'id_pmu': 'pmu8'}
COURSE = {'code': 'R1C1', 'priorite_metier': 'P2', 'hippodrome': 'Vincennes',
          'depart': '2026-12-04T17:23:00+00:00'}


def colonnes(*lignes):
    return {colonne: [[ligne[i]] for ligne in lignes] for i, colonne in enumerate(sheets.COLONNES)}


class RattrapageAvisTests(unittest.TestCase):
    def setUp(self):
        dossier = self.enterContext(tempfile.TemporaryDirectory())
        self.cache = Path(dossier)
        sauver(self.cache / 'sources_pmu' / f'programme_{JOUR}.json',
               {'programme': [COURSE, dict(COURSE, code='R1C2', priorite_metier=None)]})
        sauver(self.cache / 'partants_actuels' / f'{ENGAGEMENT}.json', {'chevaux': {
            '8': PARTANT, '9': dict(PARTANT, statut_np='NON_PARTANT'), '10': PARTANT,
        }})

    def test_inventaire_croise_selection_partant_et_lignes_uniques(self):
        cibles, motifs = back.inventaire(self.cache, colonnes(
            (CLE, '8', PARTANT['nom'], '', ''), (CLE, '9', PARTANT['nom'], '', ''),
            (CLE, '10', 'Autre', '', ''), (CLE.replace('C1', 'C2'), '8', PARTANT['nom'], '', ''),
            (CLE, '11', PARTANT['nom'], '', ''), (CLE, '11', PARTANT['nom'], '', ''),
        ))
        self.assertEqual(list(cibles), [(ENGAGEMENT, '8')])
        self.assertEqual(motifs[JOUR], {'NON_PARTANT': 1, 'PARTANT_NON_CONCORDANT': 1,
                                       'HORS_SELECTION_OU_PROGRAMME_ABSENT': 1, 'LIGNE_AMBIGUE': 2})

    def test_observation_post_course_isolee_et_publication_idempotente(self):
        valeurs = dict(zip(avis.COLONNES, ('Favori', 'Apte à ce parcours.')))
        rapport = {'identite_verifiee': True, 'geny': {'id': '12345', 'nom': PARTANT['nom']},
                   'dossier': str(self.cache), 'fin_utc': NOW.isoformat(),
                   'url_fiche': 'https://www.geny.com/cheval/12345/course/4321'}
        cible = PARTANT | {'engagement': ENGAGEMENT, 'numero': '8'}
        with patch.object(back.inc, 'course_geny_connue', return_value='GENY-4321'), \
             patch.object(avis, 'extraire_fiche_structuree', return_value=valeurs):
            self.assertFalse(avis.capturer(self.cache, cible, rapport, html=''))
            self.assertTrue(avis.capturer(self.cache, cible, rapport, html='', retrospectif=True))
            self.assertFalse(avis.capturer(self.cache, cible, rapport, html='', retrospectif=True))
        self.assertFalse((self.cache / avis.DOSSIER).exists())
        self.assertEqual(avis.champs_sheet(self.cache, ENGAGEMENT, '8', PARTANT,
                                          datetime.fromisoformat(COURSE['depart']), NOW), {})
        contenu = colonnes((CLE, '8', PARTANT['nom'], 'Opposant', '—'))
        cibles, _ = back.inventaire(self.cache, contenu)
        _, lignes, besoins = back.bilan(self.cache, cibles, {}, NOW)
        self.assertFalse(besoins)
        positions = dict(zip(sheets.COLONNES, ('A', 'N', 'O', 'Q', 'R')))
        self.assertEqual(sheets.planifier(positions, contenu, lignes, complement=True),
                         [{'range': "'Courses & Prévisions'!R2", 'values': [['Apte à ce parcours.']]}])
        contenu[sheets.AVIS] = [['Apte à ce parcours.']]
        self.assertEqual(sheets.planifier(positions, contenu, lignes, complement=True), [])

    def test_absence_source_distincte_d_un_refus(self):
        source = 'https://www.geny.com/cheval/12345'
        avis.enregistrer(self.cache, ENGAGEMENT, '8', PARTANT, {}, source, NOW,
                         structure=True, dossier=avis.DOSSIER_RETROSPECTIF)
        cibles, _ = back.inventaire(self.cache, colonnes((CLE, '8', PARTANT['nom'], '', '')))
        stats, lignes, besoins = back.bilan(self.cache, cibles, {ENGAGEMENT + '_8': {'resultat': 'REFUS_429'}}, NOW)
        self.assertEqual(stats[JOUR]['commentaire_absent_source'], 1)
        self.assertFalse(lignes)
        self.assertFalse(besoins)

    def test_absence_avant_depart_n_est_pas_definitive_et_archive_pmu_est_admise(self):
        (self.cache / 'partants_actuels' / f'{ENGAGEMENT}.json').unlink()
        sauver(self.cache / 'rattrapage_historiques' / 'partants_retrouves' / f'{ENGAGEMENT}.json',
               {'source': 'PMU_API_PARTICIPANTS', 'chevaux': {'8': PARTANT}})
        cibles, _ = back.inventaire(self.cache, colonnes((CLE, '8', PARTANT['nom'], '', '')))
        depart = datetime.fromisoformat(COURSE['depart'])
        avis.enregistrer(self.cache, ENGAGEMENT, '8', PARTANT, {}, 'https://www.geny.com/cheval/12345',
                         depart - timedelta(minutes=5), structure=True)
        stats, _, besoins = back.bilan(self.cache, cibles, {}, depart - timedelta(minutes=1))
        self.assertEqual(stats[JOUR]['commentaire_non_publie_a_la_lecture'], 1)
        self.assertFalse(besoins)
        _, _, besoins = back.bilan(self.cache, cibles, {}, depart + timedelta(minutes=1))
        self.assertEqual(besoins[ENGAGEMENT, '8'], list(avis.COLONNES))

    def test_w03_lance_les_avis_apres_la_fin_des_historiques(self):
        from pmu_geny import rattrapage_historiques as histo

        sauver(self.cache / histo.QUEUE, {'statut': 'TERMINE'})
        args = ['W03', '--cache', str(self.cache), '--nocturne', '--dedie', '--publier', '--avis-registre']
        with patch('sys.argv', args), patch.dict('os.environ', {
                'GOOGLE_SHEETS_ID': 'sheet', 'GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON': '{}',
        }), patch.object(histo.inc, 'nuit_collecte', return_value=True), \
             patch('pmu_geny.echeances_production.motif_pause_collecte_nocturne', return_value=None), \
             patch('pmu_geny.preparation_prochaines.autoriser_fond', return_value=None), \
             patch('pmu_geny.moteur_sheets.SynchroniseurSheets', return_value=Mock()), \
             patch.object(back, 'passage') as passage, patch.object(histo.inc, 'run') as collecte:
            histo.main()
        passage.assert_called_once()
        collecte.assert_not_called()


if __name__ == '__main__':
    unittest.main()
