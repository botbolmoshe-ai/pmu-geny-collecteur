"""Streamlit display of official winner performance."""


def render_winners(results, courses, period, now):
    import streamlit as st
    from dashboard_nicegui.performance import METHODS, common, evaluate, winner_metrics

    st.subheader("Vainqueur officiel")
    hips = sorted({r["Hippodrome"] for r in results if r.get("Hippodrome")})
    hip = st.selectbox("Hippodrome", ["Tous", *hips], key="winner_hip")
    scope = st.radio("Périmètre", ["Individuel", "Courses communes"], horizontal=True, key="winner_scope")
    rows = evaluate(results, courses, period[0].isoformat(), period[1].isoformat(), hip, now=now)
    available = [method for method in METHODS if any(method in row for row in rows)]
    if available and scope == "Courses communes":
        rows = common(rows, available)

    def format_count(count, total):
        return f"{count}/{total} ({count/total:.1%})" if total else "N/D"

    data = []
    for method in METHODS:
        kpi = winner_metrics(rows, method)
        data.append({
            "Méthode": method,
            "Courses évaluables": kpi["n"],
            "Vainqueur classé 1er": format_count(kpi["first"], kpi["n"]),
            "Vainqueur dans le TOP3": format_count(kpi["top3"], kpi["n"]),
        })
    st.dataframe(data, hide_index=True, use_container_width=True)
    st.caption("Trot attelé P1/P2. Arrivées officielles et sélections d’avant-course vérifiées. "
               "Les cotes peuvent provenir d’un relevé plus proche du départ.")
