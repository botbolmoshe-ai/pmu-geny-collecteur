"""Rejeu hors réseau d'une sortie PMU présente, non encore certifiée Geny."""
from datetime import datetime, date, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pmu_geny.historiques_incrementaux import prochaine_tache
from pmu_geny.referentiel_chevaux import palmares_documente, sorties_pmu_complementaires
from pmu_geny.sorties_pmu import ATTENTE, ATTENTE_LEGACY, ECART

UTC = timezone.utc
NOW = datetime(2026, 12, 25, 14, 30, tzinfo=UTC)
CAPTURE = datetime(2026, 12, 5, 7, 7, tzinfo=UTC)


class TestRapprochementPMU(unittest.TestCase):
    def test_archive_pmu_attend_publication_sans_nouvelle_requete_geny(self):
        horse = {
            'nom': 'KISS YOU PIYA', 'id': '2779065', 'engagement': '2026-12-25_R1C8',
            'depart_a_venir_utc': '2026-12-25T16:02:00+00:00',
            'historique_complet_au_utc': CAPTURE.isoformat(),
            'derniere_course_officielle_utc': '2026-12-06T14:40:00+00:00',
            'derniere_performance_date': '2026-11-24', 'vu_utc': NOW.isoformat(),
            'motif_actualisation': 'PUBLICATION_GENY_EN_ATTENTE', 'sync': 'OK',
            'geny': {'id': '2779065'}, 'preparation_pmu_ok': True,
        }
        state = {'chevaux': {'2779065': horse}, 'passage_utc': NOW.isoformat(),
                 'politique_collecte': 'PROCHAINS_DEPARTS_SEULEMENT'}
        assert prochaine_tache(state, NOW, {}, phase='acquisition') == ('2779065', 'COLLECTE')
        horse['publication_pmu_archivee'] = 'PMU|2026-12-06_R11C7|KISS YOU PIYA-FORTUNA PIYA-LOVE YOU'
        assert prochaine_tache(state, NOW, {}, phase='acquisition') == (None, 'TERMINE')
        horse['motif_actualisation'] = 'ECART_SORTIE_PMU_GENY'
        assert prochaine_tache(state, NOW, {}, phase='acquisition') == ('2779065', 'COLLECTE')



    def test_palmares_ajoute_sortie_pmu_sans_fausse_confirmation_geny(self):
        officielle = {
            'cheval': 'KISS YOU PIYA', 'date_course_historique': '2026-12-06',
            'hippodrome': 'HIPPODROME DE VIRE', 'discipline': 'Attelé', 'distance_m': 2825,
            'classement': 2, 'cle_sortie_pmu': 'PMU|2026-12-06_R11C7|KISS YOU PIYA-FORTUNA PIYA-LOVE YOU',
            'source_sortie_pmu': 'https://online.turfinfo.api.pmu.fr/rest/client/1/programme/06122026/R11/C7/participants',
            'sortie_pmu_verifiee_utc': '2026-12-06T16:17:09+00:00',
            'statut_verification': ATTENTE,
        }
        complement = sorties_pmu_complementaires([officielle], 'Kiss You Piya', [], NOW)
        assert len(complement) == 1
        assert complement[0]['statut_verification'] == ATTENTE
        assert palmares_documente(complement, date(2026, 12, 25), 2)[:3] == (1, 1, 1)
        for variante in (
            {'statut_verification': ECART}, {'motif_verification_sortie': 'CLASSEMENT'},
            {'cheval': 'Autre cheval'}, {'source_sortie_pmu': 'https://exemple.fr/'},
            {'sortie_pmu_verifiee_utc': '2026-12-26T14:00:00+00:00'},
            {'date_course_historique': '2026-12-26'},
        ):
            assert not sorties_pmu_complementaires([{**officielle, **variante}], 'Kiss You Piya', [], NOW)



    def test_sortie_pmu_relue_certifiee_sans_geny(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        from pmu_geny.historiques_incrementaux import ecrire
        from pmu_geny.reconciliation_historiques import ReconciliationHistoriques

        code = '2026-12-06_R11C7'
        cle = f'PMU|{code}|KISS YOU PIYA-FORTUNA PIYA-LOVE YOU'
        source = 'https://online.turfinfo.api.pmu.fr/rest/client/1/programme/06122026/R11/C7/participants'
        stamp = '2026-12-06T16:17:09+00:00'
        ecrire(tmp_path / 'sorties_pmu' / f'{code}.json', {
            'course': code, 'date': '2026-12-06', 'hippodrome': 'HIPPODROME DE VIRE',
            'discipline': 'TROT_ATTELE', 'depart': '2026-12-06T14:40:00+00:00', 'source': source,
            'sorties': [{'cle': cle, 'id_pmu': cle.split('|')[-1], 'id_geny': '2779065',
                        'nom': 'KISS YOU PIYA', 'numero': 12, 'rang': 2, 'distance_m': 2825,
                        'verifie_utc': stamp}],
        })
        row = {'cle_performance': cle, 'cle_sortie_pmu': cle, 'id_cheval_pmu': cle.split('|')[-1],
               'identifiant_cheval': '2779065', 'cheval': 'Kiss You Piya',
               'date_course_historique': '2026-12-06', 'hippodrome': 'Vire',
               'discipline': 'Attelé', 'distance_m': 2825, 'classement': 2,
               'statut_verification': ATTENTE, 'source_sortie_pmu': source}
        moteur = ReconciliationHistoriques.__new__(ReconciliationHistoriques)
        moteur.cache, moteur.now, moteur._archives_pmu = tmp_path, NOW, {}
        assert moteur.sortie_pmu_attestee(row)
        for variante in ({'classement': 3}, {'identifiant_cheval': '99999'}, {'distance_m': 2850},
                         {'source_sortie_pmu': 'https://exemple.fr/'}, {'id_cheval_pmu': 'autre'}):
            assert not moteur.sortie_pmu_attestee({**row, **variante})

    def test_complement_anterieur_absent_et_deduplication(self):
        ligne = {
            'cheval': 'KISS YOU PIYA', 'date_course_historique': '2026-11-20',
            'hippodrome': 'Vire', 'discipline': 'Attelé', 'distance_m': 2825,
            'classement': 2, 'cle_sortie_pmu': 'PMU|2026-11-20_R1C1|id',
            'source_sortie_pmu': 'https://online.turfinfo.api.pmu.fr/test',
            'sortie_pmu_verifiee_utc': '2026-11-20T16:17:09+00:00',
            'statut_verification': ATTENTE,
        }
        assert len(sorties_pmu_complementaires([ligne], 'Kiss You Piya', [], NOW)) == 1
        assert len(sorties_pmu_complementaires([{**ligne, 'statut_verification': ATTENTE_LEGACY}],
                                               'Kiss You Piya', [], NOW)) == 1
        assert not sorties_pmu_complementaires([ligne], 'Kiss You Piya',
                                               [{'date': '2026-11-20'}], NOW)
        assert not sorties_pmu_complementaires([ligne, {**ligne, 'cle_sortie_pmu': 'autre'}],
                                               'Kiss You Piya', [], NOW)

    def test_historique_cloture_sur_sortie_officielle_anterieure_et_rapprochement(self):
        from collections import defaultdict
        from types import SimpleNamespace
        from unittest.mock import patch
        from pmu_geny.historiques_incrementaux import ecrire
        from pmu_geny.reconciliation_historiques import ReconciliationHistoriques
        from pmu_geny.controle_sync_sheets import cle_sportive

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache = Path(tmp.name)
        ident = '2779065'
        pmu = {'identifiant_cheval': ident, 'date_course_historique': '2026-11-20',
               'hippodrome': 'Vire', 'discipline': 'Attelé', 'distance_m': 2825, 'classement': 2}
        geny = {'date': '2026-11-20', 'hippodrome': 'Vire', 'discipline': 'Attelé',
                'distance_m': 2825, 'classement': 2, 'chrono': "1'15''0"}
        extra = {**pmu, 'date_course_historique': '2026-11-10'}
        ecrire(cache / 'historiques' / ident / 'historique_geny.json', {
            'nom': 'KISS YOU PIYA', 'identifiant_cheval': ident,
            'source_url': 'https://www.geny.com/cheval/2779065-kiss-you-piya',
            'extrait_utc': CAPTURE.isoformat(), 'statut': 'COMPLET',
            'nombre_annonce_geny': 1, 'nombre_extrait': 1, 'performances': [geny],
        })
        moteur = ReconciliationHistoriques.__new__(ReconciliationHistoriques)
        moteur.cache, moteur.now, moteur.journal = cache, NOW, {}
        moteur.index = SimpleNamespace(noms_par_id={ident: {'KISSYOUPIYA'}})
        moteur.publications = defaultdict(set)
        moteur.sorties_pmu_confirmees = defaultdict(list)
        moteur.sorties_pmu_officielles = {ident: {cle_sportive(pmu), cle_sportive(extra)}}
        with patch('pmu_geny.reconciliation_historiques.classifier', return_value=('COMPLET', [])):
            statut, nombre, _, raison = moteur.historique(ident)
        assert statut == 'HISTO_OK_NOM_ID'
        assert nombre == 2
        assert 'via PMU' in raison
