import sys
from pathlib import Path

# Streamlit Cloud peut lancer app.py depuis dashboard/ ; le calcul Performance
# est partagé avec NiceGUI, situé à la racine du dépôt.
_repository_root = str(Path(__file__).resolve().parents[1])
if _repository_root not in sys.path:
    sys.path.append(_repository_root)

from dashboard_nicegui.model_comparison import MODELS, LABELS, comparison_index, predictions
from dashboard_nicegui.simulation_view import FIELDS as SIM_FIELDS, campaign_rows, summary as simulation_summary
import streamlit as st
import pandas as pd
import plotly.express as px
import re
from datetime import datetime, timedelta, timezone
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from trot_analytics.dates import DATETIME_DISPLAY, EPOCH, PARIS, afficher_instant
from trot_analytics.logic import couverture_reunions, records, selected, number, timestamp, result_matching
from trot_analytics.quality import render_quality
from trot_analytics.correspondance_geny import COLONNE as COLONNE_GENY, STATUTS as STATUTS_GENY, libelle_historique, statut_ligne
from trot_analytics.performance import performance_rows, render_performance
from trot_analytics.couverture_historique import lire_couverture, lire_serie, render_couverture
from trot_analytics.observations import tableau_geny, tableau_observations
from trot_analytics.avis_pmu import relever_mentions
from trot_analytics.engagement import ecart_plafond
from trot_analytics.usages import GENY_HISTORIQUE, IPR
from trot_analytics.profils import (
    AUCUN_PROFIL, COLONNE_INDICES, COLONNE_PROFIL, NON_EVALUABLE, PALETTE,
    SEPARATEUR_PROFILS, libelles_profils,
)
from trot_analytics.affichage_registre_v2 import HORS_PERIMETRE, cote_affichee, profils_ligne

from trot_analytics.registry_views import (
    REF, TANDEM, COMPARE, VIEWS, FIELDS, PROFILES, DETAIL, coverage_comments, parse_view, filter_view, profiles_in,
)

# Couleurs d'affichage uniquement. PALETTE est également utilisée par le
# moteur Sheets pour ses règles de formatage : ne pas modifier ce contrat.
PALETTE = {
    **PALETTE,
    'Candidat Crack': ('#123b72', '#75eee1', '◆'),
    'Performeur Régulier': ('#14532d', '#dcfce7', '●'),
    'Performeur régulier': ('#14532d', '#dcfce7', '●'),
}

st.set_page_config(page_title="TROT Analytics", page_icon="📊", layout="wide", initial_sidebar_state="collapsed")
TABS=("Courses & Prévisions","Résultats & Analyse","Data Quality & KPI")
HISTORY_TAB="Historique qualité"
SUPERVISION_TAB="PMU_DATA"
SCOPES=["https://www.googleapis.com/auth/spreadsheets.readonly"]

@st.cache_data(ttl=120,show_spinner=False)
def read_registry():
    creds=Credentials.from_service_account_info(dict(st.secrets["google_service_account"]),scopes=SCOPES)
    api=build("sheets","v4",credentials=creds,cache_discovery=False)
    ranges=[f"'{TABS[0]}'", f"'{TABS[1]}'", f"'{TABS[2]}'!A1:AZ"]
    metadata=api.spreadsheets().get(spreadsheetId=st.secrets['spreadsheet_id'],fields='sheets(properties(title))').execute(num_retries=2)
    tabs = {s.get('properties', {}).get('title') for s in metadata.get('sheets', [])}
    optional = [(name, columns) for name, columns in ((HISTORY_TAB, 'H'), (SUPERVISION_TAB, 'J')) if name in tabs]
    ranges.extend(f"'{name}'!A1:{columns}" for name, columns in optional)
    resp=api.spreadsheets().values().batchGet(spreadsheetId=st.secrets["spreadsheet_id"],
        ranges=ranges,valueRenderOption="UNFORMATTED_VALUE").execute(num_retries=2)
    values = [v.get("values", []) for v in resp.get("valueRanges", [])]
    if len(values) != len(ranges):
        raise ValueError('Onglets manquants')
    courses = values[0]
    if len(courses) > 1 and COLONNE_GENY in courses[0]:
        index = courses[0].index(COLONNE_GENY)
        col = ""
        position = index + 1
        while position:
            position, remainder = divmod(position - 1, 26)
            col = chr(65 + remainder) + col
        try:
            grid = api.spreadsheets().get(spreadsheetId=st.secrets["spreadsheet_id"],
                ranges=[f"'{TABS[0]}'!{col}2:{col}{len(courses)}"],
                fields="sheets(data(rowData(values(note))))").execute(num_retries=2)
            notes = (grid["sheets"][0].get("data") or [{}])[0].get("rowData", [])
        except Exception:
            notes = []
        courses[0].append("Détail du rapprochement Geny")
        for row, cell in zip(courses[1:], notes):
            note = (cell.get("values") or [{}])[0].get("note")
            if note and any(v not in ("", None) for v in row):
                row.extend([""] * (len(courses[0]) - 1 - len(row)))
                row.append(note)
    data=[records(v) for v in values]
    if len(data)!=len(ranges): raise ValueError("Onglets manquants")
    if not data[0] or "Clé course (technique)" not in data[0][0]: raise ValueError("Schéma courses incompatible")
    extras = dict(zip((name for name, _ in optional), data[3:]))
    return (*data[:3], extras.get(HISTORY_TAB, []), extras.get(SUPERVISION_TAB, []), datetime.now(timezone.utc))

@st.cache_data(ttl=120, show_spinner=False)
def read_view(tab):
    creds = Credentials.from_service_account_info(dict(st.secrets["google_service_account"]), scopes=SCOPES)
    api = build("sheets", "v4", credentials=creds, cache_discovery=False)
    response = api.spreadsheets().values().get(
        spreadsheetId=st.secrets["spreadsheet_id"], range=f"'{tab}'!A:{VIEWS[tab][0]}",
        valueRenderOption="FORMATTED_VALUE").execute(num_retries=2)
    return parse_view(tab, response.get("values", []))


@st.cache_data(ttl=300, show_spinner=False)
def read_geny_history():
    creds = Credentials.from_service_account_info(dict(st.secrets["google_service_account"]), scopes=SCOPES)
    sheets = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets()
    spreadsheet = st.secrets["spreadsheet_id"]
    tab = "'Historique chevaux'"
    metadata = sheets.get(spreadsheetId=spreadsheet, fields='sheets(properties(title,gridProperties(rowCount)))').execute(num_retries=2)
    height = next(item['properties']['gridProperties']['rowCount'] for item in metadata['sheets']
                  if item['properties']['title'] == 'Historique chevaux')
    rows = []
    ranges = [f"{tab}!{start}:{min(start + 1999, height)}" for start in range(1, height + 1, 2000)]
    for offset in range(0, len(ranges), 4):
        group = ranges[offset:offset + 4]
        response = sheets.values().batchGet(spreadsheetId=spreadsheet, ranges=group).execute(num_retries=2)
        pages = response['valueRanges']
        if len(pages) != len(group):
            raise ValueError('Lecture historique incomplète')
        for page in pages:
            rows.extend(page.get('values', []))
    if not rows:
        return []
    context_labels = {'cheval': 'Cheval', 'hippodrome': 'Hippodrome', 'discipline': 'Discipline',
                      'date_course_historique': 'Date', 'classement': 'Classement'}
    columns = [(index, context_labels.get(label, label)) for index, label in enumerate(rows[0]) if label]
    if len({label for _, label in columns}) != len(columns):
        raise ValueError('En-têtes historiques ambigus')
    return records([[label for _, label in columns], *[
        [row[index] if index < len(row) else '' for index, _ in columns] for row in rows[1:] if row
    ]])


def render_geny(page):
    try:
        rows = read_geny_history()
    except Exception:
        st.error("Historique Geny inaccessible.")
        return
    st.subheader("Historique Geny")
    st.markdown(f"*{GENY_HISTORIQUE.usage}*")
    if page == "Qualité":
        from collections import Counter
        labels = GENY_HISTORIQUE.libelles
        covered = [{'Champ': label, 'Lignes renseignées': sum(r.get(label) not in ('', None) for r in rows),
                    'Total': len(rows)} for label in labels.values()]
        st.table(pd.DataFrame(covered).style.set_properties(**{'font-style': 'italic'}))
        for field in ('geny_parsing_motifs', 'geny_parsing_version'):
            st.markdown(f"*{labels[field]}*")
            counts = Counter(value for r in rows
                             for value in str(r.get(labels[field]) or 'Non analysé').split(', '))
            st.table(pd.DataFrame(counts.most_common(), columns=['Valeur', 'Lignes'])
                     .style.set_properties(**{'font-style': 'italic'}))
    else:
        context = ('Cheval', 'Date', 'Hippodrome', 'Discipline', 'Classement')
        names = sorted({str(r.get('Cheval')) for r in rows if r.get('Cheval')})
        if not names:
            st.info("Aucun historique publié.")
            return
        name = st.selectbox("Cheval", names, index=None)
        if name:
            selected_rows = [r for r in rows if str(r.get('Cheval')) == name]
            st.html(tableau_geny(selected_rows, context, GENY_HISTORIQUE))


st.title("TROT Analytics")
st.caption("Courses, pronostics et résultats · Lecture seule")

# Fail closed even if a public code repository is used for deployment.
# A separate app password prevents accidental public disclosure.
try:
    import hmac
    expected=str(st.secrets["app_password"])
    if len(expected)<16: raise ValueError("Mot de passe trop court")
except Exception:
    st.warning("Configuration sécurisée requise. Aucun accès aux données.")
    st.stop()
if not st.session_state.get("authenticated"):
    with st.form("auth"):
        supplied=st.text_input("Code d’accès",type="password")
        submitted=st.form_submit_button("Connexion")
    if submitted:
        if hmac.compare_digest(supplied,expected):
            st.session_state.authenticated=True
            st.rerun()
        else: st.error("Accès refusé.")
    st.stop()

with st.sidebar:
    st.caption("Version interface : 2026.12 · Vue course")
    actualiser = st.button("Actualiser")
    deconnexion = st.button("Déconnexion")
if actualiser:
    read_registry.clear()
    read_geny_history.clear()
    read_view.clear()
    lire_couverture.clear()
if deconnexion:
    st.session_state.authenticated=False
    st.rerun()
try:
    with st.spinner("Lecture du registre…"):
        courses,results,kpis,quality_history,supervision,loaded=read_registry()
except Exception:
    st.error("Registre inaccessible ou configuration incompatible. Aucune donnée simulée.")
    st.stop()
now=datetime.now(timezone.utc)
st.sidebar.caption("Registre lu à " + afficher_instant(loaded) + " (Paris).")
page=st.radio("Navigation",["Accueil","Courses","Résultats","Performance","Historique","Référentiels","Comparatif ML","Qualité"],horizontal=True, label_visibility="collapsed", key="navigation")
if page in ("Accueil","Courses","Résultats"):
    filtres_programme = st.popover("Date et hippodrome")
    day = filtres_programme.date_input("Date", value=now.astimezone(PARIS).date(),
                                      format="DD/MM/YYYY", key="date_consultation").isoformat()
    groups={}
    for row in courses:
        if str(row.get("Date"))==day and row.get("Clé course (technique)"):
            groups.setdefault(row["Clé course (technique)"],[]).append(row)
    groups=dict(sorted(groups.items(),key=lambda kv: str(kv[1][0].get("Départ (Paris)",""))))
    hips=sorted({str(rows[0].get("Hippodrome","")) for rows in groups.values()} | ({str(r.get("Hippodrome","")) for r in results if str(r.get("Date"))==day} if page=="Résultats" else set()))
    hip = filtres_programme.selectbox("Hippodrome", ["Tous"] + hips, key="hippodrome_consultation")
    st.caption(f"{day[8:10]}/{day[5:7]}/{day[:4]} · {hip if hip != 'Tous' else 'Tous les hippodromes'}")
    groups={key:rows for key,rows in groups.items() if hip=="Tous" or rows[0].get("Hippodrome")==hip}
    day_results=[r for r in results if str(r.get("Date"))==day and (hip=="Tous" or r.get("Hippodrome")==hip)]
if page=="Accueil":
    def ouvrir_courses():
        st.session_state["navigation"] = "Courses"

    if groups:
        st.button("Voir les pronostics et les partants", type="primary", on_click=ouvrir_courses)
    cols=st.columns(2)
    cols[0].metric("Courses",len(groups))
    cols[1].metric("TOP3 directs",sum(bool(selected(r,"direct")) for r in groups.values()))
    cols=st.columns(2)
    cols[0].metric("TOP3 ML",sum(bool(selected(r,"ml")) for r in groups.values()))
    total=sum(len(r) for r in groups.values())
    hist=sum((number(h.get("Historique · Nb performances récupérées")) or 0)>0 for r in groups.values() for h in r)
    cols[1].metric("Historiques disponibles",f"{hist}/{total}")
    if total: st.progress(hist/total,text="Couverture des participations")
    if not groups: st.info("Aucune course dans le registre pour ce filtre.")
    coverage = couverture_reunions(groups, now)
    if coverage:
        st.subheader("Couverture des prochaines réunions")
        st.dataframe(pd.DataFrame(coverage), hide_index=True, use_container_width=True)
    st.subheader("Prochains départs")
    upcoming=[r[0] for r in groups.values() if timestamp(r[0].get("Départ (Paris)")) and timestamp(r[0]["Départ (Paris)"])>now]
    if upcoming:
        table = pd.DataFrame(upcoming).reindex(columns=["Course R/C","Hippodrome","Départ (Paris)","Discipline"])
        table["Départ (Paris)"] = table["Départ (Paris)"].map(afficher_instant)
        st.dataframe(table,hide_index=True,use_container_width=True)
    else: st.caption("Aucun départ futur enregistré pour cette date.")
elif page=="Courses":
    def badges(libelles):
        return " ".join(
            f'<span style="background-color:{fond};color:{texte};padding:.15em .45em;'
            f'border-radius:.25em;font-weight:bold">{icone} {libelle}</span>'
            for libelle in libelles if libelle in PALETTE
            for fond, texte, icone in (PALETTE[libelle],)
        )

    if not groups:
        st.info("Aucune course pour cette date et cet hippodrome. Change la date ou élargis le filtre.")
    else:
        def libelle_course(key):
            row = groups[key][0]
            depart = timestamp(row.get("Départ (Paris)"))
            heure = depart.astimezone(PARIS).strftime("%H:%M") if depart else "Heure inconnue"
            return " · ".join(str(item) for item in (
                heure, row.get("Course R/C"), row.get("Hippodrome"), row.get("Course · Nom PMU")
            ) if item)

        keys = list(groups)
        heures = {k: timestamp(groups[k][0].get("Départ (Paris)")) for k in keys}
        prochain = min((k for k in keys if heures[k] and heures[k] > now),
                       key=heures.__getitem__, default=None)
        dernier = max((k for k in keys if heures[k]), key=heures.__getitem__, default=keys[0])
        selection_key = "course_consultation"
        scope = (day, hip)
        if (st.session_state.get("selection_scope") != scope
                or st.session_state.get(selection_key) not in keys):
            st.session_state.pop(selection_key, None)
        st.session_state["selection_scope"] = scope
        course = st.selectbox("Course", keys, index=keys.index(prochain or dernier),
                              format_func=libelle_course, key=selection_key)
    for key, rows in ([(course, groups[course])] if groups else []):
        first = rows[0]
        depart = timestamp(first.get("Départ (Paris)"))
        titre = str(first.get("Course · Nom PMU") or first.get("Course R/C") or "Course")
        with st.container():
            st.subheader(titre, anchor=False)
            st.caption("Course passée — prévisions archivées" if depart and depart<=now else "Prévisions stockées · non recalculées")
            discipline = {"TROT_ATTELE": "Trot attelé", "TROT_MONTE": "Trot monté"}.get(
                first.get("Discipline"), first.get("Discipline"))
            conditions = str(first.get("Conditions de course") or "")
            gains = re.search(
                r"\b(?:n['’]ayant pas gagné|ayant gagné|à réclamer pour)\s+[^.;]+"
                r"(?:[., \u202f]\d{3}\b[^.;]*)*", conditions, re.IGNORECASE)
            count = sum(row.get("Non-partant (NP)") == "PARTANT" for row in rows)
            count_label = f"{count} partant{'s' if count > 1 else ''}" if all(
                row.get("Non-partant (NP)") in ("PARTANT", "NON_PARTANT") for row in rows
            ) else f"{len(rows)} inscrits"

            def fmt(value, unit):
                value = number(value)
                return f"{value:,.0f} {unit}".replace(",", "\u202f") if value is not None else ""

            for items in (
                (discipline, first.get("Course · Catégorie PMU"),
                 fmt(first.get("Distance (m)"), "m"), fmt(first.get("Course · Allocation (€)"), "€")),
                (first.get("Course · Âges admis"), gains.group() if gains else None,
                 first.get("Course · Parcours"), first.get("Course · Mode de départ")),
                (count_label,),
            ):
                context = " · ".join(str(value) for value in items if value)
                if context:
                    st.caption(context)
            if conditions:
                with st.popover("Conditions détaillées"):
                    st.write(conditions)
            st.markdown("#### Les pronostics")
            st.caption("Sélections enregistrées · aucun nouveau calcul.")
            direct_card, ml_card, cotes_card = st.columns(3)
            for card, method, title in ((direct_card, "direct", "TOP3 direct"), (ml_card, "ml", "TOP3 ML actif (logistique)")):
                with card.container(border=True):
                    chosen = selected(rows, method)
                    if chosen:
                        st.markdown("**" + title + " : " + " — ".join(str(h["N°"]) for h in chosen) + "**")
                        st.caption(" / ".join(str(h.get("Cheval", "")) for h in chosen))
                    else:
                        st.caption(title + " : sélection indisponible ou non vérifiée")
            with cotes_card.container(border=True):
                odds_top3 = selected(rows, "cotes")
                if odds_top3:
                    state = " (partiel)" if odds_top3[0].get("Cotes · État") == "PARTIEL" else ""
                    st.markdown(f"**TOP3 Cotes{state}** · " + " — ".join(str(h["N°"]) for h in odds_top3))
                    st.caption(" / ".join(str(h.get("Cheval", "")) for h in odds_top3))
                else:
                    st.caption("TOP3 Cotes indisponible")
            st.caption("Autres modèles ML · prévisions H−2 figées")
            try:
                alternatives = predictions(rows, comparison_index(read_view(COMPARE)))
            except Exception:
                alternatives = {}
            for card, model in zip(st.columns(3), MODELS):
                with card.container(border=True):
                    pick = alternatives.get(model)
                    if pick:
                        st.markdown("**TOP3 " + LABELS[model] + " : " + " — ".join(map(str, pick["numbers"])) + "**")
                        st.caption(" / ".join(pick["names"]))
                        if not pick["prospective"]:
                            st.caption("Hors mesure prospective")
                    else:
                        st.caption("TOP3 " + LABELS[model] + " : non publié ou non vérifiable")
            with st.popover("Détails des pronostics"):
                for method, title in (("direct", "direct"), ("ml", "ML")):
                    chosen = selected(rows, method)
                    winner_label = "Gagnant potentiel " + title
                    if chosen and chosen[0].get(winner_label + " · Sélection") == "OUI":
                        winner = chosen[0]
                        st.markdown(f"**{winner_label} : {winner['N°']} — {winner.get('Cheval') or '—'}**")
                    else:
                        st.caption(winner_label + " : indisponible")
                calcul = afficher_instant(first.get("TOP3 direct · Calcul UTC"))
                st.caption("Calcul direct : " + (calcul + " (Paris)" if calcul else "non renseigné"))
                st.caption("ML : " + str(first.get("ML · État du modèle") or "non renseigné"))
            np = [str(h["N°"]) for h in rows if h.get("Non-partant (NP)") == "NON_PARTANT"]
            if np:
                st.caption("Non-partants enregistrés : " + ", ".join(np))
            odds = []
            odds_times = []
            for row in rows:
                value, stamp = cote_affichee(row, depart, now)
                odds.append(value)
                if stamp:
                    odds_times.append(stamp)
            latest_odds = max(odds_times, default=None)
            if latest_odds:
                st.caption("Dernier relevé PMU à " + afficher_instant(latest_odds)
                           + " (Paris)")
            confirms = [(row, cote) for row, cote in zip(rows, odds) if row.get("Non-partant (NP)") == "PARTANT"]
            if confirms:
                couverts = sum(cote is not None for _, cote in confirms)
                historiques = sum((number(row.get("Historique · Nb performances récupérées")) or 0) > 0
                                   for row, _ in confirms)
                st.caption(f"Données disponibles · Cotes {couverts}/{len(confirms)} · "
                           f"Historiques {historiques}/{len(confirms)} partants confirmés")

            avis_coverage = coverage_comments(rows)
            st.caption("Commentaires publiés · " + " · ".join(
                f"{source} {n}/{total}" for source, (n, total) in avis_coverage.items())
                + " · Statuts et bruits seuls non comptés.")
            st.markdown("#### Les partants")
            with st.popover("Filtres et colonnes"):
                profil_filtre = st.multiselect(
                    "Filtrer les partants par profil",
                    [*PROFILES, NON_EVALUABLE, AUCUN_PROFIL, HORS_PERIMETRE], key="profils_filtre")
                geny_filtre = st.multiselect("Filtrer par correspondance PMU–Geny", list(STATUTS_GENY),
                                            format_func=lambda code: STATUTS_GENY[code][0])
                details_partants = st.checkbox("Afficher les colonnes détaillées", key="details_partants")
                st.caption("Un profil absent n’empêche pas un pronostic.")
            visibles = [
                (not profil_filtre or bool(set(profil_filtre).intersection(profiles_in(SEPARATEUR_PROFILS.join(profils_ligne(row))))))
                and (not geny_filtre or statut_ligne(row) in geny_filtre)
                for row in rows
            ]
            if not any(visibles):
                st.caption("Aucun partant pour les filtres sélectionnés.")
                continue
            columns = ["N°", "Cheval", COLONNE_GENY, "Historique courant", "Cote PMU", "Âge (ans)", COLONNE_PROFIL, COLONNE_INDICES, "Ferrure", "Musique PMU",
                       "Non-partant (NP)", "Historique · Nb performances récupérées",
                       "Données actuelles · Mise à jour UTC"]
            partants = pd.DataFrame(rows)
            columns.extend(field for field in DETAIL if field not in columns and field in partants)

            if "Statut Geny" in columns:
                columns.remove("Statut Geny")
                columns.insert(2, "Statut Geny")
            partants["Cote PMU"] = odds
            partants[COLONNE_GENY] = [STATUTS_GENY[statut_ligne(row)][0] for row in rows]
            partants["Historique courant"] = [
                libelle_historique(row.get("Historique · État")) for row in rows
            ]
            if "Ferrure" not in partants and "Ferrure · Course du jour" in partants:
                partants = partants.rename(columns={"Ferrure · Course du jour": "Ferrure"})
            for field in ("Autostart · Position assignée", "Autostart · Ligne", "Départ · Recul (m)"):
                if field in partants:
                    partants[field] = [
                        number(row.get(field)) if row.get("Non-partant (NP)") == "PARTANT" else None
                        for row in rows
                    ]
                    if partants[field].notna().any():
                        columns.append(field)
            partants = partants.reindex(columns=columns)
            partants["Données actuelles · Mise à jour UTC"] = partants["Données actuelles · Mise à jour UTC"].map(
                afficher_instant)
            partants = partants.rename(columns={"Données actuelles · Mise à jour UTC": "Données actuelles · Mise à jour (Paris)"})
            partants[COLONNE_PROFIL] = [SEPARATEUR_PROFILS.join(profils_ligne(row)) for row in rows]
            partants = partants.loc[visibles]
            styles = partants[COLONNE_PROFIL].map(lambda valeur: libelles_profils(valeur)[:1]).map(
                lambda profils: PALETTE.get(profils[0]) if profils else None)
            styles = styles.map(lambda couleur: (
                f"background-color: {couleur[0]}; color: {couleur[1]}; font-weight: bold"
                if couleur else ""))
            fonds_geny = {label: fond for label, fond in STATUTS_GENY.values()}
            partants = partants.style.apply(lambda _: styles, subset=["Cheval", COLONNE_PROFIL])
            partants = partants.map(lambda label: f"background-color: {fonds_geny[label]}; color: #172033",
                                   subset=[COLONNE_GENY])
            colonnes_compactes = ("N°", "Cheval", "Cote PMU", "Ferrure", "Non-partant (NP)",
                                  COLONNE_PROFIL, "Historique courant")
            st.dataframe(partants, hide_index=True, use_container_width=True,
                         column_order=None if details_partants else colonnes_compactes,
                         column_config={"N°": st.column_config.NumberColumn(width="small"),
                                        "Cote PMU": st.column_config.NumberColumn(format="localized", width="small"),
                                        "Non-partant (NP)": st.column_config.TextColumn("Statut")})
            fiches = [row for row, visible in zip(rows, visibles) if visible]
            if observations := tableau_observations(fiches, IPR):
                st.markdown("#### Indice de performance relative")
                st.html(observations)
            st.markdown("#### La fiche individuelle")
            fiches_par_numero = {str(row["N°"]): row for row in fiches}
            fiche_key = f"fiche_{key}"
            if st.session_state.get(fiche_key) not in fiches_par_numero:
                st.session_state.pop(fiche_key, None)
            fiche = st.selectbox("Fiche cheval", list(fiches_par_numero), index=None,
                                 format_func=lambda n: f"{n} · {fiches_par_numero[n]['Cheval']}",
                                 placeholder="Choisir un cheval", key=fiche_key)
            if fiche is not None:
                row = fiches_par_numero[fiche]
                st.write(STATUTS_GENY[statut_ligne(row)][0])
                st.write(libelle_historique(row.get("Historique · État")))
                if row.get("Détail du rapprochement Geny"):
                    st.text(row["Détail du rapprochement Geny"])
                libelles = profils_ligne(row)
                if rendu := badges(libelles):
                    st.html(rendu)
                else:
                    st.text(SEPARATEUR_PROFILS.join(libelles) or "Non-partant")
                st.text(str(row.get(COLONNE_INDICES) or "Aucun indice archivé pour cette fiche."))
                if row.get("Non-partant (NP)") == "PARTANT":
                    engagement = ecart_plafond(row.get("Conditions de course"), row.get("Gains carrière (€)"))
                    if engagement:
                        plafond, gains, ecart = engagement
                        format_euros = lambda valeur: f"{valeur:,.2f}".replace(",", " ").replace(".", ",") + " €"
                        st.markdown(f"*Engagement PMU · {format_euros(gains)} de gains carrière, "
                                    f"{format_euros(ecart)} sous le plafond de {format_euros(plafond)}*")
                        st.caption("Programme et gains PMU · hors prédictions")
                if statut := row.get("Statut Geny"):
                    st.caption(f"Statut Geny · {statut}")
                if avis := row.get("Avis synthétisé"):
                    st.markdown("#### Avis synthétisé")
                    st.text(avis)
                for libelle, champ in (("Commentaire ZEturf", "ZEturf · Commentaire avant course"),
                                       ("Bruit d’écurie ZEturf", "ZEturf · Bruit d’écurie")):
                    if avis := row.get(champ):
                        st.markdown(f"#### {libelle}")
                        st.text(avis)
                if source := row.get("ZEturf · Source et capture UTC"):
                    st.caption(source)
                if row.get("Driver / Jockey"):
                    st.markdown("#### Tandem du jour")
                    for champ in ("Driver / Jockey", "Cheval–driver · Courses attestées (365 j)",
                                  "Cheval–driver · Podiums (%, 365 j)", "Cheval–driver · Source ou état"):
                        if row.get(champ) not in ("", None):
                            st.text(f"{champ} : {row[champ]}")
                if avis := row.get("Avis expert PMU"):
                    st.markdown("#### Avis expert PMU")
                    st.text(avis)
                    if source := row.get("Source PMU · URL et collecte UTC"):
                        st.caption(source)
                    if mentions := relever_mentions(avis):
                        st.caption("Repères textuels expérimentaux · hors prédictions")
                        for libelle, extrait in mentions.items():
                            st.markdown(f"*{libelle} · « {extrait} »*")
elif page=="Résultats":
    st.caption("Matching en % · uniquement sur preuves disponibles. Absence ≠ 0 %. ML non évaluable sans preuve enregistrée.")
    st.subheader("Simulation fictive · 5 € par course")
    sim = simulation_summary(results)
    a, b, c, d = st.columns(4)
    a.metric("Mises dénouées", f"{sim['stake']:.2f} €")
    b.metric("Net cumulé", f"{sim['net']:+.2f} €")
    c.metric("ROI cumulé", f"{sim['roi']:.1f} %" if sim['roi'] is not None else "N/D")
    d.metric("Réussite", f"{sim['success']:.1f} %" if sim['success'] is not None else "N/D")
    st.caption(f"Campagne complète : {sim['n']} sélections, {sim['pending']} en attente. Cote gagnant indicative ; rapport e-PMU définitif pour le calcul.")
    st.caption("Toute la campagne, indépendamment du filtre de date et d’hippodrome. Aucun pari réel.")
    sim_rows = campaign_rows(results)
    if sim_rows:
        st.dataframe(pd.DataFrame(sim_rows), hide_index=True, use_container_width=True)
    else:
        st.info("Aucune simulation publiée.")
    st.subheader("Résultats de la journée sélectionnée")
    table=[]
    for r in day_results:
        direct_score = result_matching(r, "direct", now)
        recorded_state = r.get("Évaluation · État")
        display_state = recorded_state
        if direct_score is not None and recorded_state != "EVALUE":
            display_state = "EVALUE_DIRECT"
        row = {"Course":r.get("Course R/C"),
            "Direct":r.get("TOP3 direct · Chevaux"),"Direct · Noms":r.get("TOP3 direct · Noms"),
            "ML":r.get("TOP3 ML · Chevaux"),"ML · Noms":r.get("TOP3 ML · Noms"),
            "Podium enregistré":r.get("Arrivée · N° officiels"),"Podium · Noms":r.get("Arrivée · Noms officiels"),
            "Direct (%)":direct_score,
            "ML (%)":result_matching(r,"ml",now),
            "État":display_state,
            "ML statut":r.get("ML · Statut"),
            "ML non évalué":r.get("ML · Motif non évalué"),
            "Calcul Direct (Paris)":afficher_instant(r.get("TOP3 direct · Heure calcul UTC")),
            "Calcul ML (Paris)":afficher_instant(r.get("TOP3 ML · Heure calcul UTC")),
            "Départ prévu (Paris)":afficher_instant(r.get("Départ (Paris)")),
            "Arrivée lue dans le flux PMU (Paris)":afficher_instant(r.get("Arrivée · Vérifiée UTC")),
            "Conclusion Direct / ML":r.get("Évaluation · Conclusion")}
        for mode in ("direct", "ML"):
            for field in ("N°", "Nom", "Rang officiel", "Verdict"):
                key = f"Gagnant potentiel {mode} · {field}"
                row[key] = r.get(key) or None
            key = f"Gagnant potentiel {mode} · Nom"
            top3 = "TOP3 direct" if mode == "direct" else "TOP3 ML"
            names = str(r.get(top3 + " · Noms") or "").split(" · ")
            numbers = str(r.get(top3 + " · Chevaux") or "").split(",")
            winner = number(r.get(f"Gagnant potentiel {mode} · N°"))
            row[key] = names[0] if winner and winner == number(numbers[0]) and len(names) == 3 else None
        row.update({field: r.get(field) for field in SIM_FIELDS})
        row["Jalon comparé"] = r.get("Jalon comparé") or None
        table.append(row)
    if not table: st.info("Aucun bilan enregistré.")
    else:
        df=pd.DataFrame(table)
        st.dataframe(df,hide_index=True,use_container_width=True)
        for result in day_results:
            diagnostic = result.get("Écarts au podium · Diagnostic")
            if diagnostic:
                with st.expander(f"{result.get('Course R/C', '')} · Écarts au podium"):
                    st.text(diagnostic)
        both=df.dropna(subset=["Direct (%)","ML (%)"])
        c=st.columns(2)
        for col,field in zip(c,["Direct (%)","ML (%)"]):
            vals=df[field].dropna()
            col.metric(field,f"{vals.mean():.1f} %" if len(vals) else "N/D",help=f"{len(vals)} courses évaluables")
        if len(both):
            st.caption(f"Comparaison à périmètre identique : {len(both)} courses")
            st.plotly_chart(px.bar(both,x="Course",y=["Direct (%)","ML (%)"],barmode="group",range_y=[0,100]),use_container_width=True)
        else: st.info("Pas encore de comparaison ML/direct vérifiable sur un périmètre commun.")
elif page=="Performance":
    coverage = lire_serie(now)
    comparison = performance_rows(results, now)
    dates = [row["date"] for row in [*(coverage or []), *comparison]]
    period = ()
    if dates:
        start, end = min(dates), max(dates)
        period = st.date_input("Période", value=(start, end), min_value=start, max_value=end,
                               format="DD/MM/YYYY", key="performance_period")
    if dates and len(period) != 2:
        st.info("Sélectionner les deux dates de la période.")
    else:
        render_couverture(coverage, period)
        if period:
            from trot_analytics.winner_view import render_winners

            render_winners(results, courses, period, now)
        if period:
            from trot_analytics.model_comparison_view import render_model_comparison
            try:
                alternative_rows = read_view(COMPARE)
            except Exception:
                alternative_rows = []
            render_model_comparison(results, courses, alternative_rows, period, now)
        render_performance(comparison, period)
elif page=="Historique":
    render_geny(page)
elif page in ("Référentiels", "Comparatif ML"):
    tab = COMPARE if page == "Comparatif ML" else st.radio("Onglet", [REF, TANDEM], horizontal=True)
    st.subheader(tab)
    if tab == COMPARE:
        st.caption("Deux modèles figés en comparaison sur la même photo H−2, distincts du ML actif. Aucun nouveau calcul.")
        day = st.date_input("Date des courses", value=now.astimezone(PARIS).date(),
                            format="DD/MM/YYYY", key="date_comparatif").isoformat()
        options = dict(day=day)
    else:
        st.caption("Registre courant, distinct du contexte archivé d'une prédiction.")
        horse = st.text_input("Nom ou identifiant du cheval", key="ref_cheval")
        options = dict(horse=horse)
        if tab == REF:
            options["profile"] = st.selectbox("Profil", ["Tous", *PROFILES], key="ref_profil")
        else:
            st.caption("Tandems distinctifs : les résultats rapportés aux sorties du duo sont comparés au reste de la carrière. Vide = pas d'écart retenu ou recul insuffisant.")
    try:
        shown = filter_view(tab, read_view(tab), **options)
        st.caption(f"{len(shown)} lignes publiées.")
        st.dataframe(pd.DataFrame(shown).reindex(columns=FIELDS[tab]), hide_index=True, use_container_width=True)
    except Exception:
        st.warning("Onglet indisponible ou schéma modifié. Les autres vues restent accessibles.")
else:
    if supervision:
        with st.expander("Supervision de la production PMU"):
            for row in supervision:
                for column in ("Dernière preuve (Paris)", "Prochaine échéance (Paris)"):
                    value = row.get(column)
                    if isinstance(value, (int, float)):
                        row[column] = (EPOCH + timedelta(days=value)).strftime(DATETIME_DISPLAY)
            st.dataframe(supervision, hide_index=True, use_container_width=True,
                         column_config={"Source pmu-data": st.column_config.LinkColumn("Preuve Git")})
    render_quality(kpis,courses=courses,history=quality_history)
    with st.expander("Liste nominative des correspondances PMU–Geny"):
        filtre = st.multiselect("Statuts à afficher", list(STATUTS_GENY),
                                format_func=lambda code: STATUTS_GENY[code][0], key="qualite_geny")
        from collections import defaultdict
        chevaux = defaultdict(set)
        for row in courses:
            code = statut_ligne(row)
            if row.get("Cheval") and (not filtre or code in filtre):
                chevaux[(row["Cheval"], code)].add(f"{row.get('Date', '')} {row.get('Course R/C', '')}")
        st.dataframe([{"Cheval": nom, COLONNE_GENY: STATUTS_GENY[code][0],
                       "Engagements": ", ".join(sorted(engagements))}
                      for (nom, code), engagements in sorted(chevaux.items())],
                     hide_index=True, use_container_width=True)
    with st.expander("Couverture des champs Geny"):
        if st.checkbox("Afficher la couverture Geny"):
            render_geny(page)

