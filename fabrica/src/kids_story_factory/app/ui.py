"""Shared Streamlit components: data loading (cached), story cards, confirmation dialogs, live progress."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import streamlit as st

from kids_story_factory.app import services
from kids_story_factory.app.jobs import JobStore
from kids_story_factory.app.services import Action, StoryView
from kids_story_factory.config import Settings, load_settings
from kids_story_factory.database import Database
from kids_story_factory.models import ContentType
from kids_story_factory.pipeline.checkpoints import ManifestStore
from kids_story_factory.profiles import ContentProfile, enabled_profiles, profile_for
from kids_story_factory.spreadsheet.validator import SheetValidation

CSS = """
<style>
  .block-container {padding-top: 2.2rem; max-width: 1180px;}
  div[data-testid="stMetricValue"] {font-size: 2rem;}
  .ksf-muted {color: #6b6480; font-size: 0.92rem;}
  .ksf-title {font-size: 1.15rem; font-weight: 700; margin: 0 0 .15rem 0; color: #2b2440;}
  .ksf-help {background: #f4effc; border-radius: 10px; padding: .6rem .8rem; color: #3b3355; font-size: .93rem;}
  .stButton > button, .stLinkButton > a {border-radius: 10px; min-height: 2.6rem; font-weight: 600;}
</style>
"""


@dataclass
class AppData:
    settings: Settings
    store: ManifestStore
    db: Database
    jobs: JobStore
    validation: SheetValidation | None
    sheet_error: str
    views: list[StoryView]
    quota: dict[str, Any] | None
    estimates: dict[str, Any]
    # What the operator chose in the sidebar: kids stories or documentaries
    content_type: ContentType = ContentType.KIDS

    @property
    def profile(self) -> ContentProfile:
        return profile_for(self.settings, self.content_type)

    @property
    def shown(self) -> list[StoryView]:
        """The stories of the chosen type (`views` keeps every story, e.g. for what is running now)."""
        return [v for v in self.views if v.content_type is self.content_type]


CONTENT_TYPE_KEY = "content_type"


def selected_type() -> ContentType:
    try:
        return ContentType(st.session_state.get(CONTENT_TYPE_KEY) or ContentType.KIDS.value)
    except ValueError:
        return ContentType.KIDS


def content_selector(settings: Settings) -> None:
    """Sidebar switch between kids stories and documentaries; every page follows it."""
    profiles = enabled_profiles(settings)
    if len(profiles) < 2:
        st.session_state[CONTENT_TYPE_KEY] = ContentType.KIDS.value
        return
    labels = {p.content_type.value: f"{p.emoji} {p.label_plural}" for p in profiles}
    if st.session_state.get(CONTENT_TYPE_KEY) not in labels:
        st.session_state[CONTENT_TYPE_KEY] = ContentType.KIDS.value
    st.segmented_control("O que você quer ver?", list(labels), format_func=labels.__getitem__, required=True,
                         key=CONTENT_TYPE_KEY)


@st.cache_resource(show_spinner=False)
def get_settings() -> Settings:
    return load_settings()


@st.cache_data(ttl=90, show_spinner="Lendo a planilha…")
def read_sheet(reference: str) -> tuple[SheetValidation | None, str]:
    """Every tab (kids stories and documentaries), validated together."""
    from kids_story_factory.spreadsheet.workbook import load_validation

    settings = get_settings()
    try:
        return load_validation(settings, reference), ""
    except Exception as exc:  # noqa: BLE001 - shown to the user in plain language
        return None, str(exc)


@st.cache_data(ttl=120, show_spinner=False)
def voice_quota() -> dict[str, Any] | None:
    from kids_story_factory.estimates import elevenlabs_quota

    return elevenlabs_quota(get_settings())


@st.cache_data(ttl=900, show_spinner="Buscando os números do YouTube…")
def youtube_report(video_ids: tuple[str, ...]) -> Any:
    """Analytics numbers. Cached for 15 min: YouTube only finalises a day's data every couple of days."""
    from kids_story_factory.youtube import analytics

    return analytics.fetch(get_settings(), list(video_ids))


@st.cache_data(ttl=300, show_spinner=False)
def sync_with_youtube() -> list[str]:
    """Every 5 minutes: adopt changes made directly in YouTube Studio and push them to the spreadsheet."""
    settings = get_settings()
    store = ManifestStore(settings)
    changed = services.reconcile_youtube_state(settings, store, Database(settings.path(settings.paths.database)))
    if changed:
        from kids_story_factory.pipeline.context import ProductionContext
        from kids_story_factory.pipeline.orchestrator import PipelineOrchestrator

        ctx = ProductionContext.build(settings)
        PipelineOrchestrator(ctx).sync_sheet([m for m in (store.load(i) for i in changed) if m])
        read_sheet.clear()
    return changed


def refresh_all() -> None:
    read_sheet.clear()
    voice_quota.clear()
    sync_with_youtube.clear()
    youtube_report.clear()


def load_data() -> AppData:
    from kids_story_factory.estimates import estimate_story

    settings = get_settings()
    store = ManifestStore(settings)
    db = Database(settings.path(settings.paths.database))
    jobs = JobStore(settings)
    jobs.recover_stale()
    jobs.ensure_worker()
    if not jobs.active_jobs():
        try:
            changed = sync_with_youtube()
            if changed:
                st.toast(f"Atualizado a partir do YouTube: {', '.join(changed)}", icon="🔄")
        except Exception:  # noqa: BLE001 - never block the page on a sync problem
            pass
    validation, sheet_error = read_sheet(settings.paths.input)
    quota = voice_quota()
    estimates: dict[str, Any] = {}
    if validation:
        for story in validation.valid_stories:
            try:
                estimates[story.story_id] = estimate_story(story, settings, db)
            except Exception:  # noqa: BLE001 - estimates are advisory
                continue
    views = services.build_story_views(
        settings, validation, store, jobs.list(limit=300),
        quota_remaining=int(quota["remaining"]) if quota else None,
        estimate_chars={k: v.quota_characters for k, v in estimates.items()})
    return AppData(settings, store, db, jobs, validation, sheet_error, views, quota, estimates, selected_type())


def setup_page() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def sheet_url(settings: Settings, validation: SheetValidation | None = None,
              content_type: ContentType | None = None) -> str | None:
    """Link to the spreadsheet, opened on the tab of `content_type` when its tab id is known."""
    from kids_story_factory.spreadsheet.source import is_google_sheet

    if not is_google_sheet(settings.paths.input):
        return None
    gid = (validation.tab_gids.get(content_type.value) if validation and content_type else None)
    if gid is None:
        return settings.paths.input
    base = settings.paths.input.split("#", 1)[0]
    return f"{base}#gid={gid}"


def badge(view: StoryView) -> None:
    st.badge(view.friendly.label, icon=view.friendly.emoji, color=view.friendly.color)  # type: ignore[arg-type]


# ----------------------------------------------------------------------------------------- actions


def open_review(story_id: str) -> None:
    st.session_state["selected_story"] = story_id
    pages = st.session_state.get("_pages", {})
    if "review" in pages:
        st.switch_page(pages["review"])


def open_progress() -> None:
    pages = st.session_state.get("_pages", {})
    if "production" in pages:
        st.switch_page(pages["production"])


def enqueue(data: AppData, action: str, story_id: str | None, **options: Any) -> None:
    job = data.jobs.enqueue(action, story_id, operator=data.settings.app.operator_name, **options)
    st.toast(f"Tarefa iniciada: {job.label}" + (f" ({story_id})" if story_id else ""), icon="🚀")


def action_button(data: AppData, view: StoryView, action: Action, key_prefix: str) -> None:
    key = f"{key_prefix}-{view.story_id}-{action.key}"
    kind = "primary" if action.primary else "secondary"
    if action.key == "open_sheet":
        url = sheet_url(data.settings, data.validation, view.content_type)
        if url:
            st.link_button("📄 " + action.label, url, type=kind, width="stretch")
        return
    if action.key == "open_youtube":
        if view.youtube_url:
            st.link_button("▶️ " + action.label, view.youtube_url, type=kind, width="stretch")
        return
    disabled = bool(action.disabled_reason)
    clicked = st.button(action.label, key=key, type=kind, disabled=disabled, width="stretch",
                        help=action.disabled_reason or None)
    if disabled:
        st.caption("⛔ " + action.disabled_reason)
    if not clicked:
        return
    if action.key == "review":
        open_review(view.story_id)
    elif action.key == "progress":
        open_progress()
    elif action.key == "approve_upload":
        approve_dialog(data, view)
    elif action.key == "publish":
        publish_dialog(data, view)
    elif action.key in ("produce", "retry", "regenerate_script"):
        produce_dialog(data, view, action.key)
    else:
        enqueue(data, action.key, view.story_id, **action.options)
        st.rerun()


@st.dialog("Produzir o vídeo")
def produce_dialog(data: AppData, view: StoryView, action: str) -> None:
    estimate = data.estimates.get(view.story_id)
    st.markdown(f"**{view.title}**")
    if action == "regenerate_script":
        st.info("Será escrito um roteiro novo e a produção continua a partir dele.")
    elif action == "retry":
        st.info("A produção continua de onde parou. O que já estava pronto é reaproveitado, sem gastar de novo.")
    if estimate:
        col1, col2, col3 = st.columns(3)
        col1.metric("Custo estimado", f"US$ {estimate.usd:.2f}")
        col2.metric("Voz necessária", f"~{estimate.quota_characters} car.")
        minutes = services.estimated_production_minutes(view.story.duration_minutes if view.story else None)
        col3.metric("Tempo", f"~{minutes} min")
        if data.quota:
            st.caption(f"Voz disponível na ElevenLabs: {data.quota['remaining']} caracteres.")
    st.caption("Você pode fechar o aplicativo: a produção continua e aparece em “Produção”.")
    if st.button("🎬 Começar", type="primary", width="stretch"):
        enqueue(data, action, view.story_id)
        st.rerun()


@st.dialog("Aprovar e enviar ao YouTube")
def approve_dialog(data: AppData, view: StoryView) -> None:
    st.markdown(f"**{view.title}**")
    # The YouTube audience setting cannot be changed from the app later: say it before sending
    if view.is_kids:
        st.info("🌙 Vai para o YouTube marcado como **conteúdo infantil**.", icon="ℹ️")
    else:
        st.info("🎓 Vai para o YouTube como **vídeo normal** (não é marcado como conteúdo infantil): "
                "com comentários e recomendações.", icon="ℹ️")
    watched = st.checkbox("Assisti ao vídeo até o fim e está tudo certo (história, voz, imagens e capa)."
                          if view.is_kids else
                          "Assisti ao vídeo até o fim e está tudo certo (fatos, voz, imagens e capa).")
    privacy = st.radio(
        "Como enviar?",
        options=["private", "public"],
        index=0 if data.settings.app.default_upload_privacy == "private" else 1,
        format_func=lambda v: ("🔒 Privado — confiro no YouTube antes de publicar (recomendado)" if v == "private"
                               else "🌍 Público — já publicar para todo mundo"),
    )
    st.caption("O envio leva de 1 a 3 minutos. O sistema nunca envia o mesmo vídeo duas vezes.")
    if st.button("📤 Aprovar e enviar", type="primary", disabled=not watched, width="stretch"):
        enqueue(data, "approve_upload", view.story_id, privacy=privacy)
        st.rerun()


@st.dialog("Publicar para todos")
def publish_dialog(data: AppData, view: StoryView) -> None:
    st.markdown(f"**{view.title}** vai ficar **visível para todo mundo** no YouTube.")
    if view.youtube_url:
        st.link_button("▶️ Conferir o vídeo no YouTube antes", view.youtube_url, width="stretch")
    sure = st.checkbox("Conferi no YouTube: título, capa e vídeo estão certos.")
    if st.button("🌍 Publicar agora", type="primary", disabled=not sure, width="stretch"):
        enqueue(data, "publish", view.story_id)
        st.rerun()


# ----------------------------------------------------------------------------------------- cards & progress


def story_card(data: AppData, view: StoryView, key_prefix: str) -> None:
    with st.container(border=True):
        thumb_col, info_col, action_col = st.columns([1.25, 3, 1.55], vertical_alignment="center")
        with thumb_col:
            if view.thumbnail:
                st.image(str(view.thumbnail), width="stretch")
            else:
                st.markdown("<div style='font-size:3rem;text-align:center'>📖</div>", unsafe_allow_html=True)
        with info_col:
            st.markdown(f"<p class='ksf-title'>{view.title}</p>", unsafe_allow_html=True)
            badge(view)
            facts = [f"Nº {view.story_id}"]
            if view.duration_label:
                facts.append(view.duration_label)
            if view.cost:
                facts.append(f"US$ {view.cost:.2f}")
            st.markdown(f"<span class='ksf-muted'>{' · '.join(facts)}</span>", unsafe_allow_html=True)
            if view.friendly.key in ("working", "interrupted") and view.manifest is not None:
                st.progress(view.progress, text=f"Etapa: {view.progress_label}")
            if view.friendly.explanation and view.friendly.key not in ("working",):
                st.markdown(f"<div class='ksf-help'>{view.friendly.explanation}</div>", unsafe_allow_html=True)
        with action_col:
            for action in view.actions:
                action_button(data, view, action, key_prefix)


def watch_jobs(data: AppData) -> None:
    """While jobs are active, poll quietly and refresh the whole page when something finishes."""
    active_ids = tuple(sorted(j.id for j in data.jobs.active_jobs()))
    if not active_ids:
        return
    st.session_state.setdefault("_watched_jobs", active_ids)

    @st.fragment(run_every=data.settings.app.refresh_seconds)
    def _poll() -> None:
        current = tuple(sorted(j.id for j in JobStore(get_settings()).active_jobs()))
        if current != st.session_state.get("_watched_jobs"):
            st.session_state["_watched_jobs"] = current
            refresh_all()
            st.rerun(scope="app")
        running = [j for j in JobStore(get_settings()).active_jobs() if j.status == "running"]
        for job in running:
            manifest = data.store.load(job.story_id) if job.story_id else None
            if job.action in ("produce", "retry", "regenerate_script", "redo_video") and manifest is not None:
                progress, label = services.production_progress(manifest)
                st.progress(max(progress, 0.03), text=f"⚙️ {job.story_id} · {manifest.title or ''} — {label}…")
            else:
                st.progress(0.5, text=f"⚙️ {job.running_label}" + (f" ({job.story_id})" if job.story_id else "") + "…")

    _poll()


# ----------------------------------------------------------------------------------------- standalone videos


def standalone_button(data: AppData, record: Any, action: Action, key_prefix: str) -> None:
    key = f"{key_prefix}-{record.id}-{action.key}"
    kind = "primary" if action.primary else "secondary"
    if action.key == "open_youtube":
        if record.url:
            st.link_button("▶️ " + action.label, record.url, type=kind, width="stretch")
        return
    if not st.button(action.label, key=key, type=kind, width="stretch"):
        return
    if action.key == "progress":
        open_progress()
    elif action.key == "standalone_upload":
        standalone_approve_dialog(data, record)
    elif action.key == "standalone_public":
        standalone_publish_dialog(data, record)
    else:
        enqueue(data, action.key, record.id)
        st.rerun()


@st.dialog("Aprovar e enviar ao YouTube")
def standalone_approve_dialog(data: AppData, record: Any) -> None:
    st.markdown(f"**{record.title}**")
    if record.made_for_kids:
        st.info("🌙 Vai para o YouTube marcado como **conteúdo infantil** (sem comentários).", icon="ℹ️")
    else:
        st.info("🎬 Vai para o YouTube como **vídeo normal** (não é conteúdo infantil): com comentários e "
                "recomendações.", icon="ℹ️")
    watched = st.checkbox("Assisti ao vídeo até o fim e está tudo certo (imagem, som, título e descrição).")
    privacy = st.radio(
        "Quem pode assistir depois do envio?",
        options=["private", "unlisted", "public"],
        format_func=lambda v: {"private": "🔒 Privado — confiro no YouTube antes (recomendado)",
                               "unlisted": "🔗 Só quem tiver o link — bom para mandar aos amigos",
                               "public": "🌍 Público — aparece no canal para todo mundo"}[v],
    )
    st.caption("O vídeo sobe primeiro como privado e, logo depois, fica com a visibilidade escolhida. "
               "O sistema nunca envia o mesmo vídeo duas vezes.")
    if st.button("📤 Aprovar e enviar", type="primary", disabled=not watched, width="stretch"):
        enqueue(data, "standalone_upload", record.id, privacy=privacy)
        st.rerun()


@st.dialog("Publicar para todos")
def standalone_publish_dialog(data: AppData, record: Any) -> None:
    st.markdown(f"**{record.title}** vai ficar **visível para todo mundo** no canal.")
    if record.url:
        st.link_button("▶️ Conferir o vídeo no YouTube antes", record.url, width="stretch")
    sure = st.checkbox("Conferi no YouTube: título, capa e vídeo estão certos.")
    if st.button("🌍 Publicar agora", type="primary", disabled=not sure, width="stretch"):
        enqueue(data, "standalone_public", record.id)
        st.rerun()


def instagram_button(data: AppData, record: Any, action: Action, key_prefix: str) -> None:
    key = f"{key_prefix}-{record.id}-{action.key}"
    kind = "primary" if action.primary else "secondary"
    if action.key == "open_instagram":
        if record.instagram_url:
            st.link_button("📸 " + action.label, record.instagram_url, type=kind, width="stretch")
        return
    if not st.button(action.label, key=key, type=kind, width="stretch"):
        return
    if action.key == "progress":
        open_progress()
    elif action.key == "standalone_instagram":
        instagram_post_dialog(data, record)
    else:
        enqueue(data, action.key, record.id)
        st.rerun()


@st.dialog("Postar no Instagram")
def instagram_post_dialog(data: AppData, record: Any) -> None:
    from kids_story_factory.standalone import instagram_caption_text, instagram_shape, instagram_warnings

    settings = data.settings
    duration, width, height, _ = instagram_shape(record)
    st.markdown(f"**{record.title}**")
    st.warning("O Instagram não tem modo privado: o Reels aparece **na hora, para todo mundo**, no perfil "
               + (f"@{settings.instagram.username}." if settings.instagram.username else "conectado."), icon="📸")
    which = "a versão em pé anexada" if record.reels_file else "o mesmo vídeo do YouTube"
    st.caption(f"Vai {which}: {width}×{height}, {services.format_duration(duration)}.")
    for warning in instagram_warnings(record):
        st.info(warning, icon="📱")
    st.text_area("Legenda que vai ser publicada", value=instagram_caption_text(settings, record), height=220,
                 disabled=True, key=f"ig-caption-preview-{record.id}")
    checked = st.checkbox("Assisti ao vídeo e li a legenda: pode publicar no Instagram.")
    if st.button("📸 Postar agora", type="primary", disabled=not checked, width="stretch"):
        enqueue(data, "standalone_instagram", record.id)
        st.rerun()


@st.dialog("Apagar este vídeo avulso")
def standalone_delete_dialog(record: Any) -> None:
    from kids_story_factory.standalone import StandaloneStore

    st.markdown(f"**{record.title}** sai da lista do aplicativo. O arquivo original no seu computador não é apagado.")
    if st.button("🗑️ Apagar", type="primary", width="stretch"):
        StandaloneStore(get_settings()).delete(record.id)
        st.rerun()
