"""Fábrica de Vídeos — Streamlit app entry point.

Run (or double-click "Abrir app.bat"):
    streamlit run src/kids_story_factory/app/streamlit_app.py
"""

from __future__ import annotations

import streamlit as st

from kids_story_factory.app import pages, ui

st.set_page_config(page_title="Fábrica de Vídeos", page_icon="🎬", layout="wide",
                   initial_sidebar_state="expanded")

PAGES = {
    "home": st.Page(pages.home, title="Início", icon="🏠", default=True),
    "stories": st.Page(pages.stories, title="Histórias", icon="📚", url_path="historias"),
    "review": st.Page(pages.review, title="Revisar e publicar", icon="🎬", url_path="revisar"),
    "lessons": st.Page(pages.lessons, title="Aulas técnicas", icon="🎓", url_path="aulas"),
    "standalone": st.Page(pages.standalone, title="Vídeo avulso", icon="📤", url_path="avulso"),
    "youtube_download": st.Page(pages.youtube_download, title="Baixar do YouTube", icon="⬇️", url_path="baixar"),
    "production": st.Page(pages.production, title="Produção", icon="⚙️", url_path="producao"),
    "analytics": st.Page(pages.analytics, title="Desempenho", icon="📊", url_path="desempenho"),
    "costs": st.Page(pages.costs, title="Custos e limites", icon="💰", url_path="custos"),
    "connections": st.Page(pages.connections, title="Conexões e ajuda", icon="🔌", url_path="ajuda"),
}
st.session_state["_pages"] = PAGES

with st.sidebar:
    st.markdown("## 🎬 Fábrica de Vídeos")
    st.caption("Histórias infantis, documentários e aulas técnicas, até o YouTube.")
    ui.content_selector(ui.get_settings())

navigation = st.navigation(list(PAGES.values()))
navigation.run()
