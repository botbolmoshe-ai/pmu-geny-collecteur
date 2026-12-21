import os
import tempfile,unittest
from collections import Counter
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from pmu_geny import historiques_incrementaux as inc
from pmu_geny.preparation_prochaines import appliquer,autoriser_fond,decision_fond,evaluer

class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cache=Path(self.tmp.name);self.now=datetime(2026,11,16,12,tzinfo=timezone.utc)
        for day in ('2026-11-16','2026-11-17'):
            inc.ecrire(self.cache/'sources_pmu'/f'programme_{day}.json',
                       {'date_controle_utc':self.now.isoformat(),'programme':[]})
        inc.ecrire(self.cache/'etat_persistant.json',{'chevaux':{}})

    def course(self,code,depart,nom='Future'):
        day=depart[:10];p=self.cache/'sources_pmu'/f'programme_{day}.json'
        s=inc.lire(p);s['programme'].append({'code':code,'depart':depart});inc.ecrire(p,s)
        engagement=day+'_'+code
        mappings=inc.lire(self.cache/'orchestration/correspondances_geny.json')
        mappings[engagement]='GENY-1698706'
        inc.ecrire(self.cache/'orchestration/correspondances_geny.json',mappings)
        inc.ecrire(self.cache/'partants_actuels'/f'{engagement}.json',{'capture_utc':self.now.isoformat(),'chevaux':{'1':{
            'nom':nom,'statut_np':'PARTANT','age_ans':5,'sexe':'Femelle','gains_euros':1000,'ferrure':'D4'}}})
        inc.ecrire(self.cache/'pronostics'/f'{engagement}_direct.json',
                   {'calcul_utc':self.now.isoformat(),'top3':[{'numero':n} for n in (1,2,3)]})
        return engagement,engagement+'_1'

    def state(self,engagement,key):
        h={'nom':'Future','engagement':engagement,'numero':'1','vu_utc':self.now.isoformat(),
           'course_url':'https://www.geny.com/course/1698706/partants-pronostics',
           'motif_actualisation':'HISTORIQUE_ABSENT_OU_NON_DATE'}
        return {'version':1,'passage_utc':self.now.isoformat(),'chevaux':{key:h}}

    def test_preparation_relit_une_fois_les_archives_et_conserve_les_ambiguites(self):
        premier, _ = self.course('R1C1', '2026-11-16T18:00:00+01:00')
        deuxieme, _ = self.course('R1C2', '2026-11-16T19:00:00+01:00')
        troisieme, _ = self.course('R1C3', '2026-11-17T18:00:00+01:00', nom='Unique')
        inc.ecrire(self.cache/'etat_persistant.json', {'chevaux': {'123456': {'nom': 'Future'}}})
        etat = {'chevaux': {
            'a': {'engagement': premier, 'numero': 1, 'nom': 'future'},
            'b': {'engagement': premier, 'numero': '1', 'nom': 'Fûture'},
            'c': {'engagement': deuxieme, 'numero': 1, 'nom': 'Future'},
            'd': {'engagement': troisieme, 'numero': 1, 'nom': 'Unique'},
        }}
        with patch.object(inc, 'lire', wraps=inc.lire) as lecture, patch.object(
                inc, 'capture_valide', return_value={'extrait_utc': self.now.isoformat(), 'performances': []}
        ) as capture:
            rapport = evaluer(self.cache, self.now, etat)
            capture.assert_called_once_with(self.cache, '123456')
            nb = Counter(appel.args[0].name for appel in lecture.call_args_list)
            self.assertEqual(nb['correspondances_geny.json'], 1)
            self.assertEqual(nb['2026-11-16.json'], 1)
        par_course = {x['engagement']: x for x in rapport['engagements']}
        self.assertIsNone(par_course[premier]['cle_file'])
        self.assertEqual(par_course[deuxieme]['cle_file'], 'c')
        self.assertEqual(par_course[troisieme]['cle_file'], 'd')
        self.assertTrue(par_course[premier]['historique_complet'])
        self.assertFalse(par_course[troisieme]['historique_complet'])

    def test_cheval_encore_a_courir_avant_tous_les_anciens(self):
        e,k=self.course('R1C8','2026-11-16T18:00:00+01:00');s=self.state(e,k)
        s['chevaux']['ancien']={**s['chevaux'][k],'engagement':'2026-11-16_R1C1'}
        appliquer(self.cache,s,self.now)
        self.assertEqual(inc.prochaine_tache(s,self.now,{}),(k,'COLLECTE'))
        self.assertEqual(inc.prochaine_tache(s,self.now,{('COLLECTE',k):1}),(None,'TERMINE'))
        self.assertIsNotNone(autoriser_fond(self.cache,self.now))

    def test_carriere_complete_non_relue_sur_age_seul_mais_ecart_prioritaire(self):
        engagement, key = self.course('R1C1', '2026-11-16T18:00:00+01:00')
        state = self.state(engagement, key)
        horse = state['chevaux'][key]
        horse['id'] = '123456'
        extrait = (self.now - timedelta(days=4)).isoformat()
        with patch.object(inc, 'capture_valide', return_value={'extrait_utc': extrait, 'performances': []}):
            appliquer(self.cache, state, self.now)
            self.assertEqual(horse['motif_actualisation'], '')
            self.assertEqual(inc.prochaine_tache(state, self.now, {}, phase='acquisition'), (None, 'TERMINE'))
            horse.update(historique_complet_au_utc=extrait,
                         derniere_course_officielle_utc=(self.now - timedelta(days=1)).isoformat(),
                         couverture_derniere_sortie_pmu='ECART')
            appliquer(self.cache, state, self.now)
            self.assertEqual(horse['motif_actualisation'], 'ECART_SORTIE_PMU_GENY')
            self.assertEqual(inc.prochaine_tache(state, self.now, {}, phase='acquisition'), (key, 'COLLECTE'))

    def test_partants_tardifs_des_jalons_integrent_la_file_geny(self):
        tardive, cle = self.course('R1C7', '2026-11-16T22:16:00+01:00')
        apres_23h, _ = self.course('R1C8', '2026-11-16T23:10:00+01:00', nom='Après le créneau de collecte')
        self.course('R5C1', '2026-11-16T22:00:00+01:00', nom='Hors sélection')
        path = self.cache / 'sources_pmu/programme_2026-11-16.json'
        programme = inc.lire(path)
        programme['inventaire_reunions'] = [
            {**c, 'top3_attendu': False, 'priorite_metier': 'P1' if c['code'].startswith('R1') else None}
            for c in programme['programme']
        ]
        programme['programme'] = []
        inc.ecrire(path, programme)
        state = inc.alimenter(self.cache, self.now, sauvegarder=False)
        state['passage_utc'] = self.now.isoformat()
        appliquer(self.cache, state, self.now, inclure_avis=True)
        self.assertEqual(inc.prochaine_tache(state, self.now, {}), (cle, 'COLLECTE'))
        self.assertNotIn('avis_geny_a_collecter', state['chevaux'][cle])
        self.assertEqual(set(state['preparation_prochaines_courses']['couverture_avis_geny']), {tardive, apres_23h})

    def test_prochains_departs_priment_et_w03_peut_filtrer_les_historiques_manquants(self):
        self.now = self.now.replace(hour=1)
        for day in ('2026-11-16', '2026-11-17'):
            inc.ecrire(self.cache / 'sources_pmu' / f'programme_{day}.json',
                       {'date_controle_utc': self.now.isoformat(), 'programme': []})
        early, early_key = self.course('R1C2', '2026-11-16T09:00:00+01:00')
        late, late_key = self.course('R1C1', '2026-11-16T18:00:00+01:00', nom='Plus tard')
        _, next_key = self.course('R3C1', '2026-11-17T09:00:00+01:00', nom='Demain')
        for engagement in (early, late):
            (self.cache / 'pronostics' / f'{engagement}_direct.json').unlink()
        state = inc.alimenter(self.cache, self.now, sauvegarder=False)
        state['passage_utc'] = self.now.isoformat()
        appliquer(self.cache, state, self.now, nocturne=True)
        self.assertEqual(inc.prochaine_tache(state, self.now, {}), (early_key, 'COLLECTE'))
        # Cas de production : une carrière 82/82, mais une sortie plus récente à rapprocher.
        cheval_ancien = state['chevaux'][early_key]
        cheval_ancien.update(
            historique_complet_au_utc=(self.now - timedelta(days=4)).isoformat(),
            derniere_course_officielle_utc=(self.now - timedelta(days=2)).isoformat(),
            nombre_performances=82, nombre_annonce_geny=82,
        )
        cheval_ancien['motif_actualisation'] = inc.actualisation_requise(cheval_ancien, self.now)
        self.assertEqual(cheval_ancien['motif_actualisation'], 'PUBLICATION_GENY_EN_ATTENTE')
        self.assertEqual(inc.prochaine_tache(state, self.now, {}), (late_key, 'COLLECTE'))
        self.assertEqual(inc.prochaine_tache(state, self.now, {}, manquants_seulement=True),
                         (late_key, 'COLLECTE'))
        attempts = {('COLLECTE', early_key): 1, ('COLLECTE', late_key): 1}
        self.assertEqual(inc.prochaine_tache(state, self.now, attempts), (next_key, 'COLLECTE'))
        attempts = {('COLLECTE', late_key): 1, ('COLLECTE', next_key): 1}
        self.assertEqual(inc.prochaine_tache(state, self.now, attempts), (early_key, 'COLLECTE'))
        # Une sortie officielle ne doit pas perdre son rang face à une relecture 72 h.
        cheval_ancien['motif_actualisation'] = 'VERIFICATION_PERIODIQUE'
        state['chevaux'][late_key].update(
            historique_complet_au_utc=cheval_ancien['historique_complet_au_utc'],
            derniere_course_officielle_utc=cheval_ancien['derniere_course_officielle_utc'],
            couverture_derniere_sortie_pmu='ECART',
            motif_actualisation='ECART_SORTIE_PMU_GENY',
        )
        self.assertEqual(inc.prochaine_tache(state, self.now, {('COLLECTE', next_key): 1}),
                         (late_key, 'COLLECTE'))
        self.assertEqual(decision_fond(self.cache, self.now, nocturne=True)['motif'],
                         'HISTORIQUE_PARTANT_MANQUANT')
        self.assertEqual(decision_fond(self.cache, self.now.replace(hour=6), nocturne=True)['motif'],
                         'HISTORIQUE_PARTANT_MANQUANT')
        for key in (early_key, late_key, next_key):
            state['chevaux'][key]['prochain_essai_utc'] = (self.now + timedelta(hours=1)).isoformat()
        inc.ecrire(self.cache / inc.QUEUE, state)
        self.assertTrue(decision_fond(self.cache, self.now, nocturne=True)['autorise'])

    def test_fond_nocturne_peut_avancer_si_seule_une_actualisation_reste(self):
        self.now = self.now.replace(hour=20)
        self.course('R1C1', '2026-11-17T18:00:00+01:00')
        with patch.object(inc, 'actualisation_requise', return_value='VERIFICATION_PERIODIQUE'):
            decision = decision_fond(self.cache, self.now, nocturne=True)
        self.assertTrue(decision['autorise'])
        self.assertEqual(decision['motif'], 'CRENEAU_LIBRE_ENTRE_PARTANTS')

    def test_rattrapage_dedie_partage_son_budget_entre_partants_et_stock(self):
        from pmu_geny import rattrapage_historiques as back

        prioritaire = {'collecte_cycle': {'carrieres_completes_distinctes': 1,
                                         'performances_ajoutees_et_confirmees_sheets': 2},
                       'motif_fin_passage': 'TERMINE',
                       'preparation_prochaines_courses': {'couverture_par_jour': {}}}
        stock = {'chevaux': {}, 'statut': 'EN_COURS', 'inventaire_id': 'test', 'bilan': {},
                 'phase_reprise': 'CARRIERES_MANQUANTES', 'motif_fin_passage': 'BUDGET_TEMPS_ATTEINT'}
        with patch('sys.argv', ['rattrapage', '--cache', str(self.cache), '--publier', '--nocturne', '--dedie']), \
             patch.dict(os.environ, {'GOOGLE_SHEETS_ID': 'test', 'GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON': '{}'}), \
             patch.object(back, 'priorite_production', return_value=None), \
             patch('pmu_geny.echeances_production.motif_pause_collecte_nocturne', return_value=None), \
             patch('pmu_geny.preparation_prochaines.autoriser_fond', side_effect=['HISTORIQUE_PARTANT_MANQUANT', None, None]), \
             patch.object(back.time, 'monotonic', side_effect=[0, 0, 600, 600]), \
             patch.object(back, 'preparer', return_value=stock), patch.object(back, 'persister_etat'), \
             patch('pmu_geny.resolution_identites_courses.passage', return_value=False), \
             patch('pmu_geny.moteur_sheets.SynchroniseurSheets', **{'return_value.inventaire_rattrapage.return_value': {}}), \
             patch.object(inc, 'checkpoint_distant'), \
             patch.object(inc, 'run', side_effect=[prioritaire, stock]) as collecter:
            back.main()
        premiere, seconde = [appel.kwargs for appel in collecter.call_args_list]
        self.assertTrue(premiere['manquants_seulement'])
        self.assertTrue(premiere['prochains_depart'])
        self.assertEqual(premiere['max_minutes'], 30)
        self.assertEqual(seconde['mode'], 'rattrapage')
        self.assertEqual(seconde['max_minutes'], 20)

    def test_course_deja_partie_exclue_meme_si_jour_identique(self):
        e,k=self.course('R1C1','2026-11-16T12:00:00+01:00');s=self.state(e,k)
        appliquer(self.cache,s,self.now)
        self.assertEqual(inc.prochaine_tache(s,self.now,{}),(None,'TERMINE'))

    def test_prochain_engagement_le_plus_proche_pour_un_id_unique(self):
        a,k=self.course('R1C8','2026-11-16T18:00:00+01:00')
        b,_=self.course('R3C1','2026-11-17T14:00:00+01:00')
        s=self.state(b,'123456');s['chevaux']['123456']['id']='123456'
        inc.ecrire(self.cache/'etat_persistant.json',{'chevaux':{'123456':{'nom':'Future'}}})
        appliquer(self.cache,s,self.now)
        self.assertEqual(s['chevaux']['123456']['engagement'],a)

    def test_fond_utilise_attente_locale_puis_cede_des_reessai_possible(self):
        e,k=self.course('R1C8','2026-11-16T18:00:00+01:00');s=self.state(e,k)
        s['chevaux'][k]['prochain_essai_utc']=(self.now+timedelta(hours=6)).isoformat()
        inc.ecrire(self.cache/inc.QUEUE,s)
        decision=decision_fond(self.cache,self.now)
        self.assertTrue(decision['autorise'])
        self.assertFalse(decision['preparation_complete'])
        self.assertEqual(decision['motif'],'CRENEAU_LIBRE_ENTRE_PARTANTS')
        s['chevaux'][k]['prochain_essai_utc']=self.now.isoformat()
        inc.ecrire(self.cache/inc.QUEUE,s)
        self.assertEqual(autoriser_fond(self.cache,self.now),'PARTANT_PRIORITAIRE_DISPONIBLE')

    @patch.object(inc, 'actualisation_requise', return_value='VERIFICATION_PERIODIQUE')
    def test_creneau_borne_respecte_le_jalon_et_la_cadence(self, _actualisation):
        self.course('R1C8', '2026-11-16T18:00:00+01:00')
        inc.ecrire(self.cache/'orchestration/production_etat.json',
                   {'dernier_global_publie_utc':self.now.isoformat()})
        decision = decision_fond(self.cache, self.now, reserve=True)
        self.assertTrue(decision['creneau_reserve'])
        inc.ecrire(self.cache/'rattrapage_historiques/etat.json',
                   {'dernier_creneau_reserve_utc':self.now.isoformat()})
        self.assertEqual(decision_fond(self.cache, self.now, reserve=True)['motif'],
                         'PARTANT_PRIORITAIRE_DISPONIBLE')
        inc.ecrire(self.cache/'rattrapage_historiques/etat.json', {})
        self.assertFalse(decision_fond(self.cache, self.now+timedelta(minutes=55), reserve=True)['autorise'])

    def attente(self,minutes=360):
        e,k=self.course('R1C8','2026-11-16T18:00:00+01:00')
        s=self.state(e,k)
        s['chevaux'][k]['prochain_essai_utc']=(self.now+timedelta(minutes=minutes)).isoformat()
        inc.ecrire(self.cache/inc.QUEUE,s)
        return e,k,s

    def test_attente_jour_ne_masque_pas_un_partant_disponible_demain(self):
        self.attente()
        e,k=self.course('R3C1','2026-11-17T14:00:00+01:00',nom='Demain')
        d=decision_fond(self.cache,self.now)
        self.assertFalse(d['autorise'])
        self.assertEqual(d['tache_prioritaire'],{'cle':k,'action':'COLLECTE'})

    def test_reprise_prioritaire_imminente_garde_le_creneau(self):
        e,k,s=self.attente(minutes=5)
        self.assertEqual(autoriser_fond(self.cache,self.now),'REPRISE_PARTANT_PRIORITAIRE_IMMINENTE')
        s['chevaux'][k]['prochain_essai_utc']=(self.now+timedelta(minutes=7)).isoformat()
        inc.ecrire(self.cache/inc.QUEUE,s)
        self.assertIsNone(autoriser_fond(self.cache,self.now))

    def test_pause_globale_respectee_depuis_journal_et_les_deux_files(self):
        e,k,s=self.attente()
        for code in ('403','429'):
            with self.subTest(code=code):
                inc.ecrire(self.cache/'etat_persistant.json',{'chevaux':{},
                    'dernier_blocage_geny':{'utc':(self.now-timedelta(minutes=5)).isoformat(),'code':code}})
                self.assertEqual(autoriser_fond(self.cache,self.now),'COOLDOWN_GENY_GLOBAL')
        inc.ecrire(self.cache/'etat_persistant.json',{'chevaux':{},
            'dernier_blocage_geny':{'utc':(self.now-timedelta(minutes=31)).isoformat(),'code':'403'}})
        self.assertIsNone(autoriser_fond(self.cache,self.now))
        inc.ecrire(self.cache/'etat_persistant.json',{'chevaux':{}})
        for queue in (inc.QUEUE,Path('rattrapage_historiques/etat.json')):
            with self.subTest(queue=str(queue)):
                data=inc.lire(self.cache/queue,s)
                data['prochain_acces_geny_utc']=(self.now+timedelta(minutes=1)).isoformat()
                inc.ecrire(self.cache/queue,data)
                self.assertEqual(autoriser_fond(self.cache,self.now),'COOLDOWN_GENY_GLOBAL')
                data.pop('prochain_acces_geny_utc');inc.ecrire(self.cache/queue,data)
        self.assertIsNone(autoriser_fond(self.cache,self.now))

    def test_publication_en_attente_ne_reserve_pas_un_creneau_geny(self):
        engagement, cle = self.course('R1C8', '2026-11-16T18:00:00+01:00')
        state = self.state(engagement, cle)
        cheval = state['chevaux'][cle]
        cheval.update(sync='A_FAIRE', prochain_essai_utc=(self.now + timedelta(minutes=5)).isoformat())

        for delai in (0, 10):
            with self.subTest(delai=delai):
                cheval['prochaine_sync_utc'] = (self.now + timedelta(minutes=delai)).isoformat()
                inc.ecrire(self.cache / inc.QUEUE, state)
                decision = decision_fond(self.cache, self.now)
                self.assertTrue(decision['autorise'])
                self.assertFalse(decision['preparation_complete'])
                self.assertEqual(inc.lire(self.cache / inc.QUEUE)['chevaux'][cle]['sync'], 'A_FAIRE')

        _, autre = self.course('R3C1', '2026-11-17T14:00:00+01:00', nom='Demain')
        decision = decision_fond(self.cache, self.now)
        self.assertEqual(decision['tache_prioritaire'], {'cle': autre, 'action': 'COLLECTE'})
        self.assertFalse(decision['autorise'])

    def test_attente_locale_visibilite_du_diagnostic_sans_bloquer_le_fond(self):
        e,k,s=self.attente()
        path=self.cache/'partants_actuels'/f'{e}.json';profile=inc.lire(path)
        old={**profile,'capture_utc':(self.now-timedelta(hours=7)).isoformat()}
        inc.ecrire(path,old)
        decision = decision_fond(self.cache, self.now)
        self.assertTrue(decision['autorise'])
        self.assertFalse(decision['preparation_complete'])
        inc.ecrire(path,profile)
        (self.cache/'pronostics'/f'{e}_direct.json').unlink()
        decision = decision_fond(self.cache, self.now)
        self.assertTrue(decision['autorise'])
        self.assertFalse(decision['preparation_complete'])

    def test_observation_du_creneau_ne_modifie_aucun_fichier_source(self):
        self.attente()
        before={str(p):p.read_bytes() for p in self.cache.rglob('*') if p.is_file()}
        self.assertIsNone(autoriser_fond(self.cache,self.now))
        after={str(p):p.read_bytes() for p in self.cache.rglob('*') if p.is_file()}
        self.assertEqual(before,after)

    def test_absence_prevision_ne_bloque_pas_enrichissement_des_partants_prepares(self):
        e,k=self.course('R1C8','2026-11-16T18:00:00+01:00');s=self.state(e,k)
        (self.cache/'pronostics'/f'{e}_direct.json').unlink()
        appliquer(self.cache,s,self.now)
        self.assertEqual(inc.prochaine_tache(s,self.now,{}),(k,'COLLECTE'))
        self.assertFalse(s['preparation_prochaines_courses']['pret'])
        self.assertIn('PREVISION_PRELIMINAIRE_ABSENTE',
                      [b['motif'] for b in s['preparation_prochaines_courses']['blocages']])

    def test_collecte_possible_si_ferrure_absente_avec_identite_pmu(self):
        e,k=self.course('R1C8','2026-11-16T18:00:00+01:00');s=self.state(e,k)
        path=self.cache/'partants_actuels'/f'{e}.json'
        data=inc.lire(path);data['chevaux']['1']['ferrure']='';inc.ecrire(path,data)
        appliquer(self.cache,s,self.now)
        self.assertEqual(inc.prochaine_tache(s,self.now,{}),(k,'COLLECTE'))
        self.assertFalse(s['preparation_prochaines_courses']['pret'])

    def test_collecte_interdite_si_profil_pmu_perime(self):
        e,k=self.course('R1C8','2026-11-16T18:00:00+01:00');s=self.state(e,k)
        path=self.cache/'partants_actuels'/f'{e}.json'
        data=inc.lire(path);data['capture_utc']=(self.now-timedelta(hours=7)).isoformat();inc.ecrire(path,data)
        appliquer(self.cache,s,self.now)
        self.assertEqual(inc.prochaine_tache(s,self.now,{}),(None,'TERMINE'))

    def test_fond_autorise_quand_preparation_et_historique_complets(self):
        e,k=self.course('R1C8','2026-11-16T18:00:00+01:00');s=self.state(e,'123456')
        s['chevaux']['123456']['id']='123456'
        inc.ecrire(self.cache/'etat_persistant.json',{'chevaux':{'123456':{'nom':'Future'}}})
        from test_v26_incremental_offline import doc
        inc.ecrire(self.cache/'historiques/123456/historique_geny.json',doc(self.now))
        inc.ecrire(self.cache/inc.QUEUE,s)
        self.assertIsNone(autoriser_fond(self.cache,self.now))
        (self.cache/'sources_pmu/programme_2026-11-17.json').write_text('{}')
        self.assertIsNone(autoriser_fond(self.cache,self.now))

    def test_fond_differe_avant_toute_lecture_sheets(self):
        from unittest.mock import patch
        from pmu_geny import rattrapage_historiques as back
        import os
        inc.ecrire(self.cache/back.QUEUE,{'chevaux':{'old':{'nom':'Ancien'}}})
        with patch('sys.argv',['rattrapage','--cache',str(self.cache),'--publier']), \
             patch.dict(os.environ,{'GOOGLE_SHEETS_ID':'test','GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON':'{}'}), \
             patch.object(back,'priorite_production',return_value=None), \
             patch('pmu_geny.echeances_production.besoin_pmu',return_value=None), \
             patch('pmu_geny.preparation_prochaines.autoriser_fond',return_value='PREPARATION_INCOMPLETE'), \
             patch('pmu_geny.moteur_sheets.SynchroniseurSheets') as engine, \
             patch.object(inc,'checkpoint_distant') as checkpoint:
            back.main()
        engine.assert_not_called();checkpoint.assert_called_once()
        deferred = inc.lire(self.cache/back.QUEUE)
        self.assertEqual(deferred['motif_ordonnancement'], 'PREPARATION_INCOMPLETE')
        self.assertNotIn('motif_fin_passage', deferred)

    def test_nuit_un_echec_sheets_differe_ne_bloque_pas_le_stock(self):
        from datetime import timedelta
        inc.ecrire(self.cache/inc.QUEUE, {'version': 1, 'chevaux': {'123456': {
            'sync': 'A_FAIRE', 'prochaine_sync_utc': (self.now + timedelta(hours=1)).isoformat(),
        }}})
        self.assertIsNone(autoriser_fond(self.cache, self.now, nocturne=True))

    def test_publication_locale_autorisee_quand_geny_est_en_pause(self):
        from unittest.mock import patch
        from pmu_geny import rattrapage_historiques as back
        import os

        state = {'chevaux': {'old': {'nom': 'Ancien', 'sync': 'A_FAIRE'}}}
        resultat_local = {**state, 'motif_fin_passage': 'SYNCHRONISATION_SEULE',
                          'collecte_cycle': {'requetes_http_geny': 0}}
        inc.ecrire(self.cache / back.QUEUE, state)
        inc.ecrire(self.cache / back.INVENTAIRE, {'instantane': True})
        with patch('sys.argv', ['rattrapage', '--cache', str(self.cache), '--publier']), \
             patch.dict(os.environ, {'GOOGLE_SHEETS_ID': 'test', 'GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON': '{}'}), \
             patch.object(back, 'priorite_production', return_value=None), \
             patch.object(back, 'preparer', return_value=state), \
             patch('pmu_geny.echeances_production.besoin_pmu', return_value=None), \
             patch('pmu_geny.preparation_prochaines.autoriser_fond', return_value='COOLDOWN_GENY_GLOBAL'), \
             patch.object(inc, 'checkpoint_distant'), \
             patch.object(inc, 'run', return_value=resultat_local) as run:
            back.main()
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs['max_chevaux'], 0)
        self.assertTrue(run.call_args.kwargs['publier'])
        self.assertIn('stop_requested', run.call_args.kwargs)
        persisted = inc.lire(self.cache / back.QUEUE)
        self.assertEqual(persisted['motif_fin_passage'], 'SYNCHRONISATION_SEULE')
        self.assertEqual(persisted['motif_ordonnancement'], 'COOLDOWN_GENY_GLOBAL')


    def test_alerte_consecutive_ignore_priorite_pmu_pause_et_double_creneau(self):
        from datetime import timedelta
        from pmu_geny.rattrapage_historiques import suivre_creneau_nocturne

        def observe(previous, minutes, *, reason='BUDGET_TEMPS_ATTEINT', pause=None, progress=False):
            return suivre_creneau_nocturne(previous, self.now + timedelta(minutes=minutes),
                                           reason=reason, pause=pause, progress=progress)

        first = observe({}, 0)
        self.assertEqual(observe(first, 1)['consecutifs_sans_progression'], 1)
        second = observe(first, 30)
        warned = observe(second, 60)
        self.assertEqual(warned['consecutifs_sans_progression'], 3)
        self.assertTrue(warned['nouvelle_alerte'])
        self.assertFalse(observe(warned, 61)['nouvelle_alerte'])
        self.assertEqual(observe(second, 60, reason='ECHEANCE_PMU_PRIORITAIRE')['consecutifs_sans_progression'], 2)
        self.assertEqual(observe(second, 60, pause=self.now + timedelta(hours=2))['consecutifs_sans_progression'], 2)
        self.assertEqual(observe(second, 90)['consecutifs_sans_progression'], 3)
        self.assertEqual(observe(second, 1440)['consecutifs_sans_progression'], 1)
        progress = observe(second, 60, progress=True)
        self.assertEqual(observe(progress, 61)['consecutifs_sans_progression'], 0)
        blocked = observe(warned, 90, reason='COOLDOWN_GENY_GLOBAL')
        self.assertEqual(blocked['consecutifs_sans_progression'], 3)
        for minute in (120, 150, 180):
            blocked = observe(blocked, minute)
        self.assertEqual(blocked['consecutifs_sans_progression'], 6)
        self.assertFalse(blocked['nouvelle_alerte'])
        recovered = observe(blocked, 181, progress=True)
        self.assertFalse(recovered['alerte_emise'])
        for minute in (210, 240, 270):
            recovered = observe(recovered, minute)
        self.assertTrue(recovered['nouvelle_alerte'])
