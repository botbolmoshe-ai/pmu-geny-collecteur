"""Collecte avant départ : PMU seul ; identités et provenance.

Pas d'inférence de pronostic à partir des cotes, des notes ou de l'ordre HTML.
Les parseurs ne lisent que les blocs de la course attestée, jamais ses références.
"""
from __future__ import annotations
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from .garde_avis import avant_depart, h2_certifie
from .echeances_production import instant
from .ml_v19 import load, save
from .liaison_chevaux_v22 import nom_normalise

SOURCES = ('pmu',)
HOSTS = {'online.turfinfo.api.pmu.fr'}

def fetch_public(url):
    parsed=urlparse(url)
    if parsed.scheme!='https' or parsed.hostname not in HOSTS:raise ValueError('HOTE_NON_AUTORISE')
    req=Request(url,headers={'User-Agent':'Mozilla/5.0 (compatible; PMU-Trot-Research/1.0)'})
    with urlopen(req,timeout=10) as response:
        if urlparse(response.url).hostname not in HOSTS:raise ValueError('REDIRECTION_EXTERNE')
        body=response.read(3_000_001)
        if len(body)>3_000_000:raise ValueError('PAGE_TROP_VOLUMINEUSE')
    return body.decode('utf-8','replace')

def number(value):
    try:
        n=int(value)
        return n if 1<=n<=40 else None
    except (ValueError,TypeError):return None

def matched(participants, num, name):
    return bool(num and nom_normalise(name) and nom_normalise(name)==nom_normalise(participants.get(str(num),{}).get('nom','')))

def parser_pmu(prono, course, participants):
    from dashboard.trot_analytics.dates import PARIS
    stamp=prono.get('dateReunion')
    date=datetime.fromtimestamp(stamp/1000,PARIS).date().isoformat() if isinstance(stamp,(int,float)) else ''
    if (date!=course['date'] or f"R{prono.get('numeroReunion')}C{prono.get('numeroCourse')}"!=course['code']):
        raise ValueError('COURSE_NON_CORRESPONDANTE')
    answers={};ranking=[]
    for p in prono.get('selection',[]):
        n=number(p.get('num_partant'))
        # L'API lie le numéro à l'identifiant date/hippodrome/course/partant.
        ident=str(p.get('id_nav_partant',''))
        expected=course['date'].replace('-','')
        c=course['code'].split('C')[1]
        if not n or str(n) not in participants or not re.fullmatch(expected+r'-[A-Z0-9]+-'+c+'-'+str(n),ident):continue
        answers[str(n)]={'nom':participants[str(n)]['nom'],'commentaire':p.get('commentaire','')}
        rank=number(p.get('rang'))
        if rank:ranking.append((rank,n))
    ordered=[n for r,n in sorted(ranking)] if len({r for r,n in ranking})==len(ranking) else []
    return {'chevaux':answers,'pronostic':ordered,'auteur':prono.get('signature',''),
            'fournisseur':prono.get('source',''),'parametres':{}}

def collecter(cache, course, raw, now=None, fetch=None):
    from .partants_actuels_v21 import extraire_partants
    clock=(lambda:now) if now is not None else (lambda:datetime.now(timezone.utc))
    started=clock();departure=datetime.fromisoformat(course['depart'])
    if not avant_depart(cache, course, started):return 'APRES_DEPART'
    if h2_certifie(cache, course, started):return 'H2_DEJA_PUBLIE'
    fetch=fetch or fetch_public
    cache=Path(cache);path=cache/'avis_experts'/f"{course['date']}_{course['code']}.json"
    old=load(path,{}) or {}
    participants={str(n):p for n,p in extraire_partants(raw).items()}
    # Les anciens avis Zone-Turf/Geny ne sont jamais requalifiés comme nouvelles sources.
    results={};sources={};pages=cache/'avis_experts'/'pages_v23'
    def page(url):
        ident=hashlib.sha256(url.encode()).hexdigest()
        file=pages/(ident+'.json');prior=load(file,{}) or {}
        stamp = instant(prior.get('capture_utc'))
        fresh = stamp is not None and 0 <= (started - stamp).total_seconds() < 3600
        if fresh:
            if prior.get('erreur'):raise RuntimeError(prior['erreur'])
            return prior['html'],prior['capture_utc']
        if not avant_depart(cache, course, clock()) or h2_certifie(cache, course, clock()):
            raise ValueError('COLLECTE_APRES_DEPART')
        try:
            html=fetch(url)
            capture=clock().isoformat()
            save(file,{'url':url,'capture_utc':capture,'html':html})
            return html,capture
        except Exception as exc:
            save(file,{'url':url,'capture_utc':clock().isoformat(),'erreur':type(exc).__name__})
            raise
    r,c=course['code'].split('C')
    day=datetime.fromisoformat(course['date']).strftime('%d%m%Y')
    pmu_url=f'https://online.turfinfo.api.pmu.fr/rest/client/1/programme/{day}/{r}/C{c}/pronostics'
    for source in SOURCES:
        url=pmu_url
        try:
            try:
                html,capture=page(url);doc=parser_pmu(json.loads(html),course,participants)
            except Exception as exc:
                # Ne pas remplacer un avis déjà sourcé par des profils vides après un échec.
                prior = (old.get('sources') or {}).get(source, {})
                releve = instant(prior.get('capture_utc'))
                if (old.get('version') == 23 and old.get('date') == course['date']
                        and old.get('course') == course['code'] and releve and releve <= clock()
                        and releve < departure and prior.get('chevaux')):
                    doc = {**prior, 'chevaux': {
                        n: dict(item) for n, item in prior['chevaux'].items()
                        if matched(participants, number(n), item.get('nom', ''))},
                        'dernier_controle': {'controle_utc': clock().isoformat(),
                                            'statut': 'INDISPONIBLE', 'erreur': type(exc).__name__}}
                    capture = prior['capture_utc']
                else:
                    capture=clock().isoformat()
                    doc={'chevaux':{},'pronostic':[],'erreur_pronostic':type(exc).__name__,'parametres':{}}
            doc['parametres']={**course.get('parametres_pmu',{}),**{k:course[k] for k in ('discipline','distance_m','depart','nom','hippodrome') if course.get(k) is not None}}
            for n,p in participants.items():
                doc['chevaux'].setdefault(n,{'nom':p.get('nom','')})['profil']=p
            if not avant_depart(cache, course, clock()):raise ValueError('COLLECTE_APRES_DEPART')
            sources[source]={**doc,'url':url,'capture_utc':capture,
                             'statut':'RECUPERE' if doc['chevaux'] else 'AUCUN_PARTANT_ASSOCIE',
                             'statut_pronostic':'PUBLIE' if doc['pronostic'] else 'NON_PUBLIE_OU_NON_ACCESSIBLE',
                             'partants_associes':len(doc['chevaux']),'partants_attendus':len(participants),
                             'partants_avec_commentaire':sum(
                                 isinstance(e.get('commentaire'), str) and bool(e['commentaire'].strip())
                                 for n, e in doc['chevaux'].items()
                                 if participants.get(n, {}).get('statut_np') == 'PARTANT'),
                             'partants_confirmes':sum(p.get('statut_np') == 'PARTANT' for p in participants.values())}
        except Exception as exc:
            sources[source]={'url':url,'statut':'INDISPONIBLE','erreur':f'{type(exc).__name__}: {str(exc)[:120]}',
                             'controle_utc':clock().isoformat(),'statut_pronostic':'NON_VERIFIE'}
            # Préserver seulement les relevés de cette version, nom entier identique.
            prior=(old.get('sources') or {}).get(source,{})
            if old.get('version')==23 and prior.get('chevaux') and datetime.fromisoformat(prior['capture_utc'])<departure:
                sources[source]={**prior,'dernier_controle':sources[source]}
    for source,doc in sources.items():
        doc['pronostic']=[n for n in doc.get('pronostic',[]) if matched(participants,number(n),doc.get('chevaux',{}).get(str(n),{}).get('nom',''))]
        for n,item in doc.get('chevaux',{}).items():
            if not matched(participants,number(n),item.get('nom','')):continue
            out=results.setdefault(n,{'nom':item['nom']})
            out['avis_'+source]=item.get('commentaire') or item.get('avis_entraineur','')
            out['profil_'+source]=item.get('profil',{})
            out[source+'_source']=doc['url'];out[source+'_collecte_utc']=doc['capture_utc']
    if not avant_depart(cache, course, clock()):return 'APRES_DEPART'
    save(path,{'version':23,'date':course['date'],'course':course['code'],
               'capture_utc':clock().isoformat(),'sources':sources,'chevaux':results,
               'avis_identiques':[],'politique_sources':'PMU_SEUL',
               'regle':'Avant départ; identité attestée; caractéristiques et avis PMU uniquement'})
    completer_partants(cache,course)
    print(f"EXPERTS_SOURCES {course['date']} {course['code']} "+' | '.join(s.upper()+':'+str(d.get('partants_associes',0))+'/'+str(len(participants))+' commentaires='+str(d.get('partants_avec_commentaire',0))+'/'+str(d.get('partants_confirmes',0))+' prono='+d.get('statut_pronostic','NON_VERIFIE') for s,d in sources.items()),flush=True)
    return 'EXPERTS_'+str(sum(s.get('statut')=='RECUPERE' for s in sources.values()))+'_SUR_'+str(len(SOURCES))

def completer_partants(cache,course):
    """Conserver les profils PMU ; retirer les anciens compléments tiers."""
    from .partants_actuels_v21 import profil_pmu_exclusif
    cache=Path(cache);path=cache/'partants_actuels'/f"{course['date']}_{course['code']}.json"
    current=load(path,{}) or {}
    if not current.get('chevaux'):return
    current['chevaux']={n:profil_pmu_exclusif(actual) for n,actual in current['chevaux'].items()}
    save(path,current)

def champs_sheet(experts,n,nom=None):
    """Champs PMU exclusivement ; les anciennes sources tierces sont ignorées."""
    out={};item=(experts.get('chevaux') or {}).get(str(n),{})
    sources=experts.get('sources',{}) if experts.get('version')==23 else {}
    if nom is not None and nom_normalise(nom)!=nom_normalise(item.get('nom','')):item={}
    for source in SOURCES:
        doc=sources.get(source,{})
        out['avis_'+source]=item.get('avis_'+source,'') if sources else ''
        out['prono_'+source]=', '.join(map(str,doc.get('pronostic',[])))
        out['source_'+source]=(doc.get('url','')+' · '+doc.get('capture_utc','')).strip(' ·')
    out['couverture_experts']=' | '.join(s.upper()+': '+sources.get(s,{}).get('statut','NON_VERIFIE')+(' (dernier contrôle en échec)' if sources.get(s,{}).get('dernier_controle') else '')+' / prono '+sources.get(s,{}).get('statut_pronostic','NON_VERIFIE') for s in SOURCES)
    out['divergences_sources']=''
    out['synthese_actualite']=' | '.join(s.upper()+': '+out['avis_'+s] for s in SOURCES if out['avis_'+s])
    params=sources.get('pmu',{}).get('parametres',{})
    out['conditions_course']=params.get('conditions','') if isinstance(params.get('conditions',''),str) else ''
    return out
