import json
from datetime import datetime,timedelta,timezone
from pathlib import Path
import tempfile
import unittest
from pmu_geny import liens_geny_course as liens
from pmu_geny import historiques_incrementaux as inc


class LiensTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cache=Path(self.tmp.name);self.out=self.cache/'diagnostic';self.out.mkdir()
        self.now=datetime(2026,11,17,9,tzinfo=timezone.utc)
        self.engagement='2026-11-17_R3C1';self.url='https://www.geny.com/course/1698831/partants-pronostics'
        self.horse={'engagement':self.engagement,'numero':'1','nom':'Opera Wood','course_url':self.url}

    def rows(self):
        return [{'index':i,'cells':[str(i),'','Opera Wood' if i==1 else 'Open Oam','X'],
            'html':f'<tr><td>{i}</td><td></td><td><a href="/cheval/{2895698+i}">{name}</a></td><td>X</td></tr>'}
            for i,name in [(1,'Opera Wood'),(2,'Open Oam')]]

    def extraire(self,rows=None,html=''):
        return liens.extraire(self.rows() if rows is None else rows,html,self.engagement,self.url,self.now.isoformat())

    def memoriser(self,proof):
        inc.ecrire(self.out/'liens_course.json',proof)
        liens.memoriser(self.cache,self.horse,self.out)

    def test_un_tableau_deja_charge_resout_deux_chevaux_sans_ouvrir_leurs_fiches(self):
        proof=self.extraire();self.assertEqual(len(proof['chevaux']),2)
        self.memoriser(proof)
        link=liens.pour_cheval(self.cache,self.engagement,'2','OPEN OAM',self.now,self.url)
        self.assertEqual(link['id'],'2895700')
        self.assertNotIn('historique_complet_au_utc',link)

    def test_w02_partage_les_identites_collectives_meme_sans_avis(self):
        from pmu_geny.avis_geny import capturer_course

        query = {'queryKey': ['course', 1698831, 'withPartants'],
                 'state': {'status': 'success', 'data': {
                     'dateReunion': self.engagement[:10],
                     'course': {'id': 1698831, 'participants': [
                         {'numero': 1, 'cheval': {'id': 2895699, 'nom': 'Opera Wood'}},
                         {'numero': 2, 'cheval': {'id': 2895700, 'nom': 'Open Oam'}},
                     ]}}}}
        html = '<script>self.__next_f.push('+json.dumps([1, '1:'+json.dumps(query)])+')</script>'
        (self.out/'diagnostic_course_avis.html').write_text(html, encoding='utf-8')
        inc.ecrire(self.cache/'partants_actuels'/f'{self.engagement}.json', {'chevaux': {
            '1': {'nom': 'Opera Wood', 'statut_np': 'PARTANT'},
            '2': {'nom': 'Autre cheval', 'statut_np': 'PARTANT'},
        }})
        travail = {**self.horse, 'hippodrome_avis': 'Vincennes',
                   'depart_a_venir_utc': (self.now + timedelta(hours=2)).isoformat()}
        rapport = {'dossier': str(self.out), 'course_verifiee': True, 'fin_utc': self.now.isoformat()}
        self.assertEqual(capturer_course(self.cache, travail, rapport), 0)
        self.assertEqual(rapport['avis_geny_lu'], 'COURSE_SANS_AVIS_INTERPRETABLE')
        self.assertEqual(liens.pour_cheval(self.cache, self.engagement, '1', 'Opera Wood',
                                           self.now, self.url)['id'], '2895699')
        self.assertIsNone(liens.pour_cheval(self.cache, self.engagement, '2', 'Open Oam',
                                           self.now, self.url))

    def test_suffixe_danois_confirme_uniquement_par_la_nationalite(self):
        from pmu_geny.liaison_chevaux_v22 import nom_geny_concordant

        self.assertTrue(nom_geny_concordant('INDY BOY (DEN)', {'nom': 'Indy Boy', 'nationalite_geny': 'DK'}))
        self.assertFalse(nom_geny_concordant('INDY BOY (DEN)', {'nom': 'Indy Boy', 'nationalite_geny': 'SE'}))

    def test_sans_href_retour_possible_aux_donnees_structurees_de_la_meme_course(self):
        rows=self.rows()
        for row in rows:row['html']=''
        data={'cheval':{'id':2895699,'nom':'Opera Wood'},'course':{'id':1698831}}
        html='<script>self.__next_f.push('+json.dumps([1,'1:'+json.dumps(data)+'\n'])+')</script>'
        proof=self.extraire(rows,html)
        self.assertEqual(proof['chevaux']['1']['id'],'2895699')
        self.assertEqual(self.extraire(rows)['chevaux'],{})
        foreign=html.replace('1698831','1698832')
        self.assertEqual(self.extraire(rows,foreign)['chevaux'],{})

    def test_flight_text_before_partants_is_read_without_table_or_click(self):
        from unittest.mock import Mock, patch
        from pmu_geny.historique_individuel import ouvrir_source

        query = {'queryKey': ['course', 1698831, 'withPartants'],
                 'state': {'status': 'success', 'data': {
                     'dateReunion': self.engagement[:10],
                     'course': {'id': 1698831, 'participants': [
                         {'numero': 1, 'cheval': {'id': 2895699, 'nom': 'Opera Wood', 'slug': 'opera-wood'}},
                         {'numero': 2, 'cheval': {'id': 2895700, 'nom': 'Open Oam', 'slug': 'open-oam'}},
                     ]}}}}
        text = 'Partants à l’arrivée\nRésumé'
        flight = f'3:T{len(text.encode("utf-8")):x},'+text+'28:'+json.dumps(query)
        html = '<script>self.__next_f.push('+json.dumps([1, flight])+')</script>'
        self.assertEqual(set(self.extraire([], html)['chevaux']), {'1', '2'})
        wrong_day = html.replace(self.engagement[:10], '2026-11-18')
        self.assertEqual(self.extraire([], wrong_day)['chevaux'], {})

        page = Mock(url=self.url)
        page.goto.return_value.status = 200
        page.title.return_value = 'Partants Geny'
        page.locator.return_value.inner_text.return_value = ''
        page.content.return_value = html
        with patch('pmu_geny.historique_individuel.get_rows', side_effect=AssertionError('Table inutile')):
            horse = ouvrir_source(self.horse, self.out, page)
        self.assertEqual(horse['id'], '2895699')
        self.assertEqual(horse['preuve'], 'COURSE_GENY_VERIFIEE')
        self.assertEqual(len(inc.lire(self.out/'liens_course.json')['chevaux']), 2)
        page.goto.assert_called_once()

    def test_missing_course_link_tries_search_but_access_refusal_does_not(self):
        from unittest.mock import Mock, patch
        from pmu_geny.historique_individuel import resolve

        page = Mock()
        with patch('pmu_geny.historique_individuel.ouvrir_source',
                   side_effect=LookupError('FICHE_EXACTE_NON_IDENTIFIEE')), \
                patch('pmu_geny.historique_individuel.recherche_autorisee', return_value=True), \
                patch('pmu_geny.historique_individuel.time.sleep') as pause, \
                patch('pmu_geny.historique_individuel.rechercher', return_value={'id': '2895699'}) as search:
            self.assertEqual(resolve(self.horse, self.out, page)['id'], '2895699')
            self.assertEqual(search.call_args.args[0]['course_url'], '')
            pause.assert_not_called()
        with patch('pmu_geny.historique_individuel.ouvrir_source', side_effect=RuntimeError('ACCES_LIMITE_429')), \
                patch('pmu_geny.historique_individuel.rechercher') as search:
            with self.assertRaisesRegex(RuntimeError, '429'):
                resolve(self.horse, self.out, page)
            search.assert_not_called()

    def test_lien_course_absent_garde_son_motif_si_recherche_interdite(self):
        from unittest.mock import Mock, patch
        from pmu_geny.historique_individuel import resolve

        with patch('pmu_geny.historique_individuel.ouvrir_source',
                   side_effect=LookupError('FICHE_EXACTE_NON_IDENTIFIEE')), \
                patch('pmu_geny.historique_individuel.recherche_autorisee', return_value=False), \
                patch('pmu_geny.historique_individuel.rechercher') as search:
            with self.assertRaisesRegex(LookupError, 'FICHE_EXACTE_NON_IDENTIFIEE'):
                resolve(self.horse, self.out, Mock())
            search.assert_not_called()

    def test_nouvelle_page_course_reactive_un_partant_avant_son_depart(self):
        horse = {**self.horse, 'vu_utc': self.now.isoformat(), 'preparation_pmu_ok': True,
                 'depart_a_venir_utc': (self.now + timedelta(hours=2)).isoformat(),
                 'prochain_essai_utc': (self.now + timedelta(days=7)).isoformat(),
                 'motif_actualisation': 'HISTORIQUE_ABSENT_OU_NON_DATE',
                 'dernier_echec_collecte': {'statut': 'RECHERCHE_GENY_NON_AUTORISEE'}}
        state = {'chevaux': {'partant': horse}, 'passage_utc': self.now.isoformat(),
                 'politique_collecte': 'PROCHAINS_DEPARTS_SEULEMENT'}
        self.assertEqual(inc.prochaine_tache(state, self.now, {}, phase='acquisition'), ('partant', 'COLLECTE'))

        state['prochain_acces_geny_utc'] = (self.now + timedelta(minutes=30)).isoformat()
        self.assertEqual(inc.prochaine_tache(state, self.now, {}, phase='acquisition'), (None, 'COOLDOWN'))
        state.pop('prochain_acces_geny_utc')
        horse['dernier_echec_collecte']['course_url_essayee'] = self.url
        self.assertEqual(inc.prochaine_tache(state, self.now, {}, phase='acquisition'), (None, 'TERMINE'))

    def test_nom_numero_course_et_fraicheur_obligatoires_pour_reutiliser(self):
        self.memoriser(self.extraire())
        for num,name,date,url in [
            ('1','Autre',self.now,self.url),('2','Opera Wood',self.now,self.url),
            ('1','Opera Wood',self.now+timedelta(hours=25),self.url),
            ('1','Opera Wood',self.now-timedelta(seconds=1),self.url),
            ('1','Opera Wood',self.now,self.url.replace('1698831','1698832'))]:
            with self.subTest(num=num,name=name,date=date,url=url):
                self.assertIsNone(liens.pour_cheval(self.cache,self.engagement,num,name,date,url))

    def test_noms_ambigus_et_liens_externes_ne_sont_pas_memorises(self):
        rows=self.rows();rows[1]['cells'][2]='Opera Wood'
        self.assertNotIn('1',self.extraire(rows)['chevaux'])
        rows=self.rows();rows[0]['html']=rows[0]['html'].replace('/cheval/2895699','https://example.org/cheval/2895699')
        self.assertNotIn('1',self.extraire(rows)['chevaux'])
        proof=self.extraire();proof['http']=403;self.memoriser(proof)
        self.assertFalse((self.cache/'sources_geny/liens'/f'{self.engagement}.json').exists())

    def test_relecture_partielle_conserve_les_autres_liens(self):
        self.memoriser(self.extraire())
        self.memoriser(self.extraire(self.rows()[:1]))
        link = liens.pour_cheval(self.cache, self.engagement, '2', 'Open Oam', self.now, self.url)
        self.assertEqual(link['id'], '2895700')
        self.now += timedelta(hours=25)
        self.memoriser(self.extraire(self.rows()[:1]))
        self.assertIsNone(liens.pour_cheval(self.cache, self.engagement, '2', 'Open Oam', self.now, self.url))

    def test_alimentation_reutilise_identite_sans_promouvoir_carriere(self):
        self.memoriser(self.extraire())
        inc.ecrire(self.cache/'orchestration/correspondances_geny.json',{self.engagement:'GENY-1698831'})
        inc.ecrire(self.cache/'partants_actuels'/f'{self.engagement}.json',{'chevaux':{
            '2':{'nom':'Open Oam','statut_np':'PARTANT'}}})
        state=inc.alimenter(self.cache,self.now)
        h=state['chevaux']['2895700']
        self.assertEqual(h['geny']['id'],'2895700')
        self.assertEqual(h['id'],'2895700')
        self.assertEqual(h['motif_actualisation'],'HISTORIQUE_ABSENT_OU_NON_DATE')
        self.assertNotIn('historique_complet_au_utc',h)


if __name__=='__main__':unittest.main()
