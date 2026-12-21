"""Priorité aux partants disponibles ; le stock utilise les créneaux libres."""
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from dashboard.trot_analytics.dates import PARIS
from . import historiques_incrementaux as inc
from .echeances_production import (
    FRAICHEUR_PREPARATION_NOCTURNE, course_annulee, pause_geny_active, reunions_du_jour, selection_predictive,
)
from .selection_metier_v20_4 import hippodrome_exclu, hors_perimetre_restreint
from .planification_v20_2 import HORIZON_PREPARATION
from .liaison_chevaux_v22 import nom_normalise
from .ferrures_geny import manquantes


def courses_preparees(program, selection):
    courses = dict(selection)
    for course in program.get('inventaire_reunions', program.get('courses_jalons', [])):
        depart = inc.instant(course.get('depart'))
        if (depart and depart.astimezone(PARIS).hour >= 21
                and course.get('priorite_metier') in {'P1', 'P2'}
                and not hippodrome_exclu(course.get('hippodrome')) and not hors_perimetre_restreint(course)
                and not course_annulee(course)):
            courses.setdefault(course['code'], course)
    return courses


def evaluer(cache, now, state=None, *, nocturne=False, date_cible=None):
    cache=Path(cache);state=state or inc.lire(cache/inc.QUEUE,{'chevaux':{}})
    local = now.astimezone(PARIS)
    today = local.date()
    journal=inc.lire(cache/'etat_persistant.json',{'chevaux':{}})['chevaux']
    ids={}
    for ident,h in journal.items():ids.setdefault(nom_normalise(h.get('nom')),set()).add(str(ident))
    # Les archives et résumés sont réutilisés pendant une seule évaluation.
    lire_archive = lru_cache(maxsize=None)(inc.lire)

    @lru_cache(maxsize=None)
    def resume_historique(ident):
        doc = inc.capture_valide(cache, ident)
        return bool(doc), doc.get('extrait_utc') if doc else None, manquantes(doc) if doc else 0

    @lru_cache(maxsize=1)
    def index_contextes():
        index = {}
        for cle, cheval in state['chevaux'].items():
            contexte = (cheval.get('engagement'), str(cheval.get('numero')), nom_normalise(cheval.get('nom')))
            index[contexte] = None if contexte in index else cle
        return index

    engagements=[];issues=[]
    fraicheur = FRAICHEUR_PREPARATION_NOCTURNE if nocturne else timedelta(hours=6)
    for offset in range(HORIZON_PREPARATION + 1):
        day = today + timedelta(days=offset)
        if date_cible is not None and str(day) != date_cible:
            continue
        program=inc.lire(cache/'sources_pmu'/f'programme_{day}.json')
        stamp=inc.instant(program.get('date_controle_utc'))
        if not stamp or not timedelta(0)<=now-stamp<=fraicheur:
            if not nocturne or day == today:
                issues.append({'course':str(day),'motif':'PROGRAMME_ABSENT_OU_ANCIEN'})
            continue
        premiers_departs = {course['code']: reunion['premier_depart']
                            for reunion in reunions_du_jour(cache, str(day)) if reunion['coherente']
                            for course in reunion['attendues']}
        selection = selection_predictive(program)
        courses = courses_preparees(program, selection)
        for c in courses.values():
            depart=inc.instant(c.get('depart'))
            if not depart or depart<=now:continue
            code=str(day)+'_'+c['code'];profile=inc.lire(cache/'partants_actuels'/f'{code}.json')
            horses=profile.get('chevaux',{})
            if not horses:
                issues.append({'course':code,'motif':'PARTANTS_ABSENTS'});continue
            captured=inc.instant(profile.get('capture_utc'))
            if not captured or not timedelta(0)<=now-captured<=fraicheur:
                issues.append({'course':code,'motif':'PROFIL_PMU_ABSENT_OU_ANCIEN'})
            if c.get('nombre_declares') and len(horses)!=int(c['nombre_declares']):
                issues.append({'course':code,'motif':'LISTE_PARTANTS_INCOMPLETE'})
            pmu_ok=bool(captured and timedelta(0)<=now-captured<=fraicheur
                        and (not c.get('nombre_declares') or len(horses)==int(c['nombre_declares'])))
            created=None
            if day == today and not nocturne and c['code'] in selection:
                prediction=inc.lire(cache/'pronostics'/f'{code}_direct.json')
                created=inc.instant(prediction.get('calcul_utc'))
                if not created or not created<depart or len(prediction.get('top3',[]))!=3:
                    issues.append({'course':code,'motif':'PREVISION_PRELIMINAIRE_ABSENTE'})
                    # L'absence de TOP3 reste un blocage du rattrapage de fond,
                    # mais ne doit pas empêcher d'enrichir les données qui
                    # permettront précisément de calculer ce TOP3.
            cid = inc.course_geny_connue(cache, code, lire_archive=lire_archive)
            for number,h in horses.items():
                if h.get('statut_np')=='NON_PARTANT':continue
                name=nom_normalise(h.get('nom'));known=ids.get(name,set())
                context=code+'_'+str(number)
                ident=next(iter(known)) if len(known)==1 else ''
                key=ident if ident in state['chevaux'] else context
                if key not in state['chevaux']:
                    key = index_contextes().get((code, str(number), name))
                linked=state['chevaux'].get(key,{})
                if not ident:ident=linked.get('id','')
                complet, extrait, ferrures = resume_historique(ident) if ident else (False, None, 0)
                if linked.get('sync')=='A_FAIRE':issues.append({'course':code,'motif':'PUBLICATION_HISTORIQUE_EN_ATTENTE'})
                if day==today and complet and created and (capture := inc.instant(extrait)) and capture>created:
                    issues.append({'course':code,'motif':'PREVISION_A_ACTUALISER_APRES_HISTORIQUE'})
                # Une échéance de 72 h seule ne justifie pas de relire une carrière validée.
                # Les écarts, sorties officielles et ferrures manquantes restent éligibles.
                reason=inc.actualisation_requise({**linked,
                    'historique_complet_au_utc':extrait,
                    'verification_periodique':False,'ferrures_manquantes':ferrures},now)
                horse_ok=not any(h.get(f) is None or str(h.get(f))=='' for f in ('nom','age_ans','sexe','gains_euros','ferrure'))
                if not horse_ok:
                    issues.append({'course':code,'numero':str(number),'motif':'PROFIL_PMU_INCOMPLET'})
                if reason:issues.append({'course':code,'numero':str(number),'motif':reason})
                engagements.append({'cle_file':key,'engagement':code,'numero':str(number),'nom':h.get('nom'),
                    'preparation_pmu_ok':pmu_ok and bool(name),
                    'depart_utc': depart.isoformat(), 'premier_depart_utc': premiers_departs.get(c['code'], depart).isoformat(),
                    'motif_actualisation':reason,
                    'couverture_pmu':linked.get('couverture_derniere_sortie_pmu'),
                    'historique_complet':complet, 'hippodrome': c.get('hippodrome'),
                    'priorite_metier': c.get('priorite_metier'),
                    'course_url':'https://www.geny.com/course/'+cid[5:]+'/partants-pronostics' if cid else ''})
    by_day={}
    for row in engagements:
        stats=by_day.setdefault(row['engagement'][:10],{'partants':0,'historiques_complets':0,
            'sans_historique_complet':0,'historiques_a_actualiser':0,
            'historiques_couverts_par_sortie_pmu_relue':0})
        stats['partants']+=1
        stats['historiques_complets']+=int(row['historique_complet'])
        stats['sans_historique_complet']+=int(not row['historique_complet'])
        stats['historiques_a_actualiser']+=int(bool(row['motif_actualisation']))
        stats['historiques_couverts_par_sortie_pmu_relue']+=int(
            row['historique_complet'] and not row['motif_actualisation'] and row['couverture_pmu']=='RELUE_SHEETS')
    return {'controle_utc':now.isoformat(),'pret':not issues,'partants_a_venir':len(engagements),
            'couverture_par_jour':by_day,'blocages':issues,'engagements':engagements}


def appliquer(cache,state,now,*,nocturne=False,inclure_avis=False):
    report=evaluer(cache,now,state,nocturne=nocturne)
    for h in state['chevaux'].values():
        h['depart_a_venir_utc'] = None
        h.pop('avis_geny_a_collecter', None)
        h.pop('avis_geny_course_a_lire', None)
    avis_couverture = {}
    if inclure_avis:
        from .avis_geny import DOSSIER, champs_sheet

    for row in sorted(report['engagements'], key=lambda r: (r['engagement'][:10], inc.instant(r['depart_utc']))):
        h=state['chevaux'].get(row['cle_file'])
        if h is None or h.get('depart_a_venir_utc'):continue
        h.update(depart_a_venir_utc=row['depart_utc'], premier_depart_reunion_utc=row['premier_depart_utc'],
                 engagement=row['engagement'],numero=row['numero'],
                 preparation_pmu_ok=row['preparation_pmu_ok'],
                 motif_actualisation=row['motif_actualisation'])
        if row['course_url']:h['course_url']=row['course_url']
        if inclure_avis:
            depart = inc.instant(row['depart_utc'])
            avis = champs_sheet(cache, row['engagement'], row['numero'], h, depart, now)
            stats = avis_couverture.setdefault(row['engagement'], {
                'hippodrome': row['hippodrome'], 'priorite_metier': row['priorite_metier'],
                'partants': 0, 'statuts': 0, 'avis': 0, 'statuts_absents_source': 0,
                'commentaires_absents_source': 0, 'non_lus_ou_en_erreur': 0})
            stats['partants'] += 1
            statut_present = 'statut_geny_avis' in avis
            stats['statuts'] += statut_present
            avis_complet = 'avis_geny_synthetise' in avis
            stats['avis'] += avis_complet
            doc = inc.lire(cache / DOSSIER / f"{row['engagement']}_{row['numero']}.json")
            controle = (doc.get('controle') or {}) if nom_normalise(doc.get('cheval')) == nom_normalise(h['nom']) else {}
            capture = inc.instant(controle.get('capture_utc'))
            if not (capture and capture <= now and capture < depart):
                controle = {}
            stats['statuts_absents_source'] += not statut_present and controle.get('statut') == 'ABSENT_SOURCE'
            stats['commentaires_absents_source'] += not avis_complet and controle.get('commentaire') == 'ABSENT_SOURCE'
            stats['non_lus_ou_en_erreur'] += not bool(avis or controle)
    if inclure_avis:
        report['couverture_avis_geny'] = avis_couverture
    state['politique_collecte']='PROCHAINS_DEPARTS_SEULEMENT'
    state['preparation_prochaines_courses']={k:v for k,v in report.items() if k!='engagements'}
    return state


def decision_fond(cache,now,*,reserve=False,nocturne=False):
    """Observer la même file que le worker, sans écrire ni lever un délai de réessai."""
    cache=Path(cache)
    state=inc.alimenter(cache,now,sauvegarder=False)
    state['passage_utc']=now.isoformat()
    appliquer(cache,state,now,nocturne=nocturne)
    report=state['preparation_prochaines_courses']
    result={'controle_utc':now.isoformat(),'autorise':False,'motif':None,
            'preparation_complete':report['pret'],
            'couverture_par_jour':report['couverture_par_jour']}
    def refuser(reason):
        result['motif']=reason
        return result
    back=inc.lire(cache/'rattrapage_historiques/etat.json')
    pause = pause_geny_active(cache, now, prod=state, back=back)
    if pause:
        result['prochain_acces_geny_utc'] = pause.isoformat()
        return refuser('COOLDOWN_GENY_GLOBAL')
    # Les profils incomplets restent visibles. La nuit, ils ne privent pas
    # le stock des créneaux sans préparation PMU réellement due.
    historical={'HISTORIQUE_ABSENT_OU_NON_DATE','PUBLICATION_GENY_EN_ATTENTE',
                'NOUVELLE_COURSE_OFFICIELLE','FERRURES_HISTORIQUES_A_COMPLETER','ECART_SORTIE_PMU_GENY',
                'VERIFICATION_PERIODIQUE','PUBLICATION_HISTORIQUE_EN_ATTENTE'}
    issues=[b for b in report['blocages'] if b['motif'] not in historical]
    if issues:
        result['blocages']=issues
    # La file d'écriture Sheets ne réserve pas un créneau de lecture Geny.
    key,action=inc.prochaine_tache(state,now,{}, phase='acquisition',
                                  manquants_seulement=nocturne)
    if key is not None:
        result['tache_prioritaire']={'cle':key,'action':action}
        from .echeances_production import PERIODE_CYCLE_GLOBAL, planifier
        marker = inc.instant(back.get('dernier_creneau_reserve_utc'))
        prioritaire = state['chevaux'][key]
        if prioritaire.get('motif_actualisation') == 'HISTORIQUE_ABSENT_OU_NON_DATE':
            return refuser('HISTORIQUE_PARTANT_MANQUANT' if nocturne else 'PARTANT_PRIORITAIRE_DISPONIBLE')
        depart = inc.instant(prioritaire.get('depart_a_venir_utc'))
        plan = planifier(cache, now) if reserve else {}
        next_pmu = inc.instant(plan.get('prochain_besoin_utc'))
        if (reserve and action == 'COLLECTE' and depart and depart - now > timedelta(minutes=30)
                and not plan.get('executer') and next_pmu and next_pmu - now >= timedelta(minutes=10)
                and (not marker or now - marker >= PERIODE_CYCLE_GLOBAL)):
            result.update(autorise=True, motif='CRENEAU_RATTRAPAGE_BORNE', creneau_reserve=True)
            return result
        return refuser('PARTANT_PRIORITAIRE_DISPONIBLE')
    # Un cheval peut redevenir disponible pendant un sous-processus de 240 s.
    # Garder six minutes pour sa reprise, les sauvegardes et la pause de cadence.
    retries=[]
    for h in state['chevaux'].values():
        depart=inc.instant(h.get('depart_a_venir_utc'))
        retry=inc.instant(h.get('prochain_essai_utc'))
        if (depart and depart>now and h.get('preparation_pmu_ok') and h.get('sync') != 'A_FAIRE'
                and h.get('motif_actualisation') and (h.get('geny') or h.get('course_url') or h.get('recherche_geny_par_nom'))
                and retry and now<retry<depart):retries.append(retry)
    if retries:
        result['prochaine_reprise_prioritaire_utc']=min(retries).isoformat()
        if not nocturne and min(retries)-now<=timedelta(minutes=6):
            return refuser('REPRISE_PARTANT_PRIORITAIRE_IMMINENTE')
    result.update(autorise=True,motif='PREPARATION_COMPLETE' if report['pret'] else 'CRENEAU_LIBRE_ENTRE_PARTANTS')
    return result


def autoriser_fond(cache,now,*,diagnostic=None,reserve=False,nocturne=False):
    report=decision_fond(cache,now,reserve=reserve,nocturne=nocturne)
    if diagnostic:
        import json
        inc.ecrire(diagnostic,report)
        print('ORDONNANCEMENT_FOND '+json.dumps(report,ensure_ascii=False),flush=True)
    return None if report['autorise'] else report['motif']
