"""Compact, read-only presentation of the published quality indicators."""
from collections import OrderedDict
from .dates import (
    PARIS, afficher_date, afficher_indicateur, afficher_instant, afficher_valeur_kpi, indicateur_horodate,
)
from .logic import number,timestamp
from .correspondance_geny import KPI_PREFIX

CRITERES_SECTION = 'Qualité des critères prédictifs'
CRITERES_PREFIX = 'Qualité prédictive · '

TOTAL_FIELD = "Total de référence (automatique)"
COLUMNS = ["Indicateur", "Description", "Nombre / valeur", "Total"]


def display_value(value, *, rate=False):
    if value is None or value == "":
        return "—"
    numeric = number(value)
    if numeric is None:
        return afficher_instant(value) or str(value)
    if rate:
        return f"{numeric * 100:.1f}".replace(".", ",") + " %"
    if numeric.is_integer():
        return f"{int(numeric):,}".replace(",", "\u202f")
    return f"{numeric:,.2f}".replace(",", "\u202f").replace(".", ",")


def is_rate(label):
    return label.startswith(("Taux", "Maturité ML · Taux", "Maturité ML · Couverture ·", "Cotes PMU · Taux", CRITERES_PREFIX))


def est_jalon_archive(label):
    return " quotidien · " not in label and label.startswith(
        ("Échéances · H1 ", "Échéances · H2 ", "Échéances · H-2 ", "Échéances · H-3 "))


def quality_sections(kpis, query=""):
    """Keep the source denominator; no ratio or total is inferred by the UI."""
    sections = OrderedDict()
    query = query.strip().casefold()
    for row in kpis:
        label = str(row.get("Indicateur") or "").strip()
        if not label:
            continue
        definition = str(row.get("Définition / réserve") or "").strip()
        dimension = str(row.get("Dimension") or "Autres").strip() or "Autres"
        # These new metrics can still be published under the generic ML dimension.
        if label.startswith("Maturité ML · "):
            dimension = "Maturité ML"
        elif label.startswith(CRITERES_PREFIX):
            dimension = CRITERES_SECTION
        elif label.startswith("Autostart prospectif · "):
            dimension = "Autostart prospectif"
        elif est_jalon_archive(label):
            dimension = "Échéances · Archives des anciens jalons"
        elif label.startswith(("Échéances · ", "H+30 · ")):
            dimension = "Échéances"
        elif label.startswith("Collecte · "):
            dimension = "Collecte"
        elif label.startswith(("J · ", "J+1 · ", "Registre · ")):
            dimension = "Lecture Sheets J/J+1"
        elif label.startswith(KPI_PREFIX):
            dimension = "Correspondance PMU–Geny"
        elif label.startswith("Historique courant · "):
            dimension = "Historique courant"
        elif label.startswith("Rattrapage · "):
            dimension = "Rattrapage"
        if query and query not in f"{dimension} {label} {definition}".casefold():
            continue
        sections.setdefault(dimension, []).append({
            "Indicateur": afficher_indicateur(label),
            "Description": definition or "—",
            "Nombre / valeur": display_value(afficher_valeur_kpi(label, row.get("Valeur (automatique)")), rate=is_rate(label)),
            "Total": display_value(row.get(TOTAL_FIELD)),
        })
    return sections


def render_decisions(kpis, history):
    import pandas as pd
    import streamlit as st
    from .quality_schema import AXES, DELTAS, PROGRESS, SOURCE_HEADERS

    selection = st.selectbox("Axe", ["Tous les axes", *AXES], key="quality_axis")
    st.caption("Écarts et évolutions en points pour les pourcentages. — indique une mesure indisponible.")
    for axis in AXES:
        if selection not in ("Tous les axes", axis):
            continue
        rows = [r for r in kpis if r["Dimension"] == axis]
        if not rows:
            continue
        table = []
        for r in rows:
            rate = r.get("Unité") == "%"
            def delta(key):
                value = number(r.get(key))
                if value is None:
                    return "—"
                return f"{value * 100:+.1f} pts" if rate else f"{value:+.3g}"
            table.append({
                "Indicateur": r["Indicateur"],
                "Valeur": display_value(r.get(SOURCE_HEADERS[2]), rate=rate),
                "Cible": display_value(r.get("Cible"), rate=rate),
                "Population": display_value(r.get(SOURCE_HEADERS[4])),
                "Écart": delta("Écart à la cible"),
                "Complétude": display_value(r.get("Complétude"), rate=True),
                **{name.removeprefix("Évolution "): delta(name) for name in DELTAS},
                "Tendance": r.get("Tendance", ""),
                PROGRESS: number(r.get(PROGRESS)),
                "Définition": r.get(SOURCE_HEADERS[3], ""),
                "Blocage": r.get("Blocage", ""),
                "Prochaine étape": r.get("Prochaine étape", ""),
            })
        frame = pd.DataFrame(table)
        frame = frame.drop(columns=[key for key in frame if key != "Indicateur"
                                    and all(pd.isna(v) or v in ("", "—") for v in frame[key])])
        st.subheader(axis)
        st.dataframe(frame, hide_index=True, width="stretch", column_config={
            PROGRESS: st.column_config.ProgressColumn(PROGRESS, min_value=0, max_value=1, format="percent"),
            "Indicateur": st.column_config.TextColumn(pinned=True),
        })
    if history:
        with st.expander("Relevés conservés dans Historique qualité"):
            from .quality_dates import history_series
            from datetime import date
            try:
                series = history_series(history, date.min, date.max)
            except ValueError:
                st.info("Certains relevés ne peuvent pas être rapprochés.")
                return
            definitions = {r["Indicateur"]: r.get(SOURCE_HEADERS[3]) for r in kpis
                           if (selection == "Tous les axes" or r["Dimension"] == selection)}
            series = [r for r in series if r["Indicateur"] in definitions
                      and r.get(SOURCE_HEADERS[3]) == definitions[r["Indicateur"]]
                      and number(r.get(SOURCE_HEADERS[2])) is not None]
            if not series:
                st.info("Aucun relevé comparable pour les indicateurs affichés.")
                return
            indicator = st.selectbox("Indicateur à suivre", sorted({r["Indicateur"] for r in series}),
                                     key="quality_decision_trend")
            points = [r for r in series if r["Indicateur"] == indicator]
            st.line_chart(pd.DataFrame({"Date": [p["Date"] for p in points],
                                        "Valeur": [number(p[SOURCE_HEADERS[2]]) for p in points]}), x="Date")


def render_quality(kpis, courses=None, history=None):
    import pandas as pd
    import streamlit as st
    from datetime import datetime
    from .quality_dates import cohort_metrics, daily_series, history_series, latest_history, date_rows
    from .quality_schema import PROGRESS

    if any(PROGRESS in row or "Unité" in row for row in kpis):
        render_decisions(kpis, history)
        return

    modes=["Courses de la période", "Relevés historiques", "Registre actuel"] if courses is not None else ["Registre actuel"]
    controls=st.columns(2)
    mode=controls[0].selectbox("Lecture des indicateurs",modes,key="quality_mode")
    series=[]
    if mode!="Registre actuel":
        today=datetime.now(PARIS).date()
        interval=controls[1].date_input("Période — une date ou un intervalle",value=(today,today),format="DD/MM/YYYY",key="quality_period")
        if len(interval)!=2:
            st.info("Choisissez la date de fin ; pour une seule journée, choisissez deux fois la même date.")
            return
        start,end=interval
        if mode=="Courses de la période":
            st.caption("État actuel des données des courses de la période. Cette comparaison ne reconstitue pas leur état passé.")
            if not date_rows(courses or [],'Date',start,end):
                st.info("Aucune course enregistrée pour cette période.")
                return
            kpis=cohort_metrics(courses,start,end)
            series=daily_series(courses,start,end)
        else:
            st.caption("Dernier relevé conservé pour chaque jour d’observation, heure de Paris. La journée en cours reste actualisable.")
            try:series=history_series(history or [],start,end)
            except ValueError:
                st.error("Historique incohérent : vérifiez les doublons et les dates des relevés.")
                return
            kpis,latest=latest_history(series)
            if not kpis:
                st.info("Aucun relevé conservé pour cette période. Le passé n’est pas reconstitué à partir des valeurs actuelles.")
                return
            st.caption("Tableaux : dernier relevé de la période, le "+str(afficher_date(latest))+". Évolution : ensemble des relevés sélectionnés.")
            observed=max(timestamp(r['Relevé UTC']) for r in kpis)
            st.caption("Observation : "+afficher_instant(observed)+" (Paris).")
    else:
        st.caption("Indicateurs globaux actuels du registre, sans filtre de date.")
    if not any(row.get("Indicateur") for row in kpis):
        st.info("KPI indisponibles.")
        return
    sections = quality_sections(kpis)
    filters = st.columns(2)
    section = filters[0].selectbox("Section", ["Toutes les sections", *sections], key="quality_section")
    query = filters[1].text_input("Rechercher un indicateur", placeholder="Ferrure, historique, ML…", key="quality_search")
    visible = quality_sections(kpis, query)
    if section != "Toutes les sections":
        visible = {section: visible[section]} if section in visible else {}
    count = sum(len(rows) for rows in visible.values())
    st.caption(f"{count} indicateurs · {len(visible)} sections · Total : valeur de référence publiée ; — : non renseigné.")
    if not visible:
        st.info("Aucun indicateur ne correspond à ces filtres.")
        return
    if series:
        numeric = [r for r in series if not indicateur_horodate(r.get('Indicateur'))
                   and number(r.get('Valeur (automatique)')) is not None]
        if section == CRITERES_SECTION:
            numeric = [r for r in numeric if r['Indicateur'].startswith(CRITERES_PREFIX)]
        labels=sorted({r['Indicateur'] for r in numeric})
        with st.expander("Évolution d’un indicateur",expanded=False):
            st.caption("Les totaux de référence sont affichés pour comparer des périmètres qui peuvent évoluer.")
            if labels:
                choice=st.selectbox("Indicateur à suivre",labels,key="quality_trend")
                points=sorted([r for r in numeric if r['Indicateur']==choice],key=lambda r:r['Date'])
                rate=is_rate(choice)
                frame=pd.DataFrame([{'Date':afficher_date(r['Date']),'Valeur (%)' if rate else 'Valeur':number(r['Valeur (automatique)'])*(100 if rate else 1)} for r in points])
                if len(frame)>1:
                    import plotly.express as px
                    frame['Date'] = pd.to_datetime(frame['Date'], format='%d/%m/%Y')
                    fig = px.line(frame, x='Date', y=frame.columns[1], height=220)
                    fig.update_xaxes(tickformat='%d/%m/%Y', hoverformat='%d/%m/%Y')
                    st.plotly_chart(fig, width="stretch")
                else:st.info("Un seul jour disponible : il faut au moins deux dates pour observer une évolution.")
                st.dataframe(pd.DataFrame([{'Date':afficher_date(r['Date']),'Nombre / valeur':display_value(r.get('Valeur (automatique)'),rate=rate),
                                           'Total':display_value(r.get(TOTAL_FIELD))} for r in points]),hide_index=True,width="stretch",height=min(250,35*(len(points)+1)+3))
            else:st.info("Aucune valeur numérique disponible pour tracer une évolution.")
    for index, (dimension, rows) in enumerate(visible.items()):
        with st.expander(f"{dimension} · {len(rows)} indicateurs", expanded=index == 0):
            st.dataframe(
                pd.DataFrame(rows, columns=COLUMNS),
                column_config={
                    "Indicateur": st.column_config.TextColumn(width="medium"),
                    "Description": st.column_config.TextColumn(width="large"),
                    "Nombre / valeur": st.column_config.TextColumn(width="small"),
                    "Total": st.column_config.TextColumn(width="small", help="Total repris du registre, sans recalcul."),
                },
                hide_index=True, width="stretch",
                height=min(400, 35 * (len(rows) + 1) + 3),
            )
