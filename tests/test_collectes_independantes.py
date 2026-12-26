"""Contrats des trois collectes, hors réseau, hors registre."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pmu_geny import avis_futurs as avis, geny_public as gp, historiques_incrementaux as inc
from pmu_geny.echeances_production import lire, pause_geny_active, sauver
from pmu_geny.sync_google_sheets import source_historique


class Collectes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
        self.jour = '2026-12-12'
        self.course = dict(code='R11C1', hippodrome='HIPPODROME DE MAUQUENCHY',
                           date=self.jour, depart=(self.now + timedelta(hours=1)).isoformat(),
                           discipline='TROT_ATTELE', nom='Prix du Test')
        self.engagement = self.jour + '_R11C1'
        self.cheval = dict(id=12345, nom='Exemple', discipline='TROT', slug='exemple')
        self.part = dict(nomCheval='Exemple', idCheval=12345, numeroCheval=1, numeroCourse=1,
                         nomReunion='Rouen-Mauquenchy', numeroPmu=9, heureCourse='14:00:00',
                         etatParticipation='PARTANT', dateReunion=self.jour, idCourse=45678)
        self.fichier = self.cache / 'partants_actuels' / (self.engagement + '.json')
        sauver(self.fichier, {'chevaux': {'1': dict(nom='EXEMPLE', statut_np='PARTANT')}})
        sauver(self.cache / 'orchestration' / (self.jour+'.json'), {'courses': {'R11C1': self.course}})
        self.index = self.cache / gp.DOSSIER / (self.jour+'.json')
        sauver(self.index, dict(capture=self.now.isoformat(), liens=self.indexer(self.cheval)))
        self.link = gp.liens_course(self.cache, self.engagement, self.course, self.now)['1']

    def indexer(self, *chevaux):
        liste = [dict(cheval=c, participations=[dict(self.part, idCheval=c['id'])]) for c in chevaux]
        with patch.object(gp, 'requetes', return_value=[([], liste)]):
            return gp.repertoire('', self.jour)

    def test_repertoire_ancien_alias_et_conflit(self):
        course = dict(self.course, hippodrome='HIPPODROME DU CROISE LAROCHE')
        depart = gp.instant(course['depart']).astimezone(gp.PARIS)
        numero = self.engagement.split('C')[-1]
        suffixe = f'|{numero}|{depart:%H:%M:%S}'
        chemin = self.cache / gp.DOSSIER / f'{depart.date()}.json'
        anciennes = {'croise laroche' + suffixe: {'1': self.link}}
        gp.sauver(chemin, {'capture': self.now.isoformat(), 'liens': anciennes})
        self.assertEqual(gp.liens_course(self.cache, self.engagement, course, self.now), {'1': self.link})
        anciennes['le croise laroche' + suffixe] = {'1': None}
        gp.sauver(chemin, {'capture': self.now.isoformat(), 'liens': anciennes})
        self.assertEqual(gp.liens_course(self.cache, self.engagement, course, self.now), {})

    def test_repertoire_ambigu_et_horaire_divergent(self):
        self.assertIsNone(self.indexer(self.cheval, dict(self.cheval, id=99999))['mauquenchy|1|14:00:00']['1'])
        self.assertFalse(gp.liens_course(self.cache, self.engagement, dict(self.course,
                         depart=(self.now+timedelta(minutes=55)).isoformat()), self.now))

    def test_le_repertoire_leve_un_ancien_report_sans_navigation(self):
        retard = (self.now + timedelta(days=7)).isoformat()
        ancien = dict(nom='Exemple', numero='1', engagement=self.engagement, prochain_essai_utc=retard,
                      recherche_identite_geny=dict(motif='RECHERCHE_GENY_NON_AUTORISEE',
                                                   utc=self.now.isoformat(), reprise_utc=retard))
        sauver(self.cache/inc.QUEUE, dict(version=1, chevaux={self.engagement+'_1': ancien}))
        q = inc.alimenter(self.cache, self.now)['chevaux']
        self.assertEqual(list(q), ['12345'])
        self.assertNotIn('prochain_essai_utc', q['12345'])

    def test_non_partant_exclu_des_deux_files_geny(self):
        sauver(self.fichier, {'chevaux': {'1': dict(nom='EXEMPLE', statut_np='NON_PARTANT')}})
        self.assertFalse(inc.alimenter(self.cache, self.now)['chevaux'])
        fetch = Mock()
        avis.geny(self.cache, [self.course], lambda: self.now, fetch)
        fetch.assert_not_called()

    def test_refus_avis_isole_et_sans_boucle(self):
        reprise = (self.now+timedelta(hours=3)).isoformat()
        fetch = Mock(return_value=('', dict(refus='429', statut='ACCES_LIMITE_429',
                                            reprise_au_plus_tot_utc=reprise)))
        for _ in range(2):
            avis.geny(self.cache, [self.course], lambda: self.now, fetch)
        fetch.assert_called_once()
        self.assertEqual(lire(self.cache/avis.ETAT)['pause'], reprise)
        self.assertFalse((self.cache/'etat_persistant.json').exists())
        self.assertFalse((self.cache/avis.collecte_zeturf.ETAT).exists())

    def test_pause_fournisseur_reciproque_et_trace_http(self):
        fetch = Mock(return_value=('', {'statut': 'ACCES_REFUSE_403', 'refus': '403', 'http': 200}))
        with patch('builtins.print') as sortie:
            avis.geny(self.cache, [self.course], lambda: self.now, fetch)
        event, = [json.loads(c.args[0][len('REFUS_GENY '):]) for c in sortie.call_args_list
                  if c.args and c.args[0].startswith('REFUS_GENY ')]
        self.assertEqual((event['http_document'], event['verdict'], event['route']),
                         (200, '403', '/cheval/12345-exemple/course/45678'))
        self.assertEqual(pause_geny_active(self.cache, self.now), self.now + timedelta(minutes=20))
        self.assertIsNone(pause_geny_active(self.cache, self.now + timedelta(minutes=20)))
        self.assertEqual(lire(self.cache / avis.ETAT)['pause'], (self.now + timedelta(hours=1)).isoformat())

        (self.cache / avis.ETAT).unlink()
        inc.suspendre_geny(self.cache, {}, self.now, '403')
        fetch.reset_mock()
        avis.geny(self.cache, [self.course], lambda: self.now, fetch)
        fetch.assert_not_called()

    def test_erreur_avis_sans_refus_ne_bloque_pas_les_historiques(self):
        fetch = Mock(return_value=('', {'statut': 'HTTP_502', 'http': 502}))
        avis.geny(self.cache, [self.course], lambda: self.now, fetch)
        self.assertTrue(lire(self.cache / avis.ETAT)['pause'])
        self.assertIsNone(pause_geny_active(self.cache, self.now))

    def test_avis_geny_fiche_contextualisee_sans_dependance_aux_historiques(self):
        # Un report local W02 ne bloque pas la file avis.
        retard = (self.now + timedelta(hours=3)).isoformat()
        sauver(self.cache / inc.QUEUE, {'prochain_acces_geny_utc': retard})
        fetch = Mock(return_value=('page', dict(statut='OK')))
        champs = dict(zip(avis.avis_geny.COLONNES, ['Outsider', 'Un avis contextualisé']))
        with patch.object(avis.avis_geny, 'extraire_fiche_structuree', return_value=champs):
            avis.geny(self.cache, [self.course], lambda: self.now, fetch)
        fetch.assert_called_once_with('cheval/12345-exemple/course/45678')
        archive = lire(self.cache / avis.avis_geny.DOSSIER / (self.engagement + '_1.json'))
        self.assertEqual(archive[avis.avis_geny.COLONNES[1]], 'Un avis contextualisé')
        # Un Retry-After du fournisseur, en revanche, s'applique aussi aux avis.
        sauver(self.cache / 'etat_persistant.json',
               {'dernier_blocage_geny': {'reprise_au_plus_tot_utc': retard}})
        fetch.reset_mock()
        (self.cache / avis.ETAT).unlink()
        avis.geny(self.cache, [self.course], lambda: self.now, fetch)
        fetch.assert_not_called()

    def test_cartouche_avis_meme_document_sans_structure_ni_requete_supplementaire(self):
        html = """<h1>1. Exemple</h1><div>
            <div><div dir="auto">12/12/26</div><div dir="auto">R11C1</div>
            <div dir="auto">Mauquenchy</div></div>
            <div><div><div dir="auto">Outsider</div></div>
            <div><div dir="auto" style="-webkit-line-clamp:3">Commentaire visible.</div></div></div>
            </div>"""
        for page, present in [(html.replace('R11C1', 'R11C2'), False), (html, True)]:
            fetch = Mock(return_value=(page, {'statut': 'OK'}))
            with patch.object(avis.avis_geny, 'extraire_fiche_structuree', return_value=None):
                avis.geny(self.cache, [self.course], lambda: self.now, fetch)
            fetch.assert_called_once_with('cheval/12345-exemple/course/45678')
            capture = self.cache / avis.avis_geny.DOSSIER / (self.engagement + '_1.json')
            self.assertEqual(bool(lire(capture).get(avis.avis_geny.COLONNES[1])), present)
            self.assertNotIn('controle', lire(capture))
            (self.cache / avis.ETAT).unlink()

    def test_avis_collectifs_en_une_requete_et_fiche_seulement_si_identite_non_concordante(self):
        second = dict(id=67890, nom='Second', discipline='TROT', slug='second')
        lien = dict(self.link, id='67890', nom='Second', url_geny='https://www.geny.com/cheval/67890-second')
        index = lire(self.index)
        index['liens']['mauquenchy|1|14:00:00']['2'] = lien
        sauver(self.index, index)
        partants = lire(self.fichier)
        partants['chevaux']['2'] = dict(nom='Second', statut_np='PARTANT')
        sauver(self.fichier, partants)
        champs = dict(zip(avis.avis_geny.COLONNES, ['Outsider', 'Un avis contextualisé']))
        for ident, routes in (
                (67890, ['course/45678-2026-12-12-mauquenchy-prix-du-test/partants-pronostics']),
                (99999, ['course/45678-2026-12-12-mauquenchy-prix-du-test/partants-pronostics', 'cheval/67890-second/course/45678'])):
            with self.subTest(ident=ident):
                fetch = Mock(return_value=('page', {'statut': 'OK'}))
                with patch.object(avis.avis_geny, 'extraire_course_structuree', return_value={
                    '1': (self.cheval, champs), '2': (dict(second, id=ident), champs),
                }), patch.object(avis.avis_geny, 'extraire_fiche_structuree', return_value={}):
                    avis.geny(self.cache, [self.course], lambda: self.now, fetch, sleep=Mock())
                self.assertEqual([c.args[0] for c in fetch.call_args_list], routes)
                for numero in ('1', '2'):
                    capture = self.cache / avis.avis_geny.DOSSIER / (self.engagement + '_' + numero + '.json')
                    self.assertEqual(bool(lire(capture).get(avis.avis_geny.COLONNES[1])),
                                     numero == '1' or ident == 67890)
                    capture.unlink(missing_ok=True)
                (self.cache / avis.ETAT).unlink()

    def test_geny_collectives_dabord_sans_relire_les_deux_champs_complets(self):
        index = lire(self.index)
        courses = []
        champs = dict(zip(avis.avis_geny.COLONNES, ['Outsider', 'Commentaire attesté']))
        for n in range(1, 10):
            course = dict(self.course, code=f'R11C{n}', nom=f'Prix {n}')
            courses.append(course)
            key = self.jour + '_' + course['code']
            partants, liens = {}, {}
            for num, name, ident in (('1', 'Exemple', '12345'), ('2', 'Second', '67890')):
                partants[num] = dict(nom=name, statut_np='PARTANT')
                liens[num] = dict(self.link, course=str(45677+n), id=ident, nom=name,
                                  url_geny=f'https://www.geny.com/cheval/{ident}-{name.lower()}')
            index['liens'][f'mauquenchy|{n}|14:00:00'] = liens
            sauver(self.cache / 'partants_actuels' / (key + '.json'), {'chevaux': partants})
            if n == 1:
                avis.avis_geny.enregistrer(self.cache, key, '1', partants['1'],
                                          champs, 'https://www.geny.com/test', self.now)
        sauver(self.index, index)
        client = Mock(return_value=('page', {'statut': 'OK'}))
        with patch.object(avis.avis_geny, 'extraire_course_structuree', return_value={}), \
             patch.object(avis.avis_geny, 'extraire_fiche_structuree', return_value={}):
            avis.geny(self.cache, courses, lambda: self.now, client, sleep=Mock())
        routes = [call.args[0] for call in client.call_args_list]
        self.assertEqual(len(routes), 10)
        self.assertTrue(all(route.startswith('course/') for route in routes[:4]))
        self.assertTrue(all(route.startswith('cheval/') for route in routes[4:]))
        self.assertNotIn('cheval/12345-exemple/course/45678', routes)
        self.assertEqual(len(lire(self.cache / avis.ETAT)['collectifs']), 4)

    def test_geny_h2_certifie_entre_choix_et_ouverture(self):
        fetch = Mock()
        with patch.object(avis, 'h2_certifie', side_effect=[False, True]):
            avis.geny(self.cache, [self.course], lambda: self.now, fetch, sleep=Mock())
        fetch.assert_not_called()

    def test_pmu_ne_reouvre_pas_apres_h2_certifie(self):
        from pmu_geny import sources_experts_v23 as pmu
        fetch = Mock()
        with patch.object(pmu, 'h2_certifie', return_value=True):
            self.assertEqual(pmu.collecter(self.cache, self.course, {}, self.now, fetch), 'H2_DEJA_PUBLIE')
        fetch.assert_not_called()

    def test_pmu_commentaires_deja_sources_preserves_sur_indisponibilite(self):
        from pmu_geny import sources_experts_v23 as pmu
        from pmu_geny.avis_direct import observations_pmu
        course = dict(self.course, depart=(self.now + timedelta(hours=4)).isoformat())
        raw = {'participants': [{'numPmu': 1, 'nom': 'Exemple', 'nonPartant': False},
                                {'numPmu': 2, 'nom': 'Second', 'nonPartant': False}]}
        first = json.dumps({'dateReunion': self.now.timestamp()*1000, 'numeroReunion': 11,
                            'numeroCourse': 1, 'selection': [{'num_partant': 1,
                            'id_nav_partant': '20261212-MAU-1-1', 'rang': 1,
                            'commentaire': 'Commentaire attesté'}]})
        client = Mock(return_value=first)
        with patch.object(pmu, 'avant_depart', return_value=True):
            pmu.collecter(self.cache, course, raw, self.now, fetch=client)
            later = self.now + timedelta(minutes=80)
            client.side_effect = OSError('indisponible')
            pmu.collecter(self.cache, course, raw, later, fetch=client)
        doc = observations_pmu(self.cache, course, datetime.fromisoformat(course['depart']), later)
        self.assertEqual(doc['chevaux']['1']['commentaire'], 'Commentaire attesté')
        self.assertEqual(doc['capture_utc'], self.now.isoformat())
        self.assertTrue(doc['dernier_controle'])
        self.assertEqual(doc['partants_confirmes'], 2)
        self.assertEqual(doc['partants_avec_commentaire'], 1)

    def test_route_publique_du_prix_de_roanne(self):
        course = dict(self.course, date='2026-12-17', hippodrome='HIPPODROME DE PARIS-VINCENNES',
                      nom='PRIX DE ROANNE')
        self.assertEqual(avis.route_collective(course, '1705285'),
                         'course/1705285-2026-12-17-vincennes-prix-de-roanne/partants-pronostics')

    def test_redirection_collective_isolee_et_refus_respecte(self):
        index = lire(self.index)
        lien = dict(self.link, id='67890', nom='Second', url_geny='https://www.geny.com/cheval/67890-second')
        index['liens']['mauquenchy|1|14:00:00']['2'] = lien
        sauver(self.index, index)
        partants = lire(self.fichier)
        partants['chevaux']['2'] = dict(nom='Second', statut_np='PARTANT')
        sauver(self.fichier, partants)

        def fetch(route):
            if route.startswith('course/'):
                return '', dict(statut='HTTP_301', http=301)
            return 'fiche', dict(statut='OK', http=200)

        client = Mock(side_effect=fetch)
        with patch.object(avis.avis_geny, 'extraire_fiche_structuree', return_value={}):
            avis.geny(self.cache, [self.course], lambda: self.now, client, sleep=Mock())
        etat = lire(self.cache / avis.ETAT)
        self.assertIn('HTTP_301', etat['routes_collectives_indisponibles'].values())
        self.assertNotIn('pause', etat)
        self.assertEqual(client.call_count, 3)

        (self.cache / avis.ETAT).unlink()
        for meta in (
            {'statut': 'ACCES_LIMITE_429', 'http': 200, 'refus': '429'},
            {'statut': 'HTTP_301', 'http': 301,
             'reprise_au_plus_tot_utc': (self.now + timedelta(hours=2)).isoformat()},
        ):
            client = Mock(return_value=('', meta))
            avis.geny(self.cache, [self.course], lambda: self.now, client, sleep=Mock())
            client.assert_called_once()
            self.assertTrue(lire(self.cache / avis.ETAT).get('pause'))
            (self.cache / avis.ETAT).unlink()

    def test_avis_geny_reutilise_un_ancien_libelle_sans_confondre_les_fiches(self):
        course = dict(self.course, hippodrome='HIPPODROME DU CROISE LAROCHE')
        chemin = self.cache / gp.DOSSIER / f'{self.jour}.json'
        anciennes = {'croise laroche|1|14:00:00': {'1': self.link}}
        sauver(chemin, {'capture': self.now.isoformat(), 'liens': anciennes})
        fetch = Mock(return_value=('page', {'statut': 'OK'}))
        with patch.object(avis.avis_geny, 'extraire_fiche_structuree', return_value={}):
            avis.geny(self.cache, [course], lambda: self.now, fetch)
        fetch.assert_called_once_with('cheval/12345-exemple/course/45678')

        anciennes['le croise laroche|1|14:00:00'] = {'1': None}
        sauver(chemin, {'capture': self.now.isoformat(), 'liens': anciennes})
        fetch.reset_mock()
        avis.geny(self.cache, [course], lambda: self.now + timedelta(minutes=61), fetch)
        fetch.assert_not_called()

    def test_trois_sources_ne_contactent_pas_une_course_confirmee_partie(self):
        from pmu_geny import sources_experts_v23 as pmu
        from pmu_geny.collecte_zeturf import collecter as zeturf
        for statut in ('DEPART_CONFIRME', 'COURSE_EN_COURS', 'ARRIVEE_DEFINITIVE_COMPLETE'):
            with self.subTest(statut=statut):
                course = dict(self.course, statut_pmu=statut)
                fetch = Mock()
                avis.geny(self.cache, [course], lambda: self.now, fetch)
                zeturf(self.cache, course, lambda: self.now, publier=True, lire_page=fetch)
                self.assertEqual(pmu.collecter(self.cache, course, {}, self.now, fetch), 'APRES_DEPART')
                fetch.assert_not_called()

    def test_geny_pas_de_repertoire_si_la_derniere_course_part_entre_deux_etapes(self):
        self.index.unlink()
        fetch = Mock()
        horloge = iter([self.now, self.now + timedelta(hours=1)])
        avis.geny(self.cache, [self.course], lambda: next(horloge), fetch)
        fetch.assert_not_called()

    def test_avis_parti_pendant_reponse(self):
        horloge = iter([self.now, self.now, self.now + timedelta(hours=1)])
        with patch.object(avis.avis_geny, 'enregistrer') as write:
            avis.geny(self.cache, [self.course], lambda: next(horloge), lambda _: ('page', {}))
            write.assert_not_called()

    def test_avis_eligibilite_avant_depart_et_gel_h2_commun(self):
        programme = [dict(self.course, code=f'R11C{i}', hippodrome='Vincennes',
                          depart=(self.now+timedelta(hours=h)).isoformat())
                     for i, h in enumerate([-1, 0, 3, 4], 1)]
        sauver(self.cache/'sources_pmu'/f'programme_{self.jour}.json', dict(programme=programme))
        sauver(self.cache/'jalons/jours'/f'{self.jour}.json',
               {'reference_utc': (self.now + timedelta(hours=3)).isoformat()})
        self.assertEqual([x['code'] for x in avis.programme(self.cache, self.now)], ['R11C3', 'R11C4'])
        self.assertEqual(list(avis.programme(self.cache, self.now + timedelta(hours=1))), [])

    def test_preparation_j1_unique_et_source_independante_sur_jour_vide(self):
        demain = (self.now + timedelta(days=1)).date().isoformat()
        today = self.cache / 'sources_pmu' / f'programme_{self.jour}.json'
        candidat = dict(self.course, date=demain,
                         depart=(self.now + timedelta(days=1, hours=1)).isoformat(), nombre_declares=1,
                         priorite_metier='P1', hippodrome='Vincennes')
        futur = self.cache / 'sources_pmu' / f'programme_{demain}.json'
        sauver(futur, {'date_controle_utc': self.now.isoformat(), 'programme': [candidat]})
        self.assertEqual(avis.preparation_j1(self.cache, 'geny', self.now), [])
        sauver(today, {'date_controle_utc': self.now.isoformat(), 'programme': [],
                       'inventaire_reunions': [dict(self.course, priorite_metier=None,
                                                   motif_selection='HORS_PERIMETRE_VINCENNES_40K')]})
        self.assertEqual(avis.preparation_j1(self.cache, 'geny', self.now), [])
        sauver(self.cache / 'partants_actuels' / f"{demain}_{candidat['code']}.json",
               {'capture_utc': self.now.isoformat(), 'chevaux': {'1': {'nom': 'Exemple'}}})
        self.assertEqual(avis.preparation_j1(self.cache, 'geny', self.now), [candidat])
        sauver(self.cache / avis.ANTICIPATION['geny'], {'date_cible': demain})
        self.assertEqual(avis.preparation_j1(self.cache, 'geny', self.now), [])
        self.assertEqual(avis.preparation_j1(self.cache, 'zeturf', self.now), [candidat])
        sauver(today, {'date_controle_utc': self.now.isoformat(), 'programme': [dict(self.course,
                               hippodrome='Vincennes', priorite_metier='P1')]})
        self.assertEqual(avis.preparation_j1(self.cache, 'zeturf', self.now), [])

    def test_zeturf_borne_sans_reprise_geny(self):
        with patch.object(avis.collecte_zeturf, 'collecter', return_value='OK') as lire_page:
            avis.zeturf(self.cache, [self.course]*12, lambda: self.now, False, sleep=Mock())
            self.assertEqual(lire_page.call_count, 10)
        self.assertFalse((self.cache/avis.ETAT).exists())

    def test_zeturf_rejeu_neuf_courses_six_deja_lues(self):
        # Trace du 20 décembre : R1C1–4 avaient des avis ; R1C5–6 étaient
        # vides ; R1C7–9 n'avaient jamais été ouvertes.
        courses = [dict(self.course, code=f'R1C{n}') for n in range(1, 10)]
        sauver(self.cache / avis.collecte_zeturf.ETAT, {'courses': {
            f'{self.jour}_R1C{n}': {
                'tentative_utc': (self.now - timedelta(minutes=30)).isoformat(),
                'statut': 'AVIS_RECUS' if n <= 4 else 'AUCUN_AVIS',
            } for n in range(1, 7)
        }})
        with patch.object(avis.collecte_zeturf, 'collecter', return_value='AUCUN_AVIS') as lire_page:
            sommeils = Mock()
            avis.zeturf(self.cache, courses, lambda: self.now, True, sleep=sommeils)
        self.assertEqual([x.args[1]['code'] for x in lire_page.call_args_list],
                         ['R1C7', 'R1C8', 'R1C9', 'R1C5', 'R1C6', 'R1C1', 'R1C2', 'R1C3', 'R1C4'])
        self.assertEqual(sommeils.call_count, 8)

    def test_zeturf_rotation_courses_avec_bruit_ancien_et_avis_vides_recents(self):
        # 24 décembre : C8/C9 n'avaient que des bruits de la veille.
        # C1–5/C7 venaient d'être lues et C6 était déjà complète.
        courses = [dict(self.course, code=f'R1C{n}') for n in (1, 2, 3, 4, 5, 7, 8, 9)]
        sauver(self.cache / avis.collecte_zeturf.ETAT, {'courses': {
            f'{self.jour}_R1C{n}': {
                'tentative_utc': (self.now - timedelta(hours=12 if n in (8, 9) else 1)).isoformat(),
                'statut': 'AVIS_RECUS' if n in (3, 4, 8, 9) else 'AUCUN_AVIS',
            } for n in (1, 2, 3, 4, 5, 7, 8, 9)
        }})
        with patch.object(avis.collecte_zeturf, 'collecter', return_value='AUCUN_AVIS') as lire_page:
            avis.zeturf(self.cache, courses, lambda: self.now, True, sleep=Mock())
        ordre = [x.args[1]['code'] for x in lire_page.call_args_list]
        self.assertEqual(ordre[:2], ['R1C8', 'R1C9'])
        self.assertEqual(len(ordre), 8)

    def test_zeturf_priorite_ne_rouvre_pas_un_h2_et_respecte_le_refus(self):
        courses = [dict(self.course, code=f'R1C{n}') for n in (1, 2, 3)]
        with patch.object(avis, 'h2_certifie', side_effect=lambda cache, c, now: c['code'] == 'R1C1'), \
             patch.object(avis.collecte_zeturf, 'collecter', return_value='HTTP_429') as lire_page:
            avis.zeturf(self.cache, courses, lambda: self.now, True, sleep=Mock())
        lire_page.assert_called_once()
        self.assertEqual(lire_page.call_args.args[1]['code'], 'R1C2')

    def test_429_masque_dans_http_200(self):
        def reponse(args, **kwargs):
            Path(args[args.index('--output') + 1]).write_bytes(b'<title>Trop de requetes - Geny</title>')
            return Mock(stdout=b'HTTP/2 200\r\nRetry-After: 120\r\n\r\n200', returncode=0)
        with patch.object(gp.subprocess, 'run', side_effect=reponse) as appel:
            html, meta = gp.charger('cheval/12345-exemple')
            self.assertEqual((html, meta['http'], meta['refus']), ('', 200, '429'))
            self.assertEqual(meta['preuve_refus'], 'TITRE_ERREUR')
            self.assertIn('reprise_au_plus_tot_utc', meta)
            appel.assert_called_once()

    def test_trace_http200_marqueur_et_fiche_coexistants_sans_changer_le_refus(self):
        brut = b"<title>Fiche cheval</title><script>error_status: '429'; ficheCheval; crible_long</script>"
        def reponse(args, **kwargs):
            Path(args[args.index('--output') + 1]).write_bytes(brut)
            return Mock(stdout=b'HTTP/2 200\r\n\r\n200', returncode=0)
        with patch.object(gp.subprocess, 'run', side_effect=reponse) as appel:
            html, meta = gp.charger('cheval/12345-exemple')
            self.assertEqual((html, meta['http'], meta['refus']), ('', 200, '429'))
            self.assertEqual(meta['preuve_refus'], 'MARQUEUR_ERROR_STATUS')
            self.assertTrue(meta['indices_refus']['marqueur_429'])
            self.assertTrue(meta['indices_refus']['indice_fiche'])
            self.assertTrue(meta['indices_refus']['indice_crible'])
            self.assertFalse(meta['indices_refus']['titre_limitation'])
            self.assertEqual(len(meta['indices_refus']['sha256_document']), 64)
            self.assertNotIn('document', meta)
            appel.assert_called_once()

    def test_erreur_repertoire_sans_relance(self):
        with patch.object(gp.subprocess, 'run', return_value=Mock(stdout=b'502', returncode=0)) as appel:
            self.assertEqual(gp.charger('chevaux/' + self.jour)[1]['statut'], 'HTTP_502')
            appel.assert_called_once()

    def test_ancienne_ligne_unique_conservee_sans_ecraser_les_conflits(self):
        avant = dict(date='2026-11-19', hippodrome='Vincennes', discipline='Monté',
                     distance_m='2700', classement='Dai', chrono='', texte_source='archive', ferrure='F')
        ligne = dict(avant, texte_source='json', course_geny=12345)
        for champ, valeur in [('classement', '2'), ('chrono', "1'15"), ('distance_m', '2750')]:
            autre = dict(ligne, **{champ: valeur})
            inc.conserver_lignes_archivees([avant], [autre], conserver_format=True)
            self.assertEqual(autre['texte_source'], 'json')
        inc.conserver_lignes_archivees([avant], [ligne, dict(ligne)], conserver_format=True)
        self.assertEqual(ligne['texte_source'], 'json')
        conflit = dict(ligne, ferrure='D4', ferrure_source='nouvelle preuve')
        inc.conserver_lignes_archivees([avant], [conflit], conserver_format=True)
        self.assertEqual(conflit, dict(avant, course_geny=12345))

    def test_historique_complet_puis_projection_et_partiel(self):
        course = dict(id=11111, etatCourse='ARRIVEE_DEFINITIVE', dateHeureCourse='2026-12-10T12:15:00',
                      specialite='ATTELE', nomPrix='Prix test', distance=2700)
        sortie = dict(course=course, reunion=dict(dateReunion='2026-12-10'), rang=2,
                      cheval=self.cheval, etatParticipation='PARTANT', hippodrome=dict(nom='Caen'),
                      jockey=dict(nom='Exemple'), recul=25)
        data = dict(cheval=self.cheval, performances=[sortie], nbPerformances=1)
        horse = dict(nom='EXEMPLE', geny=self.link)
        with patch.object(gp, 'requetes', return_value=[([], data)]), patch.object(
                gp, 'charger', return_value=('fiche', dict(statut='OK'))):
            rapport = gp.collecter(horse, self.cache/'diagnostic')
            inc.accepter(self.cache, horse, rapport)
            ligne, = source_historique(self.cache).values()
            self.assertEqual((ligne['driver_geny'], ligne['distance_m']), ('Exemple', '2725'))
            data['nbPerformances'] = 2
            data['performances'].append(dict(sortie, course=dict(course, id=22222), rang=None))
            self.assertFalse(gp.collecter(horse, self.cache/'diagnostic')['complet'])
            data['performances'][1] = sortie
            with self.assertRaises(ValueError):
                gp.historique('fiche', self.link, self.now)

    def test_publication_confirmee_sans_progres_ne_boucle_pas(self):
        import os
        from test_v26_incremental_offline import doc
        now = datetime.now(timezone.utc)
        sauver(self.cache/'historiques/123456/historique_geny.json', doc(now-timedelta(days=1)))
        sauver(self.cache/'etat_persistant.json', {'chevaux': {'123456': {'nom': 'Test'}}})
        state = {'version': 1, 'chevaux': {}}
        self.assertEqual(inc.reinscrire_publications(self.cache, state, ['123456']), 1)
        sauver(self.cache/inc.QUEUE, state)
        moteur = Mock()
        moteur.synchroniser_lot.return_value = {'123456': {'Historique chevaux': {
            'controle': {'statut': 'VALIDE'}, 'lignes_ajoutees': 0, 'cellules_actualisees': 0}}}
        moteur.synchroniser_correspondances.return_value = {'publications_a_reprendre': ['123456']}
        with patch.dict(os.environ, GOOGLE_SHEETS_ID='test'), patch(
                'pmu_geny.moteur_sheets.SynchroniseurSheets', return_value=moteur):
            etat = inc.run(self.cache, publier=True, phase='publication', checkpoint=lambda cache: None)
        self.assertEqual(etat['chevaux']['123456']['sync'], 'A_FAIRE')
        moteur.synchroniser_lot.assert_called_once()
        self.assertNotIn('prochaine_sync_utc', etat['chevaux']['123456'])
        self.assertTrue(inc.publications_dues(etat, now + timedelta(minutes=30)))

    def test_incidents_et_quarantaine(self):
        def sortie(i, rang, incident=None, etat='ARRIVEE_DEFINITIVE'):
            course = dict(id=i, etatCourse=etat, dateHeureCourse='2026-12-10T12:15:00',
                          specialite='ATTELE', nomPrix=str(i), distance=2700)
            return dict(course=course, reunion=dict(dateReunion='2026-12-10'), rang=rang,
                        cheval=self.cheval, etatParticipation='PARTANT', hippodrome=dict(nom='Caen'),
                        incident=incident)
        rows = [sortie(i, 0, incident) for i, incident in enumerate(
            ['DISQUALIFIE', 'ARRETE', 'DISTANCE', 'TOMBE', 'NON_CLASSE'], 1)]
        rows += [sortie(6, None), sortie(7, 2, 'RETROGRADE'), sortie(8, 1, etat='AVANT_PARTANT'),
                 sortie(9, 4), sortie(10, 4), sortie(11, 3)]
        rows[-2]['course']['nomPrix'] = '9'
        data = dict(cheval=self.cheval, performances=rows, nbPerformances=len(rows))
        with patch.object(gp, 'requetes', return_value=[([], data)]):
            doc = gp.historique('fiche', self.link, self.now)
            self.assertEqual([x['classement'] for x in doc['performances']], ['Disq','Arr','Dist','Tb','Nc','1','3'])
            self.assertEqual({x['course_geny'] for x in doc['performances_isolees']}, {6,7,9,10})
            self.assertEqual(gp.classifier(doc)[0], 'PARTIEL_HISTORIQUE')
            self.assertEqual(gp.classifier(dict(doc, nombre_annonce_geny=7))[0], 'PARTIEL_HISTORIQUE')
            rows[-1]['cheval'] = {'id': '98765'}
            with self.assertRaisesRegex(ValueError, 'IDENTITE_NON_CONCORDANTE'):
                gp.historique('fiche', self.link, self.now)

    def test_disqualifications_explicites_des_deux_cas_du_pilote(self):
        for ident, nom, total, course_id, jour, etat, incident, classement in (
            (2816880, 'Love To Run', 28, 1582327, '2025-07-07',
             'ARRIVEE_DEFINITIVE_EN_ATTENTE_VALIDATION', 'DISQUALIFIE_POTEAU_GALOP', 'Dpg'),
            (2812220, 'Lutteur du Rieu', 21, 1565131, '2025-04-28',
             'PARTANT', 'DISQUALIFIE_ALLURES_IRREGULIERES', 'Dai'),
        ):
            with self.subTest(cheval=nom):
                cheval = {'id': ident, 'nom': nom}
                def sortie(j, statut, rang, incident=None):
                    date = jour if j == course_id else f'2025-05-{j:02d}'
                    return {'cheval': cheval, 'etatParticipation': 'PARTANT', 'rang': rang,
                            'incident': incident, 'reunion': {'dateReunion': date},
                            'hippodrome': {'nom': 'Exemple'}, 'course': {
                                'id': j, 'nomPrix': f'Prix {j}', 'etatCourse': statut,
                                'dateHeureCourse': date + 'T12:15:00', 'specialite': 'ATTELE',
                                'distance': 2700}}
                lignes = [sortie(j, 'ARRIVEE_DEFINITIVE', 2) for j in range(1, total)]
                disqualification = sortie(course_id, etat, 0, incident)
                lignes.append(disqualification)
                payload = {'cheval': cheval, 'performances': lignes, 'nbPerformances': total}
                with patch.object(gp, 'requetes', return_value=[([], payload)]):
                    capture = gp.historique('fiche', {'id': ident, 'nom': nom, 'url_geny': 'test'}, self.now)
                    self.assertEqual(gp.classifier(capture)[0], 'COMPLET')
                    self.assertEqual(capture['nombre_extrait'], total)
                    self.assertEqual(capture['performances'][-1]['classement'], classement)
                    disqualification['etatParticipation'] = 'NON_PARTANT'
                    capture = gp.historique('fiche', {'id': ident, 'nom': nom, 'url_geny': 'test'}, self.now)
                    self.assertEqual(gp.classifier(capture)[0], 'COMPLET')

    def test_disqualification_sans_parcours_comptee_et_projetee(self):
        course = dict(id=1582327, etatCourse='ARRIVEE_DEFINITIVE_EN_ATTENTE_VALIDATION',
                      dateHeureCourse='2025-07-07T15:32:00', specialite='ATTELE', distance='illisible')
        sortie = dict(course=course, cheval=self.cheval, etatParticipation='PARTANT',
                      incident='DISQUALIFIE_POTEAU_GALOP', rang=2, redKm='incohérent',
                      hippodrome=None, jockey='inconnu', deferre=[], recul='?')
        data = dict(cheval=self.cheval, performances=[sortie], nbPerformances=1)
        horse = dict(nom='EXEMPLE', geny=self.link)
        with patch.object(gp, 'requetes', return_value=[([], data)]), patch.object(
                gp, 'charger', return_value=('fiche', dict(statut='OK'))):
            rapport = gp.collecter(horse, self.cache/'diagnostic')
            self.assertEqual(rapport['statut'], 'COMPLET')
            doc = inc.accepter(self.cache, horse, rapport)
            self.assertEqual(doc['nombre_extrait'], doc['nombre_annonce_geny'])
            self.assertNotIn('tolerance_ecart_unitaire', doc)
            ligne, = source_historique(self.cache).values()
            self.assertEqual((ligne['classement'], ligne['chrono']), ('Dpg', ''))
            self.assertEqual((ligne['hippodrome'], ligne['distance_m']), ('Inconnu', ''))
            del doc['performances'][0]['incident_geny']
            self.assertEqual(gp.classifier(doc)[0], 'DONNEES_INCOMPLETES')

    def test_dai_avec_recul_invalide_et_controles_de_resultat(self):
        course = dict(id=1565131, etatCourse='PARTANT', dateHeureCourse='2025-04-28T13:27:00',
                      specialite='ATTELE', distance=2700)
        sortie = dict(course=course, cheval=self.cheval, etatParticipation='PARTANT',
                      incident='DISQUALIFIE_ALLURES_IRREGULIERES', recul='?',
                      reunion=dict(dateReunion='2025-04-28'), hippodrome=dict(nom='Caen'))
        temoin = dict(sortie, course=dict(course, id=22, etatCourse='ARRIVEE_DEFINITIVE',
                                          nomPrix='Témoin'), incident=None, rang=3, recul=0)
        data = dict(cheval=self.cheval, performances=[temoin, sortie], nbPerformances=2)
        with patch.object(gp, 'requetes', return_value=[([], data)]):
            doc = gp.historique('fiche', self.link, self.now)
            self.assertEqual(gp.classifier(doc)[0], 'COMPLET')
            self.assertEqual(doc['performances'][1]['classement'], 'Dai')
            for changement in (dict(incident=None), dict(reunion=dict(dateReunion='2025-04-29'))):
                with self.subTest(changement=changement):
                    data['performances'][1] = dict(sortie, **changement)
                    capture = gp.historique('fiche', self.link, self.now)
                    self.assertEqual(gp.classifier(capture)[0], 'PARTIEL_HISTORIQUE')

    def test_resultats_historiques_independants_des_statuts_geny(self):
        for course_id, heure, rang in ((1626851, '13:58:00', 8), (1626850, '15:15:00', 7)):
            course = dict(id=course_id, etatCourse='PARTANT', dateHeureCourse=f'2026-01-10T{heure}',
                          specialite='ATTELE', nomPrix='Témoin', distance=2700)
            sortie = dict(course=course, reunion=dict(dateReunion='2026-01-10'), rang=rang,
                          cheval=self.cheval, etatParticipation='NON_PARTANT',
                          hippodrome=dict(nom='Vincennes'))
            temoin = dict(sortie, course=dict(course, id=22, nomPrix='Autre'), rang=1)
            data = dict(cheval=self.cheval, performances=[temoin, sortie], nbPerformances=2)
            with self.subTest(course=course_id), patch.object(gp, 'requetes', return_value=[([], data)]):
                capture = gp.historique('fiche', self.link, self.now)
                self.assertEqual(gp.classifier(capture)[0], 'COMPLET')
                self.assertEqual(capture['performances'][-1]['classement'], str(rang))
                for rang_invalide in (None, 0, 'inconnu'):
                    sortie['rang'] = rang_invalide
                    capture = gp.historique('fiche', self.link, self.now)
                    self.assertEqual(capture['performances_isolees'][0]['motif'], 'SANS_RANG_NI_INCIDENT')
                sortie['rang'] = rang
                futur = self.now + timedelta(hours=1)
                course['dateHeureCourse'] = futur.isoformat()
                sortie['reunion'] = {'dateReunion': futur.date().isoformat()}
                capture = gp.historique('fiche', self.link, self.now)
                self.assertEqual(capture['performances_isolees'][0]['motif'], 'DATE_NON_VERIFIEE')

    def test_relecture_unique_sans_contourner_une_pause(self):
        h = dict(rapprochement_geny='REPERTOIRE_GENY', motifs_incompletude=['NB_COURSES_DIFFERENT:2/14'])
        self.assertTrue(inc.relecture_incidents_due(h))
        self.assertFalse(inc.relecture_incidents_due(dict(h, lecture_incidents_v2=True)))
        self.assertFalse(inc.relecture_incidents_due(dict(h, dernier_echec_collecte={'statut':'ACCES_REFUSE_403'})))
        self.assertFalse(inc.relecture_incidents_due(dict(h, historique_complet_au_utc='2026-12-01')))

    def test_index_inutile_uniquement_si_liens_confirmes(self):
        from pmu_geny.index_programmes_geny import repertoire_suffisant
        self.assertEqual(gp.hippodrome_geny('HIPPODROME DE CAGNES/MER'), gp.hippodrome_geny('Cagnes-sur-Mer'))
        self.assertTrue(repertoire_suffisant(self.cache, self.jour, [self.course], self.now))
        sauver(self.fichier, {'chevaux': {'1': dict(nom='Autre', statut_np='PARTANT')}})
        self.assertFalse(repertoire_suffisant(self.cache, self.jour, [self.course], self.now))

    def test_sans_depart_ne_devient_pas_une_carriere_complete(self):
        data = dict(cheval=self.cheval, performances=[], nbPerformances=0)
        with patch.object(gp, 'requetes', return_value=[([], data)]), patch.object(
                gp, 'charger', return_value=('fiche', dict(statut='OK'))):
            rapport = gp.collecter(dict(nom='EXEMPLE', geny=self.link), self.cache/'diagnostic')
        self.assertEqual(rapport['statut'], 'AUCUN_DEPART_GENY')
        self.assertFalse(rapport['complet'])


class PrioriteW02(unittest.TestCase):
    def test_w02_ne_relit_pas_une_carriere_disponible_si_des_liens_manquent(self):
        now = datetime(2026, 12, 16, 21, tzinfo=timezone.utc)
        passage = now.isoformat()
        une_course = {'depart_a_venir_utc': (now + timedelta(hours=15)).isoformat(),
                      'preparation_pmu_ok': True, 'vu_utc': passage}
        urgent = {**une_course, 'motif_actualisation': 'HISTORIQUE_ABSENT_OU_NON_DATE',
                  'course_url': 'https://www.geny.com/course/123/partants-pronostics',
                  'course_geny_deja_lue': True, 'numero': '3',
                  'prochain_essai_utc': (now + timedelta(minutes=10)).isoformat()}
        joiso = {**une_course, 'motif_actualisation': 'PUBLICATION_GENY_EN_ATTENTE',
                 'historique_complet_au_utc': (now-timedelta(days=1)).isoformat(),
                 'derniere_course_officielle_utc': (now-timedelta(hours=2)).isoformat(),
                 'geny': {'id': '2710894'}, 'derniere_performance_date': '2026-12-10'}
        state = {'passage_utc': passage, 'politique_collecte': 'PROCHAINS_DEPARTS_SEULEMENT',
                 'chevaux': {'urgent': urgent, 'joiso': joiso}}
        with tempfile.TemporaryDirectory() as dossier, patch('pmu_geny.historique_individuel.recherche_autorisee', return_value=False):
            cache = Path(dossier)
            sauver(cache / inc.QUEUE, state)
            self.assertEqual(inc.dates_identites_en_attente(cache, now), {'2026-12-17'})
            self.assertEqual(inc.prochaine_tache(state, now, {}, phase='acquisition'),
                             (None, 'IDENTITES_J_J1_PRIORITAIRES'))
            state['prochain_acces_geny_utc'] = (now + timedelta(minutes=20)).isoformat()
            self.assertEqual(inc.prochaine_tache(state, now, {}, phase='acquisition'), (None, 'COOLDOWN'))
            del state['prochain_acces_geny_utc']
            state['chevaux']['pret'] = {**une_course, 'motif_actualisation': 'HISTORIQUE_ABSENT_OU_NON_DATE',
                                        'geny': {'id': '99999'}}
            self.assertEqual(inc.prochaine_tache(state, now, {}, phase='acquisition'), ('pret', 'COLLECTE'))
            del state['chevaux']['pret']
            urgent.update(geny={'id': '123456'}, prochain_essai_utc=None)
            sauver(cache / inc.QUEUE, state)
            self.assertEqual(inc.dates_identites_en_attente(cache, now), set())
            self.assertEqual(inc.prochaine_tache(state, now, {}, phase='acquisition'), ('urgent', 'COLLECTE'))
