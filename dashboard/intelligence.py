"""Independent PMU Intelligence UI; no writes or prediction execution."""
import hmac
from datetime import datetime, timedelta, timezone
import pandas as pd
import streamlit as st
import plotly.express as px
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from trot_analytics.logic import records, selected, number, result_matching, timestamp
from trot_analytics.dates import PARIS, afficher_instant, lire_date, afficher_valeur_kpi
from trot_analytics.profils import COLONNE_PROFIL, COLONNE_INDICES, PALETTE, libelles_profils
from trot_analytics.quality import render_quality

st.set_page_config(page_title="PMU Intelligence", layout="wide", page_icon="📊")
st.markdown("""<style>
[data-testid="stMetric"] {border:1px solid #71809655;border-radius:14px;padding:14px;}
.block-container {max-width:1280px;padding-top:2rem;}
[data-testid="stSidebar"] {border-right:1px solid #71809633;}
</style>""", unsafe_allow_html=True)
st.title("PMU Intelligence")
st.caption("Cockpit de prédiction et de supervision · Lecture seule")
try:
    expected = str(st.secrets["app_password"])
    if len(expected)<16:
        raise ValueError()
except Exception:
    st.error("Configurer les secrets de cette application avant utilisation.")
    st.stop()
if not st.session_state.get("authenticated"):
    with st.form("login"):
        password=st.text_input("Code d’accès",type="password")
        submit=st.form_submit_button("Connexion")
    if submit:
        if hmac.compare_digest(password.encode(),expected.encode()):
            st.session_state.authenticated=True
            st.rerun()
        st.error("Accès refusé")
    st.stop()

@st.cache_data(ttl=120,show_spinner=False)
def load():
    credentials=Credentials.from_service_account_info(dict(st.secrets["google_service_account"]), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
    api=build("sheets","v4",credentials=credentials,cache_discovery=False).spreadsheets()
    sid=st.secrets["spreadsheet_id"]
    names={x["properties"]["title"] for x in api.get(spreadsheetId=sid,fields="sheets(properties(title))").execute(num_retries=2)["sheets"]}
    required=["Courses & Prévisions","Résultats & Analyse","Data Quality & KPI"]
    optional=["Historique qualité","PMU_DATA"]
    tabs=required+[x for x in optional if x in names]
    response=api.values().batchGet(spreadsheetId=sid,ranges=["'"+x+"'" for x in tabs],valueRenderOption="UNFORMATTED_VALUE").execute(num_retries=2)
    if len(response["valueRanges"])!=len(tabs):
        raise ValueError("Incomplete registry")
    return dict(zip(tabs,[records(x.get("values",[])) for x in response["valueRanges"]])),datetime.now(timezone.utc)

with st.sidebar:
    st.header("Navigation")
    page=st.radio("Écran",["Accueil","Courses","Prévisions","Résultats","Performance","Cracks & potentiels","Data Quality","Workflows"],label_visibility="collapsed",key="navigation_page")
    if st.button("Actualiser"):
        load.clear()
    if st.button("Déconnexion"):
        st.session_state.authenticated=False
        st.rerun()
try:
    data,loaded=load()
except Exception:
    st.error("Registre inaccessible. Vérifier les secrets et les permissions Google Sheets.")
    st.stop()
st.caption("Lecture du registre : "+afficher_instant(loaded)+" (Paris)")
def normalize_dates(rows):
    return [dict(r, Date=parsed.isoformat()) if (parsed:=lire_date(str(r.get("Date","")).strip())) else r for r in rows]

courses=normalize_dates(data["Courses & Prévisions"])
results=normalize_dates(data["Résultats & Analyse"])
today=datetime.now(PARIS).date()
now=datetime.now(timezone.utc)
with st.sidebar:
    daily_page=page in ("Accueil","Courses","Prévisions","Résultats","Cracks & potentiels")
    if daily_page:
        choice=st.radio("Date",["Aujourd’hui","Demain","Autre date"],horizontal=True,key="date_mode")
        selected_day=st.date_input("Choisir la date",today,format="DD/MM/YYYY",key="custom_day") if choice=="Autre date" else today+timedelta(days=int(choice=="Demain"))
        day=selected_day.isoformat()
        hips=sorted({str(r.get("Hippodrome")) for r in courses+results if str(r.get("Date"))==day and r.get("Hippodrome")})
        hip=st.selectbox("Hippodrome",["Tous"]+hips,key="hip_"+day)
    else:
        day=today.isoformat()
        hip="Tous"
        st.caption("Écran global : le filtre journalier ne s’applique pas.")
if daily_page:
    st.info("Date sélectionnée : "+selected_day.strftime("%d/%m/%Y")+" · Hippodrome : "+hip)
else:
    st.caption("Périmètre global — hors filtre journalier.")
groups={}
for r in courses:
    if str(r.get("Date"))==day and (hip=="Tous" or r.get("Hippodrome")==hip) and r.get("Clé course (technique)"):
        groups.setdefault(r["Clé course (technique)"],[]).append(r)
def departure(row):
    return timestamp(row.get("Départ (Paris)"))

def departure_label(row):
    instant=departure(row)
    return instant.astimezone(PARIS).strftime("%Hh%M") if instant else "Heure inconnue"

def chronological(item):
    return departure(item[1][0]) or datetime.max.replace(tzinfo=timezone.utc)

groups=dict(sorted(groups.items(),key=chronological))
day_results=[r for r in results if str(r.get("Date"))==day and (hip=="Tous" or r.get("Hippodrome")==hip)]
horses=[r for rows in groups.values() for r in rows if r.get("Non-partant (NP)")=="PARTANT"]

def table(rows,fields=None):
    if not rows:
        st.info("Aucune donnée disponible pour ce filtre.")
        return
    df=pd.DataFrame(rows)
    if fields:
        df=df[[c for c in fields if c in df.columns]]
    st.dataframe(df,hide_index=True,use_container_width=True)

def top(rows,method):
    if method!="hybride":
        return selected(rows,method)
    # Only use a published, complete selection. Never synthesize a model.
    for prefix in ("TOP3 hybride","TOP3 Hybride","Hybride"):
        picks=[r for r in rows if str(r.get(prefix+" · Sélection","")).upper()=="OUI"]
        ranks=[number(r.get(prefix+" · Rang")) for r in picks]
        nums=[number(r.get("N°")) for r in picks]
        if len(picks)==3 and set(ranks)=={1,2,3} and None not in nums and len(set(nums))==3 and all(r.get("Non-partant (NP)")=="PARTANT" for r in picks):
            return sorted(picks,key=lambda r:number(r[prefix+" · Rang"]))
    return []

def race_label(key):
    r=groups[key][0]
    return " · ".join([departure_label(r), *[str(r.get(k) or "—") for k in ["Course R/C","Hippodrome","Course · Nom PMU"]]])

methods={"Direct":"direct","ML":"ml","Hybride":"hybride","Cotes":"cotes"}

def open_predictions(race_key):
    st.session_state["navigation_page"]="Prévisions"
    st.session_state["pending_race"]=race_key

def render_programme():
    st.subheader("Programme des courses")
    st.caption("Horaires prévus · heure de Paris · périmètre du registre")
    if not groups:
        st.info("Aucune course publiée pour cette date et cet hippodrome.")
        return
    upcoming=[(key,rows) for key,rows in groups.items()
              if departure(rows[0]) and departure(rows[0])>now]
    next_key=upcoming[0][0] if upcoming else None
    if next_key:
        row=groups[next_key][0]
        delta=departure(row)-now
        minutes=max(1,(int(delta.total_seconds())+59)//60)
        hours,mins=divmod(minutes,60)
        delay=(f"{hours} h {mins:02d} min" if hours else f"{mins} min")
        with st.container(border=True):
            st.caption("Prochain départ prévu dans la sélection")
            st.subheader(race_label(next_key))
            st.write("Dans "+delay+" · au moment de la consultation")
            st.button("Voir les prévisions",key="next_race_link",
                      on_click=open_predictions,args=(next_key,))
    meetings={}
    for key,rows in groups.items():
        first=rows[0]
        reunion=str(first.get("Course R/C") or "").partition("C")[0] or "Réunion inconnue"
        meeting=(reunion,str(first.get("Hippodrome") or "Hippodrome inconnu"))
        meetings.setdefault(meeting,[]).append((key,rows))
    for (reunion,hippodrome),entries in meetings.items():
        with st.container(border=True):
            st.subheader(f"{reunion} — {hippodrome}")
            st.caption(f"{len(entries)} course(s) · {departure_label(entries[0][1][0])} — {departure_label(entries[-1][1][0])}")
            for key,rows in entries:
                first=rows[0]
                stamp=departure(first)
                left,main,action=st.columns([1,4,2],vertical_alignment="center")
                left.markdown("**"+departure_label(first)+"**")
                main.text(str(first.get("Course R/C") or "—")+" — "+str(first.get("Course · Nom PMU") or "—"))
                labels=[label for label,m in methods.items() if top(rows,m)]
                main.caption("Prévisions : "+(", ".join(labels) if labels else "non disponibles"))
                if key==next_key:
                    main.caption("Prochain départ prévu")
                elif stamp and stamp<=now:
                    main.caption("Horaire prévu dépassé")
                action.button("Prévisions",key="programme_"+str(key),on_click=open_predictions,args=(key,))

if page=="Accueil":
    st.header("Vue d’ensemble")
    a,b=st.columns(2)
    a.metric("Courses suivies",len(groups))
    b.metric("Partants confirmés",len(horses))
    a,b=st.columns(2)
    hist=sum(str(r.get("Historique · État","")).startswith("HISTO_OK") and (number(r.get("Historique · Nb performances récupérées")) or 0)>0 for r in horses)
    a.metric("Historiques exploitables",f"{hist}/{len(horses)}")
    b.metric("Profils remarquables",len({r.get("Cheval") for r in horses if set(libelles_profils(r.get(COLONNE_PROFIL)))&set(PALETTE)}))
    st.subheader("Prévisions publiées")
    a,b=st.columns(2)
    for i,(label,m) in enumerate(methods.items()):
        (a if i%2==0 else b).metric("Top 3 "+label,f"{sum(bool(top(r,m)) for r in groups.values())}/{len(groups)}")
    render_programme()
elif page in ("Courses","Prévisions"):
    st.header(page)
    if not groups:
        st.info("Aucune course publiée pour le "+selected_day.strftime("%d/%m/%Y")+" et cet hippodrome.")
    else:
        race_widget="race_"+day+"_"+hip
        pending=st.session_state.pop("pending_race",None)
        if pending in groups:
            st.session_state[race_widget]=pending
        elif st.session_state.get(race_widget) not in groups:
            st.session_state[race_widget]=next(iter(groups))
        key=st.selectbox("Course",list(groups),format_func=race_label,key=race_widget)
        rows=groups[key]
        first=rows[0]
        st.subheader(str(first.get("Course R/C") or "—")+" — "+str(first.get("Course · Nom PMU") or "—"))
        st.metric("Départ prévu · heure de Paris",departure_label(first))
        st.caption(str(first.get("Hippodrome") or "—"))
        st.caption(" · ".join(str(first.get(c) or "—") for c in ["Discipline","Distance (m)","Course · Catégorie PMU","Course · Mode de départ"]))
        a,b=st.columns(2)
        for i,(label,m) in enumerate(methods.items()):
            picks=top(rows,m)
            with (a if i%2==0 else b):
                with st.container(border=True):
                    st.caption("TOP 3 "+label)
                    st.subheader(" · ".join(str(r["N°"]) for r in picks) if picks else "Indisponible")
                    if picks: st.caption(" / ".join(str(r.get("Cheval","")) for r in picks))
        st.caption("Sélections publiées uniquement. Aucun recalcul.")
        st.subheader("Partants")
        table(rows,["N°","Cheval",COLONNE_PROFIL,"Cotes · Valeur","Ferrure · Course du jour","Musique PMU","Statut Geny","Non-partant (NP)"])
        i=st.selectbox("Fiche cheval",range(len(rows)),format_func=lambda i:f"{rows[i].get('N°')} — {rows[i].get('Cheval')}",key="horse_"+day+"_"+str(key))
        r=rows[i]
        for c,v in r.items():
            if v not in ("",None) and any(t in c.casefold() for t in ("avis","commentaire","zeturf","bruit","affinit","profil","score","historique","driver","entraîneur","gains")):
                st.text(f"{c} : {v}")
elif page=="Résultats":
    st.header("Arrivées et réconciliation")
    table([dict(row, **{"Départ prévu":departure_label(row)}) for row in sorted(day_results,key=lambda row: departure(row) or datetime.max.replace(tzinfo=timezone.utc))],["Départ prévu","Course R/C","Hippodrome","Arrivée · N° officiels","TOP3 direct · Chevaux","TOP3 ML · Chevaux","Évaluation · Conclusion","Écarts au podium · Diagnostic"])
elif page=="Performance":
    st.header("Comparaison des modèles")
    st.caption("Direct et ML : courses évaluables par les deux méthodes, sur le même périmètre.")
    period=st.date_input("Période",(today-timedelta(days=30),today),format="DD/MM/YYYY")
    if len(period)==2:
        st.info("Période sélectionnée : "+period[0].strftime("%d/%m/%Y")+" au "+period[1].strftime("%d/%m/%Y"))
        period_hips=sorted({str(r.get("Hippodrome")) for r in results if period[0].isoformat()<=str(r.get("Date",""))<=period[1].isoformat() and r.get("Hippodrome")})
        hip=st.selectbox("Hippodrome",["Tous"]+period_hips,key="performance_hip")
    if len(period)==2:
        rows=[]
        for r in results:
            if not period[0].isoformat()<=str(r.get("Date",""))<=period[1].isoformat() or (hip!="Tous" and r.get("Hippodrome")!=hip):
                continue
            d,m=result_matching(r,"direct",now),result_matching(r,"ml",now)
            if d is not None and m is not None:
                rows.append({"Date":r["Date"],"Direct":d,"ML":m})
        if rows:
            df=pd.DataFrame(rows)
            st.metric("Courses comparables",len(df))
            daily=df.groupby("Date",as_index=False)[["Direct","ML"]].mean()
            daily["Date"]=pd.to_datetime(daily["Date"])
            fig=px.line(daily,x="Date",y=["Direct","ML"],markers=True)
            fig.update_xaxes(tickformat="%d/%m/%Y",hoverformat="%d/%m/%Y")
            st.plotly_chart(fig,use_container_width=True)
        else: st.info("Aucune comparaison vérifiable.")
    st.caption("Hybride et cotes : comparaison non intégrée à cette version, en attente de validation des preuves archivées.")
elif page=="Cracks & potentiels":
    st.header(page)
    profiles=st.multiselect("Profils",list(PALETTE),default=list(PALETTE))
    table([r for r in horses if set(libelles_profils(r.get(COLONNE_PROFIL)))&set(profiles)],["Course R/C","Hippodrome","N°","Cheval",COLONNE_PROFIL,COLONNE_INDICES])
elif page=="Data Quality":
    st.header("Qualité des données")
    render_quality(data["Data Quality & KPI"],courses=courses,history=data.get("Historique qualité",[]))
else:
    st.header("Supervision des workflows")
    st.caption("Dernières preuves publiées dans PMU_DATA ; aucune interrogation GitHub en direct.")
    supervision = [{field: afficher_valeur_kpi(field, value) if field in ("Dernière preuve (Paris)", "Prochaine échéance (Paris)") else value
                    for field, value in row.items()} for row in data.get("PMU_DATA", [])]
    table(supervision)
