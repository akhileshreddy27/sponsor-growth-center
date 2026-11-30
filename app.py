"""CampusFest Sponsor Growth Center - Streamlit entry point.

Run:  streamlit run app.py
"""
import streamlit as st

from growth import ui

st.set_page_config(page_title="Sponsor Growth Center", page_icon="📈", layout="wide",
                   initial_sidebar_state="expanded")

pages = {
    "Monitor": [
        st.Page("views/overview.py", title="Command Center", icon="🏠", default=True),
        st.Page("views/campaigns.py", title="Campaigns", icon="📣"),
        st.Page("views/pipeline.py", title="Deal Pipeline", icon="💼"),
        st.Page("views/cash.py", title="Cash Collection", icon="💰"),
    ],
    "Act": [
        st.Page("views/analyst.py", title="AI Growth Analyst", icon="🤖"),
        st.Page("views/tasks.py", title="Tasks & Owners", icon="✅"),
        st.Page("views/brands.py", title="Brands & Outreach", icon="🏷️"),
        st.Page("views/strategy_page.py", title="Strategy & Experiments", icon="🎯", url_path="strategy"),
    ],
    "Data": [
        st.Page("views/data.py", title="Data & Audit", icon="🗂️"),
    ],
}
nav = st.navigation(pages)
with st.sidebar:
    st.markdown("## 📈 Sponsor Growth Center")
    st.caption("CampusFest · Bengaluru · sponsorship cash before the fest")
ui.sidebar_controls()
nav.run()
