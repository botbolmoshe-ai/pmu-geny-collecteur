"""Recette des profils, du TOP3 et de leur publication dans le registre."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dashboard.trot_analytics.profils import CRACK_CONFIRME, HAUT_POTENTIEL, PALETTE
from pmu_geny.echeances_production import lire, sauver
from pmu_geny.moteur_sheets import SynchroniseurSheets
from pmu_geny.profils_partants import (
    afficher_profils, detecter_crack, detecter_haut_potentiel, evaluer_profils, sorties_verifiees,
)
from pmu_geny.sync_google_sheets import source_rows
from pmu_geny.top3_independants_v22 import calculer
from test_v26_chaine_offline import Response, SheetsSession

NOW = datetime(2026, 11, 18, 10, tzinfo=timezone.utc)
COURSE = {'date': '2026-11-18', 'code': 'R1C1', 'depart': '2026-11-18T12:00:00+00:00',
          'hippodrome': 'Vincennes', 'discipline': 'TROT_ATTELE', 'distance_m': 2700,
          'nombre_declares': 4}


def historique(elite=False, rangs=('1', '2', '9', '8', '7', '5')):
    sorties = []
    for i, rang in enumerate(rangs):
        jour = date.fromisoformat(COURSE['date']) - timedelta(days=7 * (i + 1))
        groupe = ('Gr. I' if i == 0 else 'Gr. II') if elite and i < 2 else 'Gr. III'
        sorties.append({'date': jour.isoformat(), 'classement': rang, 'discipline': 'Attelé',
                        'distance_m': '2500', 'hippodrome': 'Vincennes',
                        'texte_source': f'{jour:%d/%m/%y} | Vincennes | Attelé | 2 500 | {groupe}'})
    return {'statut': 'COMPLET', 'extrait_utc': (NOW - timedelta(hours=1)).isoformat(),
            'source_url': 'https://www.geny.com/test', 'performances': sorties}


def liaison(document):
    return {'cheval_id': '1', 'methode': 'NOM_EXACT_UNIQUE', 'historique': document}


class TestProfils(unittest.TestCase):
    def test_libelles_explicitent_les_raisons_de_non_evaluation(self):
        commun = {
            'version_profils': 'trot-attele-v4', 'calcule_sur_releve_utc': NOW.isoformat(),
            'sorties_verifiees': 4, 'sorties_observees': 4,
        }
        court = 'Au moins six sorties récentes avec résultat interprétable sont requises'
        cases = (
            (False, False, None, None, 'Évalué · aucun profil confirmé'),
            (None, None, court, court, 'Historique trop court · 4/6 sorties'),
            (None, None, 'Historique pré-départ vérifié indisponible',
             'Historique pré-départ vérifié indisponible', 'Historique vérifié indisponible'),
            (None, None, 'Règles réservées au trot attelé',
             'Règles réservées au trot attelé', 'Hors périmètre · attelé uniquement'),
            (False, None, None, 'Âge PMU indisponible',
             'Évaluation partielle · haut potentiel non évalué'),
        )
        for crack, potentiel, motif_crack, motif_potentiel, attendu in cases:
            with self.subTest(attendu=attendu):
                libelle, indices = afficher_profils({
                    **commun, 'est_crack': crack, 'est_haut_potentiel': potentiel,
                    'motif_crack': motif_crack, 'motif_haut_potentiel': motif_potentiel,
                })
                self.assertEqual(libelle, '')
                self.assertIn(attendu, indices)
                if motif_potentiel:
                    self.assertIn(motif_potentiel, indices)

    def test_performeur_regulier_visible_dans_le_profil(self):
        signal = {
            'est_crack': False, 'est_haut_potentiel': False,
            'performeur_regulier': True, 'version_profils': 'trot-attele-v4',
            'calcule_sur_releve_utc': NOW.isoformat(),
            'sorties_verifiees': 12, 'sorties_observees': 12,
        }
        self.assertEqual(afficher_profils(signal)[0], 'Performeur régulier')

    def test_palmares_officiel_du_bon_identifiant_sans_modifier_le_signal(self):
        preuve = {
            'identifiant_historique': '2678896', 'nom': 'IDAO DE TILLARD',
            'version_profils': 'test', 'calcule_sur_releve_utc': '2026-12-13T10:00:00+00:00',
            'sorties_verifiees': 25, 'sorties_observees': 26, 'est_crack': None,
            'performeur_regulier': True,
        }
        libelle, indices = afficher_profils(preuve)
        self.assertEqual(libelle, 'Performeur régulier')
        self.assertIn('2024-01-28', indices)
        self.assertIn('2025-01-26', indices)
        self.assertIsNone(preuve['est_crack'])
        _, autres = afficher_profils({**preuve, 'identifiant_historique': '123456'})
        self.assertNotIn('Palmarès officiel', autres)

    def test_crack_par_gains_strictement_superieurs_au_seuil(self):
        preuve = {'gains_carriere_euros': 1_500_000, 'est_crack': None,
                  'est_haut_potentiel': True, 'haut_potentiel': 'preuve'}
        self.assertEqual(afficher_profils(preuve)[0], 'Haut potentiel')
        libelle, indices = afficher_profils({**preuve, 'gains_carriere_euros': 1_500_001})
        self.assertEqual(libelle, 'Crack confirmé')
        self.assertIn('gains carrière PMU', indices)
        self.assertIn('Haut potentiel : preuve', indices)
        self.assertIsNone(preuve['est_crack'])

    def test_carriere_sans_engagement_ni_distance_cible(self):
        from pmu_geny.profils_partants import evaluer_carriere
        doc = historique(True)
        signal = evaluer_carriere('1', 'Cheval', doc, 250_000, 5, NOW)
        self.assertTrue(signal['est_crack'])
        self.assertTrue(signal['est_haut_potentiel'])
        self.assertEqual(signal['version_profils'], 'trot-attele-v4-carriere')
        inconnu = evaluer_carriere('1', 'Cheval', doc, None, None, NOW)
        self.assertIsNone(inconnu['est_crack'])
        self.assertIsNone(inconnu['est_haut_potentiel'])
        futur = evaluer_carriere('1', 'Cheval', {**doc, 'extrait_utc':
            (NOW + timedelta(minutes=1)).isoformat()}, 250_000, 5, NOW)
        self.assertIsNone(futur['est_crack'])
        self.assertIsNone(futur['est_haut_potentiel'])
        self.assertEqual(futur['sorties_observees'], 0)

    def test_regles_independantes_et_distance(self):
        elite = sorties_verifiees(COURSE, liaison(historique(True)), NOW)
        potentiel = sorties_verifiees(COURSE, liaison(historique()), NOW)
        self.assertIn('Groupe I/II', detecter_crack(elite, 250_000))
        self.assertIsNone(detecter_crack(potentiel, 250_000))
        self.assertIn('hausse', detecter_haut_potentiel(potentiel, 5))
        self.assertIsNone(detecter_haut_potentiel(potentiel, 6))
        self.assertIsNotNone(detecter_haut_potentiel(elite, 5))
        loin = sorties_verifiees({**COURSE, 'distance_m': 3500}, liaison(historique()), NOW)
        self.assertIsNone(detecter_haut_potentiel(loin, 5))

    def test_gains_crack_et_taux_de_disqualification(self):
        fiabilite_limite = historique(True, ('1', '2', 'Dai', '8', '7', '5', '9', 'Di', 'Nc', 'Arr'))
        sorties = sorties_verifiees(COURSE, liaison(fiabilite_limite), NOW)
        for gains in (249_999.99, None, True, float('nan')):
            with self.subTest(gains=gains):
                self.assertIsNone(detecter_crack(sorties, gains))
        indices = detecter_crack(sorties, 250_000)
        self.assertIn('250 000 €', indices)
        self.assertIn('2 disq. sur 10', indices)
        self.assertIsNone(detecter_haut_potentiel(sorties, 5))
        fiabilite_limite['performances'][-1]['classement'] = 'Dpg'
        sorties = sorties_verifiees(COURSE, liaison(fiabilite_limite), NOW)
        self.assertIsNone(detecter_crack(sorties, 250_000))

    def test_potentiel_une_disqualification_admise_sur_dix_seulement(self):
        rangs = ('1', '2', 'Da', '8', '7', '5', 'Nc', 'Arr', 'Tb', '6')
        doc = historique(rangs=rangs)
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertIn('1 disq. sur 10', detecter_haut_potentiel(sorties, 5))
        self.assertIsNone(detecter_haut_potentiel(sorties[:9], 5))
        # Un résultat non interprétable dans la fenêtre ne prouve pas la fiabilité.
        doc['performances'][7]['classement'] = ''
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertIsNone(detecter_haut_potentiel(sorties, 5))

    def test_rendez_vous_groupes_espaces_et_fenetre_longue(self):
        doc = historique()
        for i, sortie in enumerate(doc['performances']):
            groupe = 'Groupe 3' if i == 0 else 'Gr. III' if i == 5 else 'Crse A'
            sortie['texte_source'] = sortie['texte_source'].rsplit(' | ', 1)[0] + f' | {groupe}'
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertIn('2 sorties en Groupe I–III', detecter_haut_potentiel(sorties, 5))
        doc['performances'][-1]['date'] = '2026-10-15'
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertIsNone(detecter_haut_potentiel(sorties, 5))
        doc = historique()
        for sortie in doc['performances']:
            sortie['texte_source'] = sortie['texte_source'].replace('Gr. III', 'Crse A')
        for jour in ('2026-06-18', '2026-03-30'):
            doc['performances'].append({**doc['performances'][-1], 'date': jour,
                                        'texte_source': 'Date | Vincennes | Attelé | 2 500 | Gr. III'})
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        # V4 : les deux sorties de groupe anciennes restent admissibles sur 730 jours.
        self.assertIn('2 sorties en Groupe I–III', detecter_haut_potentiel(sorties, 5))
        # En revanche, deux sorties au-delà de la fenêtre ne suffisent pas.
        for i, sortie in enumerate(doc['performances'][-2:]):
            sortie['date'] = (date.fromisoformat(COURSE['date']) - timedelta(days=731 + 40 * i)).isoformat()
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertIsNone(detecter_haut_potentiel(sorties, 5))
        doc['performances'][-2]['date'] = '2026-06-18'
        doc['performances'][-1]['date'] = '2026-03-30'
        doc['performances'][0]['texte_source'] = doc['performances'][0]['texte_source'].replace(
            'Crse A', 'Gr. II')
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertIsNotNone(detecter_haut_potentiel(sorties, 5))

    def test_carriere_longue_et_repos(self):
        doc = historique(True)
        for i, sortie in enumerate(doc['performances']):
            sortie['date'] = (date.fromisoformat(COURSE['date'])
                              - timedelta(days=500 + 40 * i)).isoformat()
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertEqual(len(sorties), 6)
        self.assertIsNotNone(detecter_crack(sorties, 250_000))
        self.assertIsNotNone(detecter_haut_potentiel(sorties, 5))
        signal = evaluer_profils(COURSE, liaison(doc),
            {'nom': 'Cheval', 'statut_np': 'PARTANT', 'age_ans': 5,
             'gains_euros': 250_000}, NOW)
        self.assertTrue(signal['rentree_apres_pause'])
        self.assertEqual(signal['jours_depuis_derniere_sortie'], 500)
        self.assertEqual(signal['profondeur_observee_jours'], 700)

    def test_limites_fenetres_distinctes(self):
        doc = historique(True)
        for i, sortie in enumerate(doc['performances']):
            sortie['date'] = (date.fromisoformat(COURSE['date'])
                              - timedelta(days=800 + 40 * i)).isoformat()
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertEqual(len(sorties), 6)
        self.assertIsNotNone(detecter_crack(sorties, 250_000))
        self.assertIsNone(detecter_haut_potentiel(sorties, 5))
        doc['performances'].append({**doc['performances'][0],
            'date': (date.fromisoformat(COURSE['date']) - timedelta(days=1096)).isoformat()})
        self.assertEqual(len(sorties_verifiees(COURSE, liaison(doc), NOW)), 6)

    def test_fuite_temporelle_et_discipline(self):
        doc = historique(True)
        for champ, valeur in (('extrait_utc', '2026-11-18T10:01:00+00:00'),
                              ('source_url', ''), ('extrait_utc', '2026-11-18T09:00:00')):
            self.assertEqual(sorties_verifiees(COURSE, liaison({**doc, champ: valeur}), NOW), [])
        self.assertEqual(sorties_verifiees({**COURSE, 'discipline': 'Monté'}, liaison(doc), NOW), [])
        self.assertEqual(sorties_verifiees(COURSE, {**liaison(doc), 'methode': 'NOM_AMBIGU'}, NOW), [])
        for jour in (COURSE['date'], '2026-11-19'):
            doc['performances'].append({**doc['performances'][0], 'date': jour})
        doc['performances'].append({**doc['performances'][0], 'date': '2026-11-17', 'discipline': 'Monté'})
        self.assertEqual(len(sorties_verifiees(COURSE, liaison(doc), NOW)), 6)

    def test_doublons_et_resultat_manquant(self):
        doc = historique(True)
        doc['performances'].append(doc['performances'][0].copy())
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertEqual(len(sorties), 6)
        self.assertIsNotNone(detecter_crack(sorties, 250_000))
        doc['performances'].append({**doc['performances'][0], 'classement': '3'})
        sorties = sorties_verifiees(COURSE, liaison(doc), NOW)
        self.assertIsNone(detecter_crack(sorties, 250_000))
        self.assertIsNone(detecter_haut_potentiel(sorties, 5))

    def test_etats_independants_et_historique_non_evaluable(self):
        profil = {'nom': 'Cheval', 'statut_np': 'PARTANT', 'age_ans': 6}
        signal = evaluer_profils(COURSE, liaison(historique(True)), profil, NOW)
        self.assertIsNone(signal['est_crack'])
        self.assertIs(signal['est_haut_potentiel'], False)
        self.assertEqual(signal['motif_crack'], 'Gains PMU indisponibles')
        self.assertEqual(signal['calcule_sur_releve_utc'], NOW.isoformat())
        self.assertEqual(signal['sorties_verifiees'], 6)
        signal = evaluer_profils(COURSE, liaison(historique(True)),
                                {**profil, 'gains_euros': 250_000, 'age_ans': 5},
                                NOW + timedelta(hours=2))
        self.assertIsNone(signal['est_crack'])
        self.assertIsNone(signal['est_haut_potentiel'])
        self.assertEqual(signal['sorties_verifiees'], 0)

    def test_publication_profils_sans_prevision_direct(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            day = COURSE['date']
            sauver(cache / f'sources_pmu/programme_{day}.json', {'programme': [COURSE]})
            fichier = cache / f'partants_actuels/{day}_R1C1.json'
            sauver(fichier, {'source': 'PMU_API_PARTICIPANTS', 'date': day,
                'course': 'R1C1', 'capture_utc': (NOW - timedelta(minutes=5)).isoformat(),
                'chevaux': {'1': {'nom': 'Cheval', 'statut_np': 'PARTANT',
                                  'age_ans': 5, 'gains_euros': 250_000}}})
            with patch('pmu_geny.liaison_chevaux_v22.etablir', return_value={'1': liaison(historique(True))}):
                lignes = list(source_rows(cache, now=NOW)['Courses & Prévisions'].values())
                self.assertEqual(lignes[0]['profil_partant'], 'Crack confirmé')
                self.assertIn('trot-attele-v4', lignes[0]['profil_partant_indices'])
                self.assertFalse(list((cache / 'pronostics').glob('*.json')))
                passe = list(source_rows(cache, now=NOW + timedelta(hours=3))['Courses & Prévisions'].values())
                self.assertFalse(passe[0].get('profil_partant'))

    def test_prevision_source_sheets_et_retrait(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            day = COURSE['date']
            sauver(cache / f'sources_pmu/programme_{day}.json', {'programme': [COURSE]})
            chevaux = [{'numPmu': i, 'nom': f'Cheval {i}', 'musique': '1a2a3a',
                        'nonPartant': False, 'age': 5,
                        'gainsParticipant': {'gainsCarriere': 25_000_000}}
                       for i in range(1, 5)]
            fichier_partants = cache / f'partants_actuels/{day}_R1C1.json'
            fichier_direct = cache / f'pronostics/{day}_R1C1_direct.json'
            sauver(fichier_partants, {'chevaux': {str(i): {'nom': f'Cheval {i}', 'statut_np': 'PARTANT'}
                                                 for i in range(1, 5)}})
            liens = {'3': liaison(historique()), '4': liaison(historique(True))}
            with patch('pmu_geny.liaison_chevaux_v22.etablir', return_value=liens), \
                 patch('pmu_geny.formes_contextuelles_v32.noter_partant', return_value={
                     'score': 3, 'source_forme': 'TEST', 'qualite': 'TEST',
                     'musique_exploitable': 1, 'historique_exploitable': 0}):
                calculer(cache, COURSE, {'participants': chevaux}, NOW)
                doc = lire(fichier_direct)
                self.assertEqual([h['numero'] for h in doc['top3']], [4, 3, 1])
                self.assertEqual(doc['version_profils'], 'trot-attele-v4')
                self.assertEqual(doc['profils_partants']['4']['gains_carriere_euros'], 250_000)
                signal = doc['profils_partants']['4']
                self.assertIs(signal['est_crack'], True)
                self.assertIs(signal['est_haut_potentiel'], True)
                self.assertEqual(signal['calcul_utc'], doc['calcul_utc'])
                lignes = {row['numero']: row for row in source_rows(cache)['Courses & Prévisions'].values()}
                self.assertEqual(lignes['4']['profil_partant'], 'Crack confirmé')
                self.assertEqual(lignes['3']['profil_partant'], 'Haut potentiel')
                self.assertIn('250 000 €', lignes['4']['profil_partant_indices'])
                self.assertIn('Haut potentiel : 2 podiums', lignes['4']['profil_partant_indices'])
                self.assertIn('https://www.geny.com/test', lignes['4']['profil_partant_indices'])
                self.assertIn('Groupe I–III', lignes['3']['profil_partant_indices'])
                self.assertEqual(lignes['1']['profil_partant'], '')
                # Un statut NP reçu entre deux calculs efface aussi le format.
                publication = lire(fichier_partants)
                publication['chevaux']['4']['statut_np'] = 'NON_PARTANT'
                sauver(fichier_partants, publication)
                lignes = {row['numero']: row for row in source_rows(cache)['Courses & Prévisions'].values()}
                self.assertEqual(lignes['4']['profil_partant'], '')
                chevaux[3]['nonPartant'] = True
                calculer(cache, COURSE, {'participants': chevaux}, NOW + timedelta(minutes=15))
                self.assertEqual([h['numero'] for h in lire(fichier_direct)['top3']], [3, 1, 2])
                self.assertTrue(list((cache / 'pronostics/versions').glob('*_direct_*.json')))
                avant = fichier_direct.read_bytes()
                calculer(cache, COURSE, {'participants': chevaux}, NOW + timedelta(hours=2))
                self.assertEqual(fichier_direct.read_bytes(), avant)


class TestMiseEnForme(unittest.TestCase):
    def test_formules_formats_idempotence_et_nouvelles_lignes(self):
        class Session(SheetsSession):
            def __init__(self):
                super().__init__()
                self.rules = []
                self.lignes = 100
                self.ecritures_formats = 0

            def get(self, url, **kwargs):
                response = super().get(url, **kwargs)
                for sheet in response.data.get('sheets', []):
                    if sheet['properties']['title'] == 'Courses & Prévisions':
                        sheet['conditionalFormats'] = self.rules.copy()
                        sheet['properties']['gridProperties']['rowCount'] = self.lignes
                return response

            def post(self, url, **kwargs):
                if url.endswith(':batchUpdate') and 'requests' in kwargs['json']:
                    appended = [request['appendCells'] for request in kwargs['json']['requests']
                                if 'appendCells' in request]
                    if appended:
                        self.lignes += sum(len(request['rows']) for request in appended)
                        return super().post(url, **kwargs)
                    for request in kwargs['json']['requests']:
                        item = request.get('addConditionalFormatRule')
                        if item:
                            self.rules.insert(item['index'], item['rule'])
                            self.ecritures_formats += 1
                        item = request.get('updateConditionalFormatRule')
                        if item:
                            self.rules[item['index']] = item['rule']
                            self.ecritures_formats += 1
                    return Response({})
                return super().post(url, **kwargs)

        tab = 'Courses & Prévisions'
        session = Session()
        session.tables[tab] = [['course_key', 'numero', 'Cheval', 'Profil du cheval'],
                               ['k', '1', 'Étoile', 'Crack']]
        for ancien in ('Crack', HAUT_POTENTIEL):
            session.rules.append({'ranges': [], 'booleanRule': {
                'condition': {'type': 'CUSTOM_FORMULA', 'values': [{'userEnteredValue': f'=$D2="{ancien}"'}]},
                'format': {'backgroundColorStyle': {'rgbColor': {'green': 1}}},
            }})
        source = {tab: {'k|1': {'course_key': 'k', 'numero': '1', 'profil_partant': 'Crack'}}}
        with tempfile.TemporaryDirectory() as tmp:
            engine = SynchroniseurSheets(Path(tmp), 'test', session=session)
            engine.synchroniser_tables(source, scope='TEST', allow_structure=True)
            engine.synchroniser_tables(source, scope='TEST', allow_structure=True)
            self.assertEqual(session.ecritures_formats, 2)
            session.tables[tab].extend([[''] for _ in range(98)])
            source[tab]['k|2'] = {'course_key': 'k', 'numero': '2', 'cheval': 'Junior',
                                  'profil_partant': 'Haut potentiel'}
            engine.synchroniser_tables(source, scope='TEST', allow_structure=True)
            self.assertEqual(session.ecritures_formats, 4)
            engine.synchroniser_tables(source, scope='TEST', allow_structure=True)
            self.assertEqual(session.ecritures_formats, 4)
        self.assertEqual(len(session.rules), 2)
        self.assertEqual(session.tables[tab][1][3], 'Crack')
        for rule, (statut, (fond, texte, _)) in zip(session.rules, PALETTE.items()):
            self.assertEqual([r['startColumnIndex'] for r in rule['ranges']], [2, 3])
            self.assertEqual([r['endRowIndex'] for r in rule['ranges']], [101, 101])
            condition = rule['booleanRule']['condition']
            formule = condition['values'][0]['userEnteredValue']
            if statut == CRACK_CONFIRME:
                self.assertIn('Crack confirmé + Haut potentiel', formule)
                self.assertIn('=$D2="Crack"'.removeprefix('='), formule)
            else:
                self.assertEqual(formule, f'=$D2="{statut}"')
            styles = rule['booleanRule']['format']
            for rgb, hexa in ((styles['backgroundColorStyle']['rgbColor'], fond),
                              (styles['textFormat']['foregroundColorStyle']['rgbColor'], texte)):
                self.assertEqual('#' + ''.join(f'{round(rgb[c] * 255):02x}'
                                             for c in ('red', 'green', 'blue')), hexa)
            self.assertTrue(styles['textFormat']['bold'])
