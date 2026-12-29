"""Common-cohort comparison of existing forecasts; read only."""
from dashboard_nicegui.model_comparison import (
    COLORS, LABELS, MODELS, comparison_index, enrich_performance, samples,
)
from dashboard_nicegui.performance import METHODS, evaluate, metrics


def render_model_comparison(results, courses, comparisons, period, now):
    import streamlit as st
    import pandas as pd
    import plotly.express as px

    if not comparisons:
        return
    rows = evaluate(results, courses, period[0].isoformat(), period[1].isoformat(),
                    now=now, disciplines=('TROT_ATTELE', 'TROT_MONTE'))
    rows = enrich_performance(rows, courses, results, comparison_index(comparisons))
    if not any(any(model in row for model in MODELS) for row in rows):
        st.caption("Comparatif ML : aucun résultat prospectif vérifiable sur cette période.")
        return
    st.subheader("Comparatif de tous les modèles")
    hip = st.selectbox("Hippodrome · modèles", ["Tous", *sorted({r['hip'] for r in rows if r['hip']})],
                       key="comparison_models_hip")
    rows = [r for r in rows if hip == "Tous" or r['hip'] == hip]
    scope = st.radio("Périmètre des modèles", ["Courses communes", "Individuel"],
                     horizontal=True, key="comparison_models_scope")
    available, sample = samples(rows, (*METHODS, *MODELS), scope == "Courses communes")
    st.caption(f"{len(sample)} courses · H−2 pour les modèles ML alternatifs · "
               "cotes enregistrées parfois à un autre instant. "
               + ("Échantillons différents : comparaison indicative." if scope == "Individuel"
                  else "Uniquement les courses communes aux méthodes disponibles."))
    data = []
    for model in (*METHODS, *MODELS):
        kpi = metrics(sample, model)
        data.append({"Modèle": LABELS.get(model, model), "Courses": kpi['n'],
                     "Podiums / course": kpi['mean'], "≥2/3 (%)": kpi['two'],
                     "3/3 (%)": kpi['three']})
    st.dataframe(pd.DataFrame(data), hide_index=True, use_container_width=True)
    records = []
    for day in sorted({r['date'] for r in sample}):
        cumulative = [r for r in sample if r['date'] <= day]
        for model in available:
            kpi = metrics(cumulative, model)
            if kpi['n']:
                records.append({"Date": day, "Modèle": LABELS.get(model, model),
                                "Podiums / course": kpi['mean'], "Courses": kpi['n']})
    if records:
        fig = px.line(pd.DataFrame(records), x="Date", y="Podiums / course", color="Modèle",
                      markers=True, range_y=[0, 3], hover_data=["Courses"],
                      color_discrete_map={LABELS.get(m, m): c for m, c in COLORS.items()})
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("Aucune course commune aux modèles disponibles pour ce filtre.")
    st.caption("Les valeurs absentes ne sont pas des zéros. Aucun pronostic n’est recalculé.")
