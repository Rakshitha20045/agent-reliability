"""Entry point for the Agent Reliability Lab Streamlit showcase."""

import streamlit as st

from showcase import pages

st.set_page_config(page_title="Agent Reliability Lab", layout="wide")
st.html("""
<style>
.stApp h1 { color:#694A47; font-size:clamp(1.8rem,3vw,2.35rem); }
.stApp h2 { color:#694A47; font-size:1.35rem; }
.stApp h3 { color:#694A47; font-size:1.1rem; }
/* Keep the first heading below Streamlit's 3.75rem fixed header. */
.stMainBlockContainer { max-width: 77rem; padding-top: 4.5rem; }
[data-testid="stVerticalBlockBorderWrapper"] { background: #FFFDFA; }
.arl-brand { color:#795548; font-size:1.44rem; font-weight:650; line-height:1.2; margin:0; }
.st-key-showcase-content [data-testid="stCaptionContainer"] { opacity:1 !important; color:#61554e; }
[data-testid="stSidebar"] [data-testid="stPageLink"] p { font-size:.94rem; }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] { opacity:1 !important; }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {
    color:#694A47; font-size:.9rem; font-weight:600;
}
</style>
""")

navigation = [
    st.Page(pages.overview, title="Project Overview", default=True),
    st.Page(pages.architecture, title="System Architecture", url_path="architecture"),
    st.Page(pages.execution, title="Interactive Execution Lab", url_path="execution"),
    st.Page(pages.benchmarks, title="Benchmark Explorer", url_path="benchmarks"),
    st.Page(pages.integrity, title="Independent Source Integrity", url_path="integrity"),
    st.Page(pages.engineering, title="Engineering & Performance", url_path="engineering"),
]
pages.LINKS = {page.url_path: page for page in navigation}
current_page = st.navigation(navigation, position="hidden")
with st.sidebar:
    st.html('<p class="arl-brand">Agent Reliability Lab</p>')
    groups = {
        "Explore": (
            ("", "Project Overview", ":material/dashboard:"),
            ("architecture", "System Architecture", ":material/account_tree:"),
            ("execution", "Interactive Execution Lab", ":material/play_circle:"),
        ),
        "Evidence": (
            ("benchmarks", "Benchmark Explorer", ":material/bar_chart:"),
            ("integrity", "Independent Source Integrity", ":material/fact_check:"),
            ("engineering", "Engineering & Performance", ":material/tune:"),
        ),
    }
    for section, links in groups.items():
        st.caption(section)
        for path, label, icon in links:
            st.page_link(pages.LINKS[path], label=label, icon=icon, width="stretch")

if current_page.url_path:
    with st.container(key="showcase-content"):
        current_page.run()
else:
    current_page.run()
