import unittest
from unittest.mock import patch
from pmu_geny.publier_avis_cibles import planifier,CLE,NUMERO,CHEVAL,GENY,ZE

def model(cols,rows):
    fields = (CLE,NUMERO,CHEVAL,*cols)
    return ({k:chr(65+i) for i,k in enumerate(fields)},
            {k:[[r[i]] for r in rows] for i,k in enumerate(fields)})

class TestPublicationAvisCibles(unittest.TestCase):
    def test_geny_complement_seulement_et_identite_unique(self):
        p,c = model(GENY,[('r1','1','Alfa','Favori',''),('r1','2','Beta','',''),
                          ('r1','2','Beta','',''),('r1','3','Gamma','','')])
        updates,skips=planifier(p,c,{('r1','1'):('Alfa',{GENY[0]:'Outsider',GENY[1]:'Commentaire'}),
                          ('r1','2'):('Beta',{GENY[0]:'Favori'}),('r1','3'):('Delta',{GENY[0]:'Favori'})},'geny')
        assert updates == [{'range':"'Courses & Prévisions'!E2",'values':[['Commentaire']]}]
        assert skips==2

    def test_zeturf_provenance_ne_doit_pas_qualifier_ancien_texte(self):
        p,c=model(ZE,[('r1','1','Alfa','Ancien','','preuve'),('r1','2','Beta','','','')])
        updates,skips=planifier(p,c,{('r1','1'):('Alfa',{ZE[0]:'Nouveau',ZE[1]:'Bruit',ZE[2]:'source'}),
            ('r1','2'):('Beta',{ZE[1]:'Bruit',ZE[2]:'source'})},'zeturf')
        assert updates == [{'range':"'Courses & Prévisions'!E3",'values':[['Bruit']]},
                           {'range':"'Courses & Prévisions'!F3",'values':[['source']]}]
        assert skips==1

    def test_zeturf_complete_le_commentaire_apres_un_bruit_sans_ecraser(self):
        p,c=model(ZE,[('r1','1','Alfa','','Bruit','preuve ancienne'),
                      ('r1','2','Beta','','Autre bruit','preuve ancienne')])
        fields={ZE[0]:'Commentaire',ZE[1]:'Bruit',ZE[2]:'Commentaire : preuve nouvelle | Écurie : preuve ancienne'}
        updates,skips=planifier(p,c,{('r1','1'):('Alfa',fields),('r1','2'):('Beta',fields)},'zeturf')
        assert updates == [{'range':"'Courses & Prévisions'!D2",'values':[['Commentaire']]},
                           {'range':"'Courses & Prévisions'!F2",'values':[[fields[ZE[2]]]]}]
        assert skips==1

    def test_idempotence(self):
        p,c=model(GENY,[('r1','1','Alfa','Favori','Commentaire')])
        assert planifier(p,c,{('r1','1'):('Alfa',{GENY[0]:'Favori',GENY[1]:'Commentaire'})},'geny')==([],0)

    def test_h2_atteint_pendant_lecture_entete_interdit_ecriture(self):
        from unittest.mock import Mock
        from pmu_geny import publier_avis_cibles as module
        engine = Mock()
        engine.base = 'https://example.invalid'
        header = [[CLE,NUMERO,CHEVAL,*GENY]]
        rows = {('r1','1'):('Alfa',{GENY[0]:'Favori',GENY[1]:'Texte'})}
        with patch.object(module,'candidats',Mock(side_effect=[rows,rows,{}])), patch.object(
                module,'lire_plages',Mock(side_effect=[[header],[[['r1']],[['1']],[['Alfa']],[],[]],[header]])):
            assert module.publier(engine,None,'geny',lambda:None)==(0,0)
        engine.session.post.assert_not_called()

    def test_writer_global_nefface_pas_avis_existants(self):
        from pmu_geny.sync_google_sheets import CLEARABLE_COLUMNS,PARTANT_PMU_COLUMNS,AVIS_GENY_COLUMNS
        from pmu_geny.avis_zeturf import LIBELLES
        assert not (set(AVIS_GENY_COLUMNS)|set(LIBELLES)) & (CLEARABLE_COLUMNS|PARTANT_PMU_COLUMNS)
