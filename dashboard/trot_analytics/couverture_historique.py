"""Présentation en lecture seule du relevé journalier publié sur pmu-data."""
from datetime import date, timedelta
import json
from urllib.error import HTTPError
from urllib.request import urlopen

import streamlit as st

from .dates import PARIS, afficher_date

TITRE = "Évolution du taux de couverture historique"
URL = ("https://raw.githubusercontent.com/botbolmoshe-ai/pmu-geny-collecteur/"
       "refs/heads/pmu-data/qualite/couverture_historique.json")


@st.cache_data(ttl=300, show_spinner=False)
def lire_couverture():
    try:
        with urlopen(URL, timeout=4) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 404:
            return {}
        raise


def serie(data, now):
    aujourd_hui = now.astimezone(PARIS).date().isoformat()
    points = {row["date"]: row for row in data.get("figes", []) if row["date"] <= aujourd_hui}
    provisoire = data.get("provisoire")
    if provisoire and provisoire["date"] == aujourd_hui:
        points.setdefault(aujourd_hui, provisoire)
    return [{**points[d], "date": date.fromisoformat(d)} for d in sorted(points)]


def lire_serie(now):
    try:
        return serie(lire_couverture(), now)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def render_couverture(rows, period):
    import pandas as pd
    import plotly.express as px

    st.subheader(TITRE)
    if rows is None:
        st.info("Relevés de couverture temporairement indisponibles.")
        return
    if not rows:
        st.info("Aucun relevé de couverture disponible.")
        return
    filtered = [row for row in rows if period[0] <= row["date"] <= period[1]]
    if not filtered:
        st.info("Aucun relevé de couverture sur cette période.")
        return
    latest = filtered[-1]
    day = latest["date"]
    eve = day - timedelta(days=1)
    precedent = next((r for r in rows if r["date"] == eve), None)
    delta = None if precedent is None else f'{latest["taux"] - precedent["taux"]:+.2f} points'.replace(".", ",")
    statut = "figé à 21 h (Paris)" if latest["fige_paris"] else "provisoire"
    st.metric(f'Dernier taux · {afficher_date(day)} · {statut}',
              f'{latest["taux"]:.2f} %'.replace(".", ","), delta=delta)
    if precedent is None:
        st.caption("Variation indisponible pour la veille.")

    plot = pd.DataFrame(filtered)
    plot["date"] = pd.to_datetime(plot["date"])
    plot["statut"] = ["Figé" if r["fige_paris"] else "Provisoire" for r in filtered]
    fig = px.line(plot, x="date", y="taux", markers=True, range_y=[0, 100],
                  labels={"date": "Date", "taux": "Taux de couverture",
                          "partants": "Chevaux partants", "historiques_complets": "Historiques complets",
                          "statut": "Relevé"},
                  hover_data={"date": "|%d/%m/%Y", "taux": ":.2f", "partants": True,
                              "historiques_complets": True, "statut": True})
    fig.update_layout(height=310, margin=dict(l=0, r=10, t=10, b=10),
                      yaxis=dict(ticksuffix="%", title=None),
                      xaxis=dict(tickformat="%d/%m", title=None))
    fig.update_traces(marker_symbol=["circle" if r["fige_paris"] else "circle-open" for r in filtered],
                      hovertemplate=fig.data[0].hovertemplate.replace("%{y:.2f}", "%{y:.2f} %"))
    st.plotly_chart(fig, use_container_width=True)
