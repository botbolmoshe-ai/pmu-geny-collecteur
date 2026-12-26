import json
import tempfile
import unittest
from zipfile import ZipFile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pmu_geny.avis_geny import COLONNES, capturer, champs_sheet, decoder_pronostic, extraire, extraire_fiche_structuree
from pmu_geny.sync_google_sheets import canonical_headers, plan_sheet
from pmu_geny.rejouer_avis_geny import main as rejouer_cli, rejouer


HTML = """
<h1>8. Cheval Exemple</h1>
<div>
  <div><div dir="auto">04/12/26</div><div dir="auto">R1C1</div><div dir="auto">Vincennes</div></div>
  <div>
    <div><div dir="auto">Favori</div></div>
    <div><div dir="auto" style="-webkit-line-clamp:3">Apte à ce parcours.</div></div>
  </div>
</div>
"""
CONTEXTE = dict(jour='2026-12-04', code='R1C1', hippodrome='HIPPODROME DE PARIS-VINCENNES',
                numero='8', nom='Cheval Exemple')
AVIS = {'statut_geny_avis': 'Favori', 'avis_geny_synthetise': 'Apte à ce parcours.'}


class AvisGenyTests(unittest.TestCase):
    def test_structure_reelle_par_identifiant_course_et_partant(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures' /
                               'geny_avis_decembre_2026.json').read_text(encoding='utf-8'))
        for hippodrome, statut in (('Cabourg', None), ('Vincennes', 'Délaissé'),
                                   ('Laval', 'Opposant'), ('Nantes', 'Favori'), ('Vire', 'Favori')):
            with self.subTest(hippodrome):
                capture = fixtures[hippodrome]
                part = capture['state']['data']['participation']
                trame = '1:' + json.dumps(capture, ensure_ascii=False) + '\n'
                html = '<script>self.__next_f.push(' + json.dumps([1, trame]) + ')</script>'
                contexte = dict(identifiant=part['cheval']['id'], course_id=str(part['course']['id']),
                                jour=capture['engagement_pmu'][:10], hippodrome=hippodrome,
                                numero=str(part['numero']), nom=part['cheval']['nom'])
                self.assertEqual(extraire_fiche_structuree(html, **contexte),
                                 {COLONNES[0]: statut} if statut else {})
                self.assertIsNone(extraire_fiche_structuree(html, **(contexte | {'course_id': '99999'})))

    def test_commentaire_court_independant_du_statut_et_lie_au_partant(self):
        texte = {'idParticipation': 101, 'bloc': [
            {'id': 'crible_court', 'commentaire': 'Apte à ce parcours.'}]}
        pronostic = {'texte': texte, 'typeSelection': None, 'idParticipationCourse': 101}
        self.assertEqual(decoder_pronostic(pronostic, 101), {COLONNES[1]: 'Apte à ce parcours.'})
        self.assertIsNone(decoder_pronostic(pronostic, 102))

    def test_commentaire_long_quinte_et_court_vide(self):
        # Format constaté sur les captures des Quintés 16 et 17 décembre :
        # crible_long rempli et crible_court nul.
        long = 'Le cheval a fourni une bonne fin de course.'
        pronostic = {'idParticipationCourse': 101, 'typeSelection': 'SEL_GROUPE_1',
                     'texte': {'idParticipation': 101, 'bloc': [
                         {'id': 'crible_long', 'commentaire': long},
                         {'id': 'crible_court', 'commentaire': None}]}}
        self.assertEqual(decoder_pronostic(pronostic, 101),
                         {COLONNES[0]: 'Favori', COLONNES[1]: long})
        self.assertIsNone(decoder_pronostic(pronostic, 102))
        blocs = pronostic['texte']['bloc']
        blocs[1]['commentaire'] = 'Résumé plus court.'
        self.assertEqual(decoder_pronostic(pronostic, 101)[COLONNES[1]], long)
        blocs[0]['commentaire'] = None
        self.assertEqual(decoder_pronostic(pronostic, 101)[COLONNES[1]], 'Résumé plus court.')
        blocs[0]['commentaire'] = long
        blocs.append({'id': 'crible_long', 'commentaire': 'Commentaire contradictoire.'})
        self.assertIsNone(decoder_pronostic(pronostic, 101))

    def test_commentaire_long_sur_page_collective(self):
        from pmu_geny.avis_geny import extraire_course_structuree
        part = dict(id=101, numero=8, etatParticipation='PARTANT',
                    cheval={'id': 12345, 'nom': 'Cheval Exemple'},
                    pronostic={'idParticipationCourse': 101, 'typeSelection': 'SEL_GROUPE_2',
                               'texte': {'idParticipation': 101, 'bloc': [
                                   {'id': 'crible_long', 'commentaire': 'En forme.'},
                                   {'id': 'crible_court', 'commentaire': None}]}})
        doc = {'queryKey': ['course', 45678, 'withPartants'],
               'state': {'status': 'success', 'data': {'dateReunion': '2026-12-04',
                   'hippodrome': {'nom': 'Vincennes'}, 'course': {'id': 45678, 'participants': [part]}}}}
        html = '<script>self.__next_f.push(' + json.dumps([1, '1:' + json.dumps(doc) + '\n']) + ')</script>'
        self.assertEqual(extraire_course_structuree(html, course_id='45678', jour='2026-12-04',
                                                    hippodrome='Vincennes'),
                         {'8': (part['cheval'], {COLONNES[0]: 'Opposant', COLONNES[1]: 'En forme.'})})
        self.assertIsNone(extraire_course_structuree(html, course_id='45678', jour='2026-12-05',
                                                      hippodrome='Vincennes'))

    def test_cartouche_de_la_course_et_du_cheval(self):
        self.assertEqual(extraire(HTML, **CONTEXTE), AVIS)
        for modification in ({'jour': '2026-12-05'}, {'code': 'R1C2'}, {'hippodrome': 'Cabourg'},
                             {'numero': '7'}, {'nom': 'Autre cheval'}):
            with self.subTest(modification=modification):
                self.assertEqual(extraire(HTML, **(CONTEXTE | modification)), {})
        self.assertEqual(extraire(HTML.replace('Favori', 'Libellé inconnu'), **CONTEXTE), {})

    def test_trace_cartouche_long_sans_modifier_extraction(self):
        from pmu_geny.avis_geny import completer_cartouche
        from io import StringIO
        from contextlib import redirect_stdout
        statut = {COLONNES[0]: 'Favori'}
        long = 'a' * 401
        html = HTML.replace('Apte à ce parcours.', long)
        journal = StringIO()
        with redirect_stdout(journal):
            self.assertEqual(completer_cartouche(html, statut, **CONTEXTE), statut)
        self.assertIn('AVIS_GENY_DIAGNOSTIC', journal.getvalue())
        self.assertIn("'longueurs_concordantes': [401]", journal.getvalue())
        self.assertNotIn(long, journal.getvalue())
        journal = StringIO()
        with redirect_stdout(journal):
            self.assertEqual(completer_cartouche(HTML, statut, **CONTEXTE), AVIS)
        self.assertEqual(journal.getvalue(), '')

    def test_statut_seul_et_alias_hippodrome(self):
        html = HTML.replace('Vincennes', 'Rouen-Mauquenchy').replace('Apte à ce parcours.', '')
        self.assertEqual(extraire(html, **(CONTEXTE | {'hippodrome': 'HIPPODROME DE MAUQUENCHY'})),
                         {'statut_geny_avis': 'Favori'})
        self.assertEqual(extraire(html, **(CONTEXTE | {'hippodrome': 'Rouen'})), {})

    def test_capture_avant_depart_sur_fiche_generale_et_relecture(self):
        with tempfile.TemporaryDirectory() as dossier:
            cache = Path(dossier)
            (cache / 'diagnostic_geny.html').write_text(HTML, encoding='utf-8')
            partant = {'engagement': '2026-12-04_R1C1', 'numero': '8', 'nom': 'Cheval Exemple', 'id_pmu': 'pmu8'}
            rapport = {'identite_verifiee': True, 'geny': {'id': '12345', 'nom': 'Cheval Exemple'},
                       'dossier': dossier, 'url_fiche': 'https://www.geny.com/cheval/12345-cheval-exemple',
                       'fin_utc': '2026-12-03T17:00:00+00:00'}
            course = {'depart': '2026-12-04T17:23:00+00:00', 'hippodrome': CONTEXTE['hippodrome']}
            depart = datetime.fromisoformat(course['depart'])
            contexte = (cache, partant['engagement'], '8')
            with patch('pmu_geny.sync_google_sheets.course_info', return_value=course), \
                 patch('pmu_geny.avis_geny.datetime') as horloge:
                horloge.now.return_value = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
                self.assertTrue(capturer(cache, partant, rapport))
                self.assertFalse(capturer(cache, partant, rapport))
                self.assertFalse(capturer(cache, partant, rapport | {'url_fiche': rapport['url_fiche'] + '/course/123456'}))
                self.assertFalse(capturer(cache, partant, rapport | {'fin_utc': course['depart']}))
                self.assertEqual(champs_sheet(*contexte, partant, depart, horloge.now.return_value), AVIS)
                self.assertEqual(champs_sheet(*contexte, partant | {'id_pmu': 'autre'}, depart,
                                              horloge.now.return_value), {})
                # Une fiche ciblée ne fournit un avis pré-départ que pour la course déjà rapprochée.
                with patch('pmu_geny.historiques_incrementaux.course_geny_connue', return_value='GENY-123456'):
                    self.assertTrue(capturer(cache, partant, rapport | {
                        'url_fiche': rapport['url_fiche'] + '/course/123456',
                        'fin_utc': '2026-12-03T17:10:00+00:00',
                    }, html=HTML.replace('Apte à ce parcours.', 'Confirmé sur le parcours.')))


    def test_capture_structure_partielle_completee_par_cartouche_sans_confondre_course(self):
        with tempfile.TemporaryDirectory() as dossier:
            cache = Path(dossier)
            horse = {'engagement': '2026-12-04_R1C1', 'numero': '8', 'nom': 'Cheval Exemple',
                     'id_pmu': 'pmu8'}
            rapport = {'identite_verifiee': True, 'geny': {'id': '12345', 'nom': 'Cheval Exemple'},
                       'dossier': dossier, 'url_fiche': 'https://www.geny.com/cheval/12345-cheval-exemple',
                       'fin_utc': '2026-12-03T17:00:00+00:00'}
            course = {'depart': '2026-12-04T17:23:00+00:00', 'hippodrome': CONTEXTE['hippodrome']}
            depart = datetime.fromisoformat(course['depart'])
            contexte = (cache, horse['engagement'], '8')
            with patch('pmu_geny.sync_google_sheets.course_info', return_value=course), \
                 patch('pmu_geny.avis_geny.extraire_fiche_structuree',
                       return_value={COLONNES[0]: 'Favori'}):
                mauvaise = HTML.replace('R1C1', 'R1C2')
                self.assertTrue(capturer(cache, horse, rapport, html=mauvaise))
                obs = datetime.fromisoformat('2026-12-03T18:00:00+00:00')
                self.assertEqual(champs_sheet(*contexte, horse, depart, obs), {COLONNES[0]: 'Favori'})
                self.assertFalse(capturer(cache, horse, rapport, html=HTML.replace('Favori', 'Outsider')))
                self.assertTrue(capturer(cache, horse, rapport, html=HTML))
                self.assertEqual(champs_sheet(*contexte, horse, depart, obs), AVIS)
                self.assertEqual(rapport['avis_geny_lu'], 'SOURCE_STRUCTUREE_ET_CARTOUCHE')

    def test_rejeu_archive_par_partant_sans_requete(self):
        with tempfile.TemporaryDirectory() as dossier:
            cache = Path(dossier)
            (cache / 'partants_actuels').mkdir()
            (cache / 'partants_actuels' / '2026-12-04_R1C1.json').write_text(
                json.dumps({'chevaux': {'8': {'nom': 'Cheval Exemple', 'statut_np': 'PARTANT'}}}),
                encoding='utf-8')
            chemin = cache / 'archive.zip'
            prefixe = 'resultats/incremental/cheval/123456789'
            rapport = {'identite_verifiee': True, 'geny': {'id': '12345', 'nom': 'Cheval Exemple'},
                       'dossier': f'{prefixe}/12345', 'fin_utc': '2026-12-03T17:00:00+00:00'}
            with ZipFile(chemin, 'w') as archive:
                archive.writestr(f'{prefixe}/tache.json', json.dumps(
                    {'engagement': '2026-12-04_R1C1', 'numero': '8', 'nom': 'Cheval Exemple'}))
                archive.writestr(f'{prefixe}/resultat.json', json.dumps(rapport))
                archive.writestr(f'{prefixe}/12345/historique_geny.json', json.dumps(
                    {'source_url': 'https://www.geny.com/cheval/12345-cheval-exemple'}))
                archive.writestr(f'{prefixe}/12345/diagnostic_geny.html', HTML)
            course = {'depart': '2026-12-04T17:23:00+00:00', 'hippodrome': CONTEXTE['hippodrome']}
            with patch('pmu_geny.sync_google_sheets.course_info', return_value=course), \
                 patch('pmu_geny.avis_geny.datetime') as horloge:
                horloge.now.return_value = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
                self.assertEqual(rejouer(cache, [chemin], '2026-12-05'), {})
                self.assertEqual(rejouer(cache, [chemin], '2026-12-04'),
                                 {'avis_ou_statuts_recuperes': 1})
                self.assertEqual(rejouer(cache, [chemin], '2026-12-04'),
                                 {'avis_absents_invalides_ou_deja_recuperes': 1})

    def test_publication_par_entete_deplace(self):
        entetes = canonical_headers(['Avis synthétisé', 'Clé course (technique)', 'Statut Geny', 'N°'])
        ligne = {'course_key': '2026-12-04|VINCENNES|R1C1', 'numero': '8'}
        _, modifications, nouvelles = plan_sheet(entetes, [ligne], {'ligne': {**ligne, **AVIS}},
                                                 'Courses & Prévisions')
        self.assertEqual(set(modifications), {(2, 1, 'Apte à ce parcours.'), (2, 3, 'Favori')})
        self.assertFalse(nouvelles)

    def test_cli_rejeu_marque_la_publication_en_preservant_la_file(self):
        from pmu_geny.historiques_incrementaux import QUEUE

        with tempfile.TemporaryDirectory() as dossier:
            cache = Path(dossier)
            queue = cache / QUEUE
            queue.parent.mkdir(parents=True)
            precedent = {'version': 1, 'chevaux': {'12345': {'sync': 'A_FAIRE'}}, 'sync_kpi': 'OK'}
            queue.write_text(json.dumps(precedent), encoding='utf-8')
            arguments = ['rejouer_avis_geny', '--cache', dossier, '--date', '2026-12-06',
                         '--persister', 'w02.zip']
            with patch('sys.argv', arguments), \
                 patch('pmu_geny.rejouer_avis_geny.rejouer', return_value={'avis_ou_statuts_recuperes': 1}), \
                 patch('pmu_geny.persistance_production.publier') as publier:
                rejouer_cli()
            self.assertEqual(json.loads(queue.read_text(encoding='utf-8')),
                             precedent | {'sync_kpi': 'A_REPRENDRE'})
            publier.assert_called_once_with(cache, chemins=('avis_geny', QUEUE),
                                            message='PMU : rejeu des avis Geny archivés')
