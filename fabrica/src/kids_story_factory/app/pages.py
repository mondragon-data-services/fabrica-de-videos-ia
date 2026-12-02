"""The app pages. Each page loads fresh data, shows plain-language status and offers one clear next step."""

from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import streamlit as st

from kids_story_factory.app import services, ui
from kids_story_factory.app.jobs import ACTIONS
from kids_story_factory.app.services import GROUPS, TODO_ORDER, StoryView
from kids_story_factory.models import ContentType

STATUS_FILTERS = {
    "Todas": None,
    "Revisar": {"review"},
    "YouTube": {"private", "public"},
    "Produzindo": {"working", "interrupted"},
    "Novas": {"new", "invalid"},
    "Problemas": {"attention", "uploading"},
}


def _header(title: str, subtitle: str = "") -> None:
    st.title(title)
    if subtitle:
        st.markdown(f"<span class='ksf-muted'>{subtitle}</span>", unsafe_allow_html=True)


def _kids(data: ui.AppData) -> bool:
    """Whether the operator is looking at kids stories (their texts stay exactly as they always were)."""
    return data.content_type is ContentType.KIDS


def _say(data: ui.AppData, kids_text: str, documentary_text: str) -> str:
    """The wording for the tab on screen: kids texts unchanged, documentary texts where they differ."""
    return kids_text if _kids(data) else documentary_text


def _sheet_problem(data: ui.AppData) -> None:
    if data.sheet_error:
        st.error("Não consegui ler a planilha agora. As histórias já produzidas continuam aparecendo.", icon="📄")
        with st.expander("Detalhes técnicos"):
            st.code(data.sheet_error)


# ------------------------------------------------------------------------------------------------ Início


def home() -> None:
    ui.setup_page()
    data = ui.load_data()
    hour = datetime.now().hour
    greeting = "Bom dia" if hour < 12 else ("Boa tarde" if hour < 18 else "Boa noite")
    _header(f"{greeting}, {data.settings.app.operator_name}! {data.profile.emoji}",
            _say(data, "Aqui está o que acontece na fábrica de histórias.",
                 "Aqui está o que acontece com os documentários."))
    _sheet_problem(data)

    counts = services.group_counts(data.shown)
    col1, col2, col3, col4 = st.columns(4)
    col1.metric(_say(data, "Publicadas", "Publicados"), counts.get("public", 0))
    col2.metric(_say(data, "No YouTube (privadas)", "No YouTube (privados)"), counts.get("private", 0))
    col3.metric("Para revisar", counts.get("review", 0))
    col4.metric("Em produção", counts.get("working", 0) + counts.get("interrupted", 0))

    if data.jobs.active_jobs():
        with st.container(border=True):
            st.subheader("⚙️ Trabalhando agora")
            ui.watch_jobs(data)
            st.caption("Pode fechar o aplicativo: o trabalho continua sozinho.")

    st.subheader("O que precisa de você agora")
    pending = [key for key in TODO_ORDER if counts.get(key)]
    if not pending:
        st.success(_say(data, "Tudo em dia! 🎉 Para criar uma história nova, adicione uma linha na planilha e "
                              "clique em Atualizar.",
                        f"Tudo em dia! 🎉 Para criar um documentário novo, adicione uma linha na aba "
                        f"“{data.profile.worksheet}” da planilha e clique em Atualizar."), icon="✅")
    for key in pending:
        group = [v for v in data.shown if v.friendly.key == key]
        with st.expander(f"{group[0].friendly.emoji}  {GROUPS[key]} ({len(group)})", expanded=key in ("review", "private", "attention")):
            if key == "new" and len(group) > 1:
                _produce_all_button(data, group)
            for view in group:
                ui.story_card(data, view, key_prefix=f"home-{key}")

    _recent_published(data)

    st.divider()
    left, right = st.columns([1, 1])
    with left:
        url = ui.sheet_url(data.settings, data.validation, data.content_type)
        if url:
            st.link_button(_say(data, "📄 Abrir a planilha de histórias", "📄 Abrir a planilha de documentários"),
                           url, width="stretch")
    with right:
        if st.button("🔄 Atualizar informações", width="stretch"):
            ui.refresh_all()
            st.rerun()
    _quota_line(data)


@st.cache_data(ttl=300, show_spinner=False)
def _live_many(video_ids: tuple[str, ...]) -> dict:
    return services.youtube_live_info(ui.get_settings(), list(video_ids))


def _recent_published(data: ui.AppData) -> None:
    published = [v for v in data.shown if v.friendly.key in ("public", "private") and v.manifest]
    if not published:
        return
    published.sort(key=lambda v: v.manifest.youtube.uploaded_at or "", reverse=True)  # type: ignore[union-attr]
    recent = published[:3]
    live = _live_many(tuple(v.manifest.youtube.video_id or "" for v in recent))  # type: ignore[union-attr]
    st.subheader("📺 Publicadas recentemente" if _kids(data) else "📺 Publicados recentemente")
    columns = st.columns(3)
    for column, view in zip(columns, recent):
        info = live.get(view.manifest.youtube.video_id or "", {})  # type: ignore[union-attr]
        with column, st.container(border=True):
            if view.thumbnail:
                st.image(str(view.thumbnail), width="stretch")
            st.markdown(f"**{view.title}**")
            privacy = "🌍 Público" if (info.get("privacy") or view.manifest.youtube.privacy_status) == "public" \
                else "🔒 Privado"  # type: ignore[union-attr]
            st.caption(f"{privacy} · 👀 {info.get('views', '—')} visualizações · 👍 {info.get('likes', '—')}")
            if view.youtube_url:
                st.link_button("▶️ Abrir no YouTube", view.youtube_url, width="stretch")


def _produce_all_button(data: ui.AppData, group: list[StoryView]) -> None:
    needed = sum(data.estimates[v.story_id].quota_characters for v in group if v.story_id in data.estimates)
    cost = sum(data.estimates[v.story_id].usd for v in group if v.story_id in data.estimates)
    remaining = data.quota["remaining"] if data.quota else None
    blocked = remaining is not None and remaining < needed * data.settings.app.quota_safety_margin
    label = (f"🎬 Produzir todas as {len(group)} novas (≈ US$ {cost:.2f})" if _kids(data)
             else f"🎬 Produzir todos os {len(group)} novos (≈ US$ {cost:.2f})")
    if st.button(label, type="primary", disabled=blocked, key="produce-all", width="stretch"):
        # Only the tab on screen: never start documentaries from the kids page or the other way round
        ui.enqueue(data, "produce_all", None, content_type=data.content_type.value)
        st.rerun()
    if blocked:
        st.caption(f"⛔ A voz restante ({remaining} caracteres) não dá para todas (precisa ~{needed}). Produza uma por vez.")


def _chars_per_story(data: ui.AppData) -> int:
    """Average voice characters per video of the chosen type (a 10-minute documentary needs far more)."""
    shown = {v.story_id for v in data.shown}
    estimates = [e for story_id, e in data.estimates.items() if story_id in shown] or list(data.estimates.values())
    if not estimates:
        return 1300
    return max(1, int(sum(e.quota_characters for e in estimates) / len(estimates)))


def _quota_line(data: ui.AppData) -> None:
    if data.quota:
        remaining = data.quota["remaining"]
        per_story = _chars_per_story(data)
        noun = "histórias" if _kids(data) else "documentários"
        st.caption(f"🎙️ Voz disponível: {remaining} caracteres (≈ {remaining // per_story} {noun}). "
                   f"Veja detalhes em “Custos e limites”.")


# ------------------------------------------------------------------------------------------------ Histórias


def stories() -> None:
    ui.setup_page()
    data = ui.load_data()
    if _kids(data):
        _header("📚 Histórias", "Todas as histórias da planilha e o próximo passo de cada uma.")
    else:
        _header(f"{data.profile.emoji} Documentários",
                f"Todos os documentários da aba “{data.profile.worksheet}” e o próximo passo de cada um.")
    _sheet_problem(data)
    if not _kids(data):
        _markdown_new(data)
    top_left, top_mid, top_right = st.columns([4, 1, 1], vertical_alignment="bottom")
    with top_left:
        choice = st.segmented_control("Mostrar", list(STATUS_FILTERS), default="Todas", key="stories-filter")
    with top_mid:
        url = ui.sheet_url(data.settings, data.validation, data.content_type)
        if url:
            st.link_button("📄 Planilha", url, width="stretch")
    with top_right:
        if st.button("🔄 Atualizar", width="stretch"):
            ui.refresh_all()
            st.rerun()
    search = st.text_input("Procurar", placeholder="Nome ou número da história" if _kids(data)
                           else "Nome ou número do documentário", label_visibility="collapsed")
    if data.jobs.active_jobs():
        ui.watch_jobs(data)
    wanted = STATUS_FILTERS.get(choice or "Todas")
    views = [v for v in data.shown if wanted is None or v.friendly.key in wanted]
    if search:
        term = search.lower()
        views = [v for v in views if term in v.title.lower() or term in v.story_id.lower()]
    if not views:
        st.info("Nenhuma história neste filtro." if _kids(data) else "Nenhum documentário neste filtro.")
    for view in sorted(views, key=lambda v: (TODO_ORDER.index(v.friendly.key) if v.friendly.key in TODO_ORDER else 99,
                                             v.story_id)):
        ui.story_card(data, view, key_prefix="stories")


def _markdown_new(data: ui.AppData) -> None:
    """Documentary from pasted text: saved as a .md file in the briefs folder (no spreadsheet needed)."""
    from kids_story_factory.spreadsheet.markdown import MarkdownFolderSource, MarkdownInputError, save_brief

    folder = MarkdownFolderSource(data.settings).folder
    with st.expander("📝 Novo documentário a partir de um texto (Markdown)"):
        st.caption("Cole o roteiro/prompt inteiro (pode ser direto do ChatGPT) ou envie um arquivo .md. "
                   "Seções opcionais com `## Gancho`, `## Estrutura`, `## Fatos`, `## Direção visual`, "
                   "`## Gráficos` e `## Briefing`; sem elas, o texto todo vira o briefing.")
        upload = st.file_uploader("Arquivo .md (opcional)", type=["md", "markdown", "txt"], key="md-upload")
        text = st.text_area("Texto do roteiro", height=280, key=f"md-text-{upload.name if upload else ''}",
                            value=upload.getvalue().decode("utf-8-sig") if upload else "")
        col_title, col_min = st.columns([3, 1])
        title = col_title.text_input("Título", key="md-title", placeholder="Como funciona a energia solar")
        minutes = col_min.number_input("Minutos", min_value=1.0, max_value=30.0, value=10.0, step=1.0, key="md-min")
        if st.button("💾 Salvar documentário", type="primary", key="md-save"):
            try:
                used = {row.story_id for row in data.validation.rows}
                path = save_brief(data.settings, title, text, duration_minutes=minutes, used_ids=used)
            except MarkdownInputError as exc:
                st.error(str(exc))
            else:
                ui.refresh_all()
                st.success(f"Salvo como {path.name}. Ele já aparece na lista abaixo.")
                st.rerun()
        if st.button("📁 Abrir a pasta dos roteiros", key="md-folder"):
            folder.mkdir(parents=True, exist_ok=True)
            import os

            os.startfile(folder)  # noqa: S606 - local Windows app, the operator's own folder


# ------------------------------------------------------------------------------------------------ Revisar


def review() -> None:
    ui.setup_page()
    data = ui.load_data()
    _header("🎬 Revisar e publicar", "" if _kids(data) else f"{data.profile.emoji} Documentários")
    candidates = [v for v in data.shown if v.manifest is not None]
    if not candidates:
        st.info("Ainda não há vídeos produzidos. Vá em “Histórias” e clique em “Produzir vídeo”." if _kids(data)
                else "Ainda não há documentários produzidos. Vá em “Histórias” (com Documentários escolhido ao lado) "
                     "e clique em “Produzir vídeo”.")
        return
    ids = [v.story_id for v in candidates]
    default = st.session_state.get("selected_story")
    if default not in ids:
        review_first = next((v.story_id for v in candidates if v.friendly.key in ("review", "private")), ids[-1])
        default = review_first
    labels = {v.story_id: f"{v.story_id} · {v.title} — {v.friendly.emoji} {v.friendly.label}" for v in candidates}
    story_id = st.selectbox("História" if _kids(data) else "Documentário", ids, index=ids.index(default),
                            format_func=lambda i: labels[i])
    st.session_state["selected_story"] = story_id
    view = next(v for v in candidates if v.story_id == story_id)
    manifest = view.manifest
    assert manifest is not None

    ui.badge(view)
    if view.friendly.explanation:
        st.markdown(f"<div class='ksf-help'>{view.friendly.explanation}</div>", unsafe_allow_html=True)
    if view.friendly.key == "working":
        ui.watch_jobs(data)

    video_col, side_col = st.columns([1.7, 1])
    with video_col:
        if not _play(data, view.video, story_id=view.story_id):
            st.info(f"O vídeo ainda não está pronto. Etapa atual: {view.progress_label}.")
    with side_col:
        if view.thumbnail:
            st.image(str(view.thumbnail), caption="Capa (thumbnail)", width="stretch")
        st.markdown("  \n".join(_review_facts(view)))
        _cloud_line(data, story_id=view.story_id)
        for action in services.review_page_actions(view, data.settings):
            ui.action_button(data, view, action, key_prefix="review-main")

    if not view.is_kids:
        _fact_check_notes(manifest)
    _youtube_panel(data, view)

    tab_quality, tab_script, tab_more = st.tabs(["✅ Conferência de qualidade", "📖 Roteiro e cenas", "⚙️ Mais opções"])
    with tab_quality:
        _quality_tab(view)
    with tab_script:
        _script_tab(view)
    with tab_more:
        _more_options(data, view)


def _fact_check_notes(manifest) -> None:  # noqa: ANN001 - Manifest
    """A documentary is only as good as its facts: show what the reviewer asked a human to check."""
    notes = services.review_notes(manifest)
    if not notes:
        return
    with st.container(border=True):
        count = f"{len(notes)} ponto" + ("s" if len(notes) > 1 else "")
        st.markdown(f"**🔎 Antes de aprovar, confira {count} que o verificador de fatos marcou:**")
        for note in notes:
            quote = f"“{note['excerpt']}”  \n" if note["excerpt"] else ""
            st.markdown(f"- {quote}<span class='ksf-muted'>{note['explanation']}</span>", unsafe_allow_html=True)
        st.caption("Se algo estiver errado, corrija a linha na planilha e use “Gerar outro roteiro” em ⚙️ Mais opções. "
                   "Se estiver certo, pode aprovar normalmente.")


def _review_facts(view: StoryView) -> list[str]:
    manifest = view.manifest
    assert manifest is not None
    facts = []
    if manifest.video.duration_seconds:
        facts.append(f"⏱️ {services.format_duration(manifest.video.duration_seconds)}")
    facts.append(f"💰 US$ {manifest.cost.total_usd:.2f}")
    if view.is_kids:
        if manifest.target_age:
            facts.append(f"👶 {manifest.target_age.get('min')}–{manifest.target_age.get('max')} anos")
        return facts
    audience = view.story.audience if view.story else ""
    facts.append(f"🎓 {audience or 'a partir de ' + str(manifest.target_age.get('min', 0)) + ' anos'}")
    facts.append("📺 Vídeo normal (não infantil)")
    return facts


def _quality_tab(view: StoryView) -> None:
    manifest = view.manifest
    assert manifest is not None
    items = services.quality_items(manifest)
    if not items:
        st.info("A conferência de qualidade roda no fim da produção.")
        return
    score = manifest.quality.score
    if manifest.quality.passed:
        st.success(f"Passou em todas as conferências obrigatórias (nota {score:.0%}).", icon="✅")
    elif manifest.quality.passed is False:
        st.error("Não passou na conferência de qualidade. Veja os itens com ❌.", icon="❌")
    for item in items:
        line = f"{item['icon']} **{item['label']}**"
        if item["notes"] and item["status"] != "PASS":
            line += f"  \n<span class='ksf-muted'>{'; '.join(item['notes'])[:300]}</span>"
        st.markdown(line, unsafe_allow_html=True)


def _script_tab(view: StoryView) -> None:
    manifest = view.manifest
    assert manifest is not None
    script = manifest.script.data
    if script is None:
        st.info("O roteiro ainda não foi escrito.")
        return
    st.markdown(f"### {script.title}")
    st.markdown(f"*{script.logline}*  \n💛 **Mensagem:** {script.moral}" if view.is_kids
                else f"*{script.logline}*  \n🔎 **A grande ideia:** {script.moral}")
    for scene in script.scenes:
        production = manifest.scene(scene.scene_number)
        with st.container(border=True):
            image_col, text_col = st.columns([1, 2])
            with image_col:
                if production.image and production.image.path:
                    st.image(production.image.path, width="stretch")
            with text_col:
                st.markdown(f"**Cena {scene.scene_number}**")
                st.write(scene.narration)
                if production.audio and production.audio.path:
                    st.audio(production.audio.path)


def _youtube_panel(data: ui.AppData, view: StoryView) -> None:
    manifest = view.manifest
    assert manifest is not None
    with st.container(border=True):
        st.markdown("#### Como vai aparecer no YouTube")
        meta = manifest.youtube.metadata or {}
        title, description = meta.get("title"), meta.get("description")
        if not title and view.story is not None and manifest.script.data is not None:
            try:
                from kids_story_factory.story.prompts import PromptLibrary
                from kids_story_factory.youtube.metadata import build_metadata

                preview = build_metadata(manifest, view.story, data.settings,
                                         PromptLibrary.load(data.settings.config_dir / "prompts.yaml"))
                title, description = preview.title, preview.description
            except Exception:  # noqa: BLE001 - preview only
                title = title or manifest.title
        st.markdown(f"**{title or manifest.title}**")
        if description:
            clean = re.sub(r"\n*ksf:[^\s]+\s*$", "", description)
            st.caption(clean.replace("\n", "  \n"))
        if manifest.youtube.video_id:
            live = _live_youtube(data, manifest.youtube.video_id)
            cols = st.columns(4)
            privacy = (live.get("privacy") or manifest.youtube.privacy_status or "").lower()
            cols[0].metric("Visibilidade", {"public": "🌍 Público", "private": "🔒 Privado",
                                            "unlisted": "🔗 Não listado"}.get(privacy, privacy or "?"))
            processing = live.get("processing") or manifest.youtube.processing_status
            cols[1].metric("Processamento", "✅ Pronto" if processing == "succeeded" else (processing or "?"))
            cols[2].metric("Visualizações", live.get("views", "—"))
            cols[3].metric("Curtidas", live.get("likes", "—"))
            st.link_button("▶️ Abrir no YouTube", manifest.youtube.url or "", width="content")


@st.cache_data(ttl=300, show_spinner=False)
def _live_youtube_cached(video_id: str) -> dict:
    return services.youtube_live_info(ui.get_settings(), [video_id]).get(video_id, {})


def _live_youtube(data: ui.AppData, video_id: str) -> dict:
    return _live_youtube_cached(video_id)


def _more_options(data: ui.AppData, view: StoryView) -> None:
    manifest = view.manifest
    assert manifest is not None
    busy = view.friendly.key == "working"
    st.caption("Use só se algo não ficou bom. Cada opção mostra o que acontece.")
    col1, col2 = st.columns(2)
    with col1:
        st.markdown("**🖼️ Refazer a capa**  \nCria outra capa com o título (≈ US$ 0,06). "
                    + ("Também troca no YouTube." if manifest.youtube.video_id else ""))
        if st.button("Refazer a capa", disabled=busy, key="more-thumb", width="stretch"):
            ui.enqueue(data, "redo_thumbnail", view.story_id, on_youtube=bool(manifest.youtube.video_id))
            st.rerun()
        st.markdown("**📝 Gerar outro roteiro**  \nEscreve uma história nova com a mesma ideia e produz tudo de novo "
                    f"(≈ US$ 1,50 e ~{services.estimated_production_minutes(view.story.duration_minutes if view.story else None)}"
                    " min). Só para vídeos que ainda não foram ao YouTube.")
        allowed = not manifest.youtube.video_id
        if st.button("Gerar outro roteiro", disabled=busy or not allowed, key="more-script", width="stretch"):
            ui.enqueue(data, "regenerate_script", view.story_id)
            st.rerun()
    with col2:
        st.markdown("**🎞️ Remontar o vídeo**  \nMonta o vídeo de novo com as mesmas cenas e narração, com os efeitos especiais "
                    "(sem custo de IA; leva uns 4 minutos por minuto de vídeo). "
                    "Só antes de enviar ao YouTube.")
        if st.button("Remontar o vídeo", disabled=busy or bool(manifest.youtube.video_id), key="more-render",
                     width="stretch"):
            ui.enqueue(data, "redo_video", view.story_id)
            st.rerun()
        if manifest.youtube.video_id:
            public = (manifest.youtube.privacy_status or "") == "public"
            st.markdown("**🔒 Visibilidade no YouTube**  \n" + ("O vídeo está público." if public else "O vídeo está privado."))
            if public:
                if st.button("Deixar privado", disabled=busy, key="more-private", width="stretch"):
                    ui.enqueue(data, "unpublish", view.story_id)
                    st.rerun()
            elif st.button("Publicar para todos", disabled=busy, key="more-public", width="stretch", type="primary"):
                ui.publish_dialog(data, view)


# ------------------------------------------------------------------------------------------------ Produção


STAGE_WORDS = {
    "validate_input": "Conferindo a planilha", "generate_story": "Escrevendo o roteiro",
    "validate_story": "Verificando segurança infantil", "create_bibles": "Criando os personagens",
    "generate_audio": "Gravando a narração", "generate_images": "Desenhando as cenas",
    "render_video": "Montando o vídeo", "generate_thumbnail": "Criando a capa",
    "run_quality_checks": "Conferindo a qualidade", "approval_gate": "Aguardando aprovação",
    "upload_youtube": "Enviando ao YouTube", "verify_youtube_processing": "YouTube processando",
}
# Same stages, documentary wording where the kids words would be wrong
DOCUMENTARY_STAGE_WORDS = {**STAGE_WORDS, "validate_story": "Conferindo o conteúdo",
                           "create_bibles": "Definindo o visual"}


def friendly_log(text: str, content_type: ContentType = ContentType.KIDS) -> list[str]:
    """Only finished/failed stages (no duplicated 'started' lines) and upload percentages."""
    words = STAGE_WORDS if content_type is ContentType.KIDS else DOCUMENTARY_STAGE_WORDS
    lines = []
    for raw in text.splitlines():
        match = re.search(r"(\d\d:\d\d:\d\d) \w+ +(?:\[\S+\] )?(\w+): stage (success|failed)", raw)
        if match:
            clock, stage, event = match.groups()
            word = words.get(stage, stage)
            icon = {"success": "✅", "failed": "❌"}[event]
            lines.append(f"{clock}  {icon} {word}")
        elif "upload " in raw and "%" in raw:
            pct = re.search(r"upload (\d+)%", raw)
            if pct:
                lines.append(f"📤 Enviando… {pct.group(1)}%")
        elif "download " in raw and "%" in raw:
            pct = re.search(r"download (\d+)%", raw)
            if pct:
                lines.append(f"⬇️ Baixando… {pct.group(1)}%")
    return lines


def _job_type(data: ui.AppData, job) -> ContentType:  # noqa: ANN001 - app Job
    """The tab a task works on: its story's type, or the tab a 'produce all' was started from."""
    view = next((v for v in data.views if v.story_id == job.story_id), None) if job.story_id else None
    if view is not None:
        return view.content_type
    try:
        return ContentType(job.options.get("content_type") or ContentType.KIDS.value)
    except ValueError:
        return ContentType.KIDS


def _profile_emoji(data: ui.AppData, kind: ContentType) -> str:
    from kids_story_factory.profiles import profile_for

    return profile_for(data.settings, kind).emoji


def _standalone_title(data: ui.AppData, job) -> str:  # noqa: ANN001 - app Job
    if not (job.story_id and job.action.startswith("standalone_")):
        return ""
    from kids_story_factory.standalone import StandaloneStore

    record = StandaloneStore(data.settings).load(job.story_id)
    return record.title if record else ""


def production() -> None:
    ui.setup_page()
    data = ui.load_data()
    _header("⚙️ Produção", "O que está sendo feito agora e o que já foi feito.")
    active = data.jobs.active_jobs()
    if not active:
        st.success("Nada em andamento agora.", icon="😴")
    else:
        ui.watch_jobs(data)
    for job in active:
        with st.container(border=True):
            title = next((v.title for v in data.views if v.story_id == job.story_id), "") or _standalone_title(data, job)
            kind = _job_type(data, job)
            # This page shows every running task; the emoji says which tab it belongs to
            if job.action == "youtube_download":  # its "story id" is the YouTube video id: name the task by the video
                st.markdown(f"**⬇️ {job.running_label}** · {job.options.get('title', '')}")
            else:
                emoji = _profile_emoji(data, kind)
                st.markdown(f"**{emoji} {job.running_label}** "
                            f"{('· ' + job.story_id + ' ' + title) if job.story_id else ''}")
            if job.status == "queued":
                st.caption("⏳ Na fila: começa quando a tarefa anterior terminar.")
                if st.button("Cancelar", key=f"cancel-{job.id}"):
                    data.jobs.cancel(job.id)
                    st.rerun()
            else:
                manifest = data.store.load(job.story_id) if job.story_id else None
                if job.action in ("produce", "retry", "regenerate_script") and job.story_id:
                    checklist = services.production_checklist(manifest, running=True)
                    left, right = st.columns(2)
                    half = (len(checklist) + 1) // 2
                    left.markdown("  \n".join(f"{icon} {label}" for icon, label in checklist[:half]))
                    right.markdown("  \n".join(f"{icon} {label}" for icon, label in checklist[half:]))
                else:
                    steps = friendly_log(job.log_tail(300), kind)
                    st.markdown("  \n".join(steps[-4:]) if steps else "⏳ Trabalhando…")
                minutes = int((job.duration_seconds() or 0) // 60)
                story_view = next((v for v in data.views if v.story_id == job.story_id), None)
                expected = services.estimated_production_minutes(
                    story_view.story.duration_minutes if story_view and story_view.story else None)
                st.caption(f"Rodando há {minutes} min. Esta tarefa costuma levar ~{expected} min.")
                with st.expander("Detalhes técnicos"):
                    st.code(job.log_tail(40) or "(sem registro ainda)")

    st.subheader("Histórico")
    history = [j for j in data.jobs.list(limit=40) if not j.active]
    if not history:
        st.caption("Nenhuma tarefa concluída ainda.")
    for job in history:
        icon = {"done": "✅", "failed": "❌", "cancelled": "🚫"}.get(job.status, "•")
        when = job.finished_at.replace("T", " ").replace("Z", " UTC") if job.finished_at else ""
        duration = job.duration_seconds()
        # a download's "story id" is the YouTube video id: name it by the video's title
        what = job.options.get("title") if job.action == "youtube_download" else job.story_id
        with st.expander(f"{icon} {job.label} {('· ' + what) if what else ''} — {when}"
                         + (f" ({int(duration // 60)} min)" if duration else "")):
            if job.status == "failed":
                view = next((v for v in data.views if v.story_id == job.story_id), None)
                if view and view.manifest and view.manifest.error_code:
                    st.warning(services.explain_error(view.manifest))
                elif job.message:
                    st.warning(job.message)
                if view:
                    for action in view.actions[:1]:
                        ui.action_button(data, view, action, key_prefix=f"hist-{job.id}")
            st.code(job.log_tail(25) or "(sem registro)")


# ------------------------------------------------------------------------------------------------ Vídeo avulso


def _save_upload(uploaded, folder: Path) -> Path:  # noqa: ANN001 - streamlit UploadedFile
    """Stream the browser upload to disk (big videos never sit twice in memory)."""
    import shutil

    folder.mkdir(parents=True, exist_ok=True)
    target = folder / Path(uploaded.name).name
    with target.open("wb") as out:
        shutil.copyfileobj(uploaded, out, 16 * 1024 * 1024)
    return target


def _standalone_new(data: ui.AppData, store) -> None:  # noqa: ANN001 - StandaloneStore
    from kids_story_factory.standalone import CATEGORIES, THUMBNAIL_EXTENSIONS, VIDEO_EXTENSIONS, StandaloneError

    with st.form("standalone-new", clear_on_submit=True, border=False):
        video = st.file_uploader("Arquivo do vídeo", type=sorted(e.lstrip(".") for e in VIDEO_EXTENSIONS))
        title = st.text_input("Título no YouTube", max_chars=100, placeholder="Ex.: Um dia nos bastidores da nossa empresa")
        description = st.text_area("Descrição", height=140,
                                   placeholder="Conte do que se trata o vídeo. Aparece abaixo do vídeo no YouTube.")
        tags = st.text_input("Palavras-chave (opcional, separadas por vírgula)", placeholder="bastidores, sua empresa, seu produto")
        left, right = st.columns(2)
        category = left.selectbox("Categoria", list(CATEGORIES), format_func=lambda c: CATEGORIES[c])
        kids = right.radio("É um vídeo feito para crianças?", [False, True], horizontal=True,
                           format_func=lambda v: "Sim" if v else "Não")
        synthetic = st.checkbox("Tem pessoas, lugares ou vozes realistas criados por IA",
                                help="O YouTube pede para avisar quando algo parece real, mas foi criado por IA. "
                                     "Música feita por IA sozinha não precisa.")
        thumbnail = st.file_uploader("Capa (opcional, JPG ou PNG)",
                                     type=sorted(e.lstrip(".") for e in THUMBNAIL_EXTENSIONS))
        submitted = st.form_submit_button("💾 Salvar para revisar", type="primary", width="stretch")
    if not submitted:
        return
    if video is None or not title.strip():
        st.error("Escolha o arquivo do vídeo e escreva um título.")
        return
    incoming = store.root / "_incoming"
    with st.spinner("Guardando o vídeo…"):
        try:
            video_path = _save_upload(video, incoming)
            thumb_path = _save_upload(thumbnail, incoming) if thumbnail is not None else None
            record = store.create(video_path, title=title, description=description, tags=tags.split(","),
                                  category_id=category, made_for_kids=kids, contains_synthetic_media=synthetic,
                                  thumbnail=thumb_path, by=data.settings.app.operator_name,
                                  original_name=video.name, move=True, footer=data.settings.app.standalone_footer)
        except StandaloneError as exc:
            st.error(f"Não deu para salvar: {exc}")
            return
        except Exception:  # noqa: BLE001 - plain message for the operator
            st.error("O arquivo não parece ser um vídeo válido. Fale com quem cuida da instalação.")
            return
    st.toast(f"Vídeo salvo: {record.title}", icon="💾")
    _cloud_after_change(data)
    st.rerun()


def _standalone_edit(store, record) -> None:  # noqa: ANN001
    from kids_story_factory.standalone import CATEGORIES, metadata_errors

    with st.form(f"standalone-edit-{record.id}", border=False):
        title = st.text_input("Título no YouTube", value=record.title, max_chars=100)
        description = st.text_area("Descrição", value=record.description, height=140)
        footer = st.text_area("Convite no fim da descrição (curtir e se inscrever)", value=record.footer, height=70)
        tags = st.text_input("Palavras-chave", value=", ".join(record.tags))
        categories = list(CATEGORIES)
        category = st.selectbox("Categoria", categories,
                                index=categories.index(record.category_id) if record.category_id in CATEGORIES else 0,
                                format_func=lambda c: CATEGORIES[c])
        saved = st.form_submit_button("Salvar alterações", width="stretch")
    if not saved:
        return
    updated = record.model_copy(update={"title": title.strip(), "description": description.strip(), "footer": footer.strip(),
                                        "tags": [t.strip() for t in tags.split(",") if t.strip()],
                                        "category_id": category})
    errors = metadata_errors(updated)
    if errors:
        st.error("; ".join(errors))
        return
    updated.event("editado")
    store.save(updated)
    st.rerun()


def _cloud_after_change(data: ui.AppData) -> None:
    """A video was added or changed in the app without a task: queue the cloud archive (it only sends what is new)."""
    if data.settings.cloud.provider != "none" and not any(j.active and j.action == "cloud_sync" for j in data.jobs.list(limit=20)):
        data.jobs.enqueue("cloud_sync", None, operator=data.settings.app.operator_name)


@st.cache_data(ttl=3000, show_spinner=False)
def _cloud_url(blob: str, version: str = "") -> str:
    """The link is good for cloud.playback_minutes; keep it a little less than that. `version` (when the file last went
    up) is part of the link: a video replaced under the same name (same AV id) must not play from the browser's copy of
    the old one — Azure sends no cache headers, so the browser keeps a video it has already seen at the same address."""
    url = services.cloud_video_url(ui.get_settings(), blob)
    return f"{url}&v={quote(version, safe='')}" if url and version and "?" in url else url  # only signed links have a query


def _play(data: ui.AppData, path, *, story_id: str | None = None, record=None,  # noqa: ANN001
          audio: bool = False) -> bool:
    """Show the video (or play the sound): from this computer while a task still has it here, otherwise straight
    from the cloud."""
    show = st.audio if audio else st.video
    if path is not None and Path(path).exists():
        show(str(path))
        return True
    status = services.cloud_status(data.settings, story_id=story_id, record=record)
    if status is None or not status.video_blob:
        return False
    url = _cloud_url(status.video_blob, status.uploaded_at)
    if not url:
        st.warning("O vídeo está guardado na nuvem, mas não consegui abrir agora. Veja “Conexões e ajuda”.", icon="☁️")
        return True
    show(url)
    return True


def _cloud_line(data: ui.AppData, *, story_id: str | None = None, record=None) -> None:  # noqa: ANN001
    """One line saying whether the video is in the cloud."""
    status = services.cloud_status(data.settings, story_id=story_id, record=record)
    if status is not None:
        st.caption(status.label)


def _cloud_panel(data: ui.AppData) -> None:
    if data.settings.cloud.provider == "none":
        return
    st.subheader("☁️ Acervo de vídeos na nuvem")
    st.caption("Os vídeos ficam guardados na nuvem (Azure), não neste computador. Quando uma tarefa termina, o "
               "vídeo vai para a nuvem e sai daqui sozinho; o aplicativo toca direto de lá.")
    pending = services.cloud_pending(data.settings)
    local = services.cloud_local_videos(data.settings)
    busy = any(j.active for j in data.jobs.list(limit=20))
    if busy:
        st.info("Há uma tarefa trabalhando agora: o vídeo dela fica neste computador até terminar. "
                "Acompanhe em ⚙️ Produção.", icon="☁️")
    elif pending:
        st.warning(f"{len(pending)} vídeo(s) ainda fora da nuvem: {', '.join(pending[:12])}"
                   + ("…" if len(pending) > 12 else "") + ". Clique no botão abaixo.", icon="☁️")
    elif local:
        st.warning(f"{len(local)} arquivo(s) de vídeo ainda neste computador. Clique no botão abaixo para "
                   "mandar para a nuvem e tirar daqui.", icon="☁️")
    else:
        st.success("Todos os vídeos estão na nuvem e nenhum arquivo de vídeo ficou neste computador.", icon="☁️")
    if st.button(ACTIONS["cloud_sync"].label, key="cloud-sync-now", disabled=busy,
                 type="primary" if pending else "secondary"):
        ui.enqueue(data, "cloud_sync", None)
        st.rerun()


def _standalone_card(data: ui.AppData, store, record) -> None:  # noqa: ANN001
    from kids_story_factory.standalone import CATEGORIES

    job = services.standalone_job(data.jobs, record.id)
    status = services.standalone_status(record, job)
    with st.container(border=True):
        st.markdown(f"<div class='ksf-title'>{record.title}</div>", unsafe_allow_html=True)
        st.badge(status.label, icon=status.emoji, color=status.color)  # type: ignore[arg-type]
        if status.explanation:
            st.markdown(f"<div class='ksf-help'>{status.explanation}</div>", unsafe_allow_html=True)
        if status.key == "attention" and job is not None and job.message:
            st.caption("Detalhe técnico: " + job.message)
        video_col, side_col = st.columns([1.7, 1])
        with video_col:
            if st.toggle("▶️ Assistir aqui", key=f"av-watch-{record.id}"):
                if not _play(data, store.video_path(record), record=record):
                    st.warning("Não encontrei o vídeo, nem aqui nem na nuvem. Fale com quem cuida da instalação.")
            if record.description:
                st.caption(record.description.replace("\n", "  \n"))
            if record.chapters:
                from kids_story_factory.standalone import format_timestamp

                with st.expander(f"📑 Capítulos no YouTube ({len(record.chapters)})"):
                    st.markdown("  \n".join(f"`{format_timestamp(c.start)}` {c.title}" for c in record.chapters))
        with side_col:
            thumb = store.thumbnail_path(record)
            if thumb is not None and thumb.exists():
                st.image(str(thumb), caption="Capa", width="stretch")
            size_mb = f"{record.size_bytes / 1024 / 1024:,.0f}".replace(",", ".")
            st.markdown("  \n".join([
                f"⏱️ Duração: {services.format_duration(record.duration_seconds)}",
                f"🖥️ Imagem: {record.width}×{record.height} · {size_mb} MB",
                f"🏷️ Categoria: {CATEGORIES.get(record.category_id, record.category_id)}",
                f"🧒 Para crianças: {'Sim' if record.made_for_kids else 'Não'}",
                f"📝 Legenda: {'Sim (vai junto para o YouTube)' if record.captions_file else 'Não'}",
            ]))
            _cloud_line(data, record=record)
            for action in services.standalone_actions(status, record):
                ui.standalone_button(data, record, action, key_prefix="av")
        if not record.video_id and status.key == "review":
            with st.expander("✏️ Mudar título ou descrição"):
                _standalone_edit(store, record)
            if record.instagram_state == "NONE" and st.button("🗑️ Tirar da lista", key=f"av-delete-{record.id}"):
                ui.standalone_delete_dialog(record)
        _instagram_panel(data, store, record)


def _instagram_panel(data: ui.AppData, store, record) -> None:  # noqa: ANN001 - StandaloneStore, StandaloneVideo
    """The same video as an Instagram Reel: which file goes, the caption, and one button to post."""
    from kids_story_factory.standalone import (
        REELS_EXTENSIONS,
        StandaloneError,
        default_instagram_caption,
        instagram_caption_text,
        instagram_errors,
        instagram_shape,
        instagram_warnings,
        remove_reels,
        set_instagram_text,
        set_reels,
    )

    settings, operator = data.settings, data.settings.app.operator_name
    job = services.instagram_job(data.jobs, record.id)
    status = services.instagram_status(record, job, services.instagram_connected(settings))
    with st.expander(f"📸 Instagram (Reels) — {status.label}", expanded=status.key in ("working", "resume", "attention")):
        st.badge(status.label, icon=status.emoji, color=status.color)  # type: ignore[arg-type]
        if status.explanation:
            st.markdown(f"<div class='ksf-help'>{status.explanation}</div>", unsafe_allow_html=True)
        detail = record.instagram_failure or (job.message if job is not None else "")
        if status.key == "attention" and detail:
            st.caption("Detalhe técnico: " + detail)
        if status.key == "published":
            ui.instagram_button(data, record, services.instagram_actions(status)[0], key_prefix="ig")
            st.caption(instagram_caption_text(settings, record).replace("\n", "  \n"))
            return
        duration, width, height, size = instagram_shape(record)
        which = "a versão em pé anexada" if record.reels_file else "o mesmo vídeo do YouTube"
        size_mb = f"{size / 1024 / 1024:,.0f}".replace(",", ".")
        st.markdown(f"🎞️ Vai para o Instagram **{which}**: {width}×{height}, "
                    f"{services.format_duration(duration)}, {size_mb} MB.")
        for warning in instagram_warnings(record):
            st.info(warning, icon="📱")
        if status.key in ("working", "resume"):  # nothing can change while a post is in flight
            for action in services.instagram_actions(status):
                ui.instagram_button(data, record, action, key_prefix="ig")
            return
        with st.form(f"ig-edit-{record.id}", border=False):
            vertical = st.file_uploader("Versão em pé para o Reels (opcional, MP4 ou MOV)",
                                        type=sorted(e.lstrip(".") for e in REELS_EXTENSIONS))
            caption = st.text_area("Legenda do Instagram (com as hashtags)", height=200,
                                   value=record.instagram_caption or default_instagram_caption(record),
                                   max_chars=settings.instagram.caption_max_chars)
            cover = st.number_input("Capa: qual segundo do vídeo mostrar", min_value=0.0, step=1.0,
                                    max_value=float(max(duration, 0.0)),
                                    value=float(min(record.instagram_cover_seconds, max(duration, 0.0))))
            saved = st.form_submit_button("💾 Salvar para o Instagram", width="stretch")
        if saved:
            try:
                if vertical is not None:
                    set_reels(store, record.id, _save_upload(vertical, store.root / "_incoming"), by=operator, move=True)
                    _cloud_after_change(data)
                set_instagram_text(store, record.id, caption=caption, cover_seconds=cover, by=operator)
            except StandaloneError as exc:
                st.error(f"Não deu para salvar: {exc}")
                return
            except Exception:  # noqa: BLE001 - plain message for the operator
                st.error("O arquivo não parece ser um vídeo válido. Fale com quem cuida da instalação.")
                return
            st.toast("Instagram: vídeo e legenda salvos", icon="📸")
            st.rerun()
        if record.reels_file and st.button("↩️ Voltar a usar o mesmo vídeo do YouTube", key=f"ig-unreels-{record.id}"):
            remove_reels(store, record.id, by=operator)
            st.rerun()
        errors = instagram_errors(settings, store, record)
        if errors:
            st.error("Antes de postar, corrija: " + "; ".join(errors) + ".")
            return
        for action in services.instagram_actions(status):
            ui.instagram_button(data, record, action, key_prefix="ig")


def standalone() -> None:
    from kids_story_factory.standalone import StandaloneStore

    ui.setup_page()
    data = ui.load_data()
    _header("📤 Vídeo avulso", "Um vídeo pronto, feito fora da fábrica, publicado no mesmo canal do YouTube.")
    store = StandaloneStore(data.settings)
    records = [r for r in store.list() if r.kind == "avulso"]
    if any(j.action.startswith("standalone_") for j in data.jobs.active_jobs()):
        ui.watch_jobs(data)
    with st.expander("➕ Adicionar um vídeo", expanded=not records):
        _standalone_new(data, store)
    if not records:
        st.info("Nenhum vídeo avulso ainda. Clique em “Adicionar um vídeo” acima.")
    for record in records:
        _standalone_card(data, store, record)


# ------------------------------------------------------------------------------------------------ Baixar do YouTube


def _megabytes(size_bytes: int) -> str:
    if not size_bytes:
        return ""
    megabytes = size_bytes / 1024 / 1024
    return f"{megabytes / 1024:.1f} GB".replace(".", ",") if megabytes >= 1024 else f"{megabytes:,.0f} MB".replace(",", ".")


def _quality_label(option) -> str:  # noqa: ANN001 - downloads.QualityOption
    size = _megabytes(option.size_bytes)
    return option.label + (f" · {option.fps} quadros/s" if option.fps > 30 else "") + (f" — cerca de {size}" if size else "")


@st.cache_data(ttl=3000, show_spinner=False)
def _cloud_save_url(blob: str, name: str) -> str:
    """Link that saves the file from the cloud under a readable name (good for cloud.playback_minutes)."""
    return services.cloud_video_url(ui.get_settings(), blob, name)


def _download_lookup(data: ui.AppData) -> None:
    from kids_story_factory import downloads

    with st.form("yt-lookup", border=False):
        link = st.text_input("Link do vídeo do YouTube", placeholder="https://www.youtube.com/watch?v=…")
        looked = st.form_submit_button("🔍 Ver as opções de qualidade", type="primary", width="stretch")
    st.caption("Baixe só vídeos que são seus, de licença livre (Creative Commons) ou que você tem autorização para usar.")
    if not looked:
        return
    st.session_state.pop("yt-info", None)
    if not link.strip():
        st.error("Cole primeiro o link do vídeo.")
        return
    with st.spinner("Olhando o vídeo no YouTube…"):
        try:
            st.session_state["yt-info"] = downloads.fetch_info(data.settings, link)
        except downloads.DownloadError as exc:
            st.error(str(exc))
        except Exception:  # noqa: BLE001 - plain message for the operator
            st.error("Não deu para olhar esse vídeo agora. Tente de novo; se continuar, fale com quem cuida da instalação.")


def _download_offer(data: ui.AppData, info) -> None:  # noqa: ANN001 - downloads.VideoInfo
    from kids_story_factory.downloads import H264_MAX_HEIGHT

    with st.container(border=True):
        cover, body = st.columns([1, 2])
        if info.thumbnail:
            cover.image(info.thumbnail, width="stretch")
        with body:
            st.markdown(f"<div class='ksf-title'>{html.escape(info.title)}</div>", unsafe_allow_html=True)
            facts = [f"📺 {info.channel}" if info.channel else "", f"⏱️ {services.format_duration(info.duration)}"]
            st.caption(" · ".join(f for f in facts if f))
            if info.license:
                st.caption(f"📜 Licença no YouTube: {info.license}")
        kind = st.radio("O que você quer?", ["video", "audio"], horizontal=True, key=f"yt-kind-{info.video_id}",
                        format_func=lambda k: "🎞️ O vídeo (MP4)" if k == "video" else "🎧 Só o som (MP3)")
        height = None
        if kind == "video":
            wanted = data.settings.downloads.default_height
            first = next((i for i, o in enumerate(info.options) if o.short_side <= wanted), 0)
            choice = st.selectbox("Qualidade da imagem", info.options, index=first, key=f"yt-quality-{info.video_id}",
                                  format_func=_quality_label)
            height = choice.height
            if choice.short_side > H264_MAX_HEIGHT:
                st.caption("Acima de Full HD o YouTube só entrega o vídeo em AV1/VP9: toca no navegador e no VLC, "
                           "mas alguns editores de vídeo não abrem.")
        else:
            st.caption(f"Só o som, em MP3 de boa qualidade (cerca de {_megabytes(int(info.duration * 192 * 1000 / 8))}).")
        if st.button("⬇️ Baixar", key=f"yt-go-{info.video_id}", type="primary", width="stretch"):
            ui.enqueue(data, "youtube_download", info.video_id, url=info.url, height=height, audio_only=kind == "audio",
                       title=info.title)
            st.session_state.pop("yt-info", None)
            st.rerun()


def _download_card(data: ui.AppData, store, record) -> None:  # noqa: ANN001 - DownloadStore, DownloadRecord
    audio = record.kind == "audio"
    with st.container(border=True):
        cover, body = st.columns([1, 3])
        thumb = store.thumbnail_path(record)
        if thumb is not None and thumb.exists():
            cover.image(str(thumb), width="stretch")
        with body:
            st.markdown(f"<div class='ksf-title'>{html.escape(record.title)}</div>", unsafe_allow_html=True)
            day = record.created_at[:10]
            facts = [f"📺 {record.channel}" if record.channel else "", f"⏱️ {services.format_duration(record.duration_seconds)}",
                     "🎧 MP3" if audio else f"🎞️ {record.quality} ({record.width}×{record.height})",
                     f"💾 {_megabytes(record.size_bytes)}", f"📅 {day[8:10]}/{day[5:7]}/{day[:4]}" if len(day) == 10 else ""]
            st.caption(" · ".join(f for f in facts if f))
            if record.license:
                st.caption(f"📜 Licença no YouTube: {record.license}")
            _cloud_line(data, record=record)
        if st.toggle("🎧 Ouvir aqui" if audio else "▶️ Assistir aqui", key=f"yt-watch-{record.id}"):
            if not _play(data, store.media_path(record), record=record, audio=audio):
                st.warning("Não encontrei o arquivo, nem aqui nem na nuvem. Fale com quem cuida da instalação.")
        left, right = st.columns(2)
        with left:
            saving = st.toggle("💾 Salvar no meu computador", key=f"yt-save-{record.id}")
        right.link_button("🔗 Abrir no YouTube", record.url, width="stretch")
        if not saving:
            return
        local = store.media_path(record)
        if local.exists():
            st.caption("O arquivo está neste computador agora (a tarefa acabou de baixar e ainda vai para a nuvem). "
                       f"Ele fica em: {local}")
            return
        status = services.cloud_status(data.settings, record=record)
        url = _cloud_save_url(status.video_blob, record.save_name) if status is not None and status.video_blob else ""
        if url:
            st.link_button("⬇️ Clique aqui para salvar o arquivo", url, type="primary", width="stretch")
            st.caption("O download começa direto da nuvem e o link vale por 2 horas.")
        else:
            st.warning("Não consegui preparar o arquivo agora. Veja “Conexões e ajuda” ou fale com quem cuida da instalação.")


def youtube_download() -> None:
    from kids_story_factory.downloads import DownloadStore

    ui.setup_page()
    data = ui.load_data()
    _header("⬇️ Baixar do YouTube", "Cole o link de um vídeo, escolha a qualidade e guarde para usar depois.")
    store = DownloadStore(data.settings)
    active = services.download_jobs(data.jobs)
    if active:
        ui.watch_jobs(data)
        for job in active:
            progress = friendly_log(job.log_tail(60))
            if job.status == "queued":
                waiting = "⏳ Na fila: começa quando a tarefa anterior terminar."
            else:
                waiting = progress[-1] if progress else "⏳ Começando…"
            st.info(f"**{job.options.get('title') or job.story_id}** — {waiting}", icon="⬇️")
    failed = services.last_download_failure(data.jobs)
    if failed is not None:
        reason = failed.message.removeprefix("error:").strip() or "Houve um problema. Fale com quem cuida da instalação."
        st.error(f"Não consegui baixar “{failed.options.get('title', '')}”. {reason}")
    _download_lookup(data)
    info = st.session_state.get("yt-info")
    if info is not None:
        _download_offer(data, info)
    records = store.list()
    st.subheader("📚 Já baixados")
    if not records:
        st.info("Nada baixado ainda. Cole um link acima para começar.")
        return
    st.caption("Os arquivos ficam guardados na nuvem, como os outros vídeos do aplicativo.")
    for record in records:
        _download_card(data, store, record)


# ------------------------------------------------------------------------------------------------ Aulas técnicas


def _lesson_pending(data: ui.AppData, store, lesson) -> None:  # noqa: ANN001 - StandaloneStore, LessonFolder
    from kids_story_factory.standalone import StandaloneError, import_lesson

    with st.container(border=True):
        st.markdown(f"<div class='ksf-title'>{lesson.title or lesson.name}</div>", unsafe_allow_html=True)
        st.badge("Edição pronta, falta trazer para revisar", icon="📦", color="violet")
        st.caption(f"📁 {lesson.folder}")
        if lesson.error:
            st.warning(lesson.error + " — fale com quem cuida da instalação.")
            return
        if st.button("📥 Trazer para revisar", key=f"lesson-import-{lesson.name}", type="primary", width="stretch"):
            with st.spinner("Conferindo o vídeo da aula (pode levar alguns segundos para arquivos grandes)…"):
                try:
                    record = import_lesson(data.settings, store, lesson.folder, by=data.settings.app.operator_name)
                except StandaloneError as exc:
                    st.error(f"Não deu para trazer a aula: {exc}")
                    return
            st.toast(f"Aula pronta para revisar: {record.title}", icon="🎓")
            _cloud_after_change(data)
            st.rerun()


def lessons() -> None:
    from kids_story_factory.standalone import StandaloneStore, lessons_root, scan_lessons

    ui.setup_page()
    data = ui.load_data()
    _header("🎓 Aulas técnicas", "Aulas gravadas para o canal: a edição fica pronta na pasta e daqui vai para o YouTube.")
    store = StandaloneStore(data.settings)
    root = lessons_root(data.settings)
    if any(j.action.startswith("standalone_") for j in data.jobs.active_jobs()):
        ui.watch_jobs(data)
    with st.expander("ℹ️ Como publicar uma aula", expanded=False):
        st.markdown(
            f"1. Grave a aula e salve numa pasta nova dentro de **{root}** (uma pasta por aula), junto com a "
            "apresentação.\n"
            "2. Peça ao Claude a edição: introdução, cortes dos silêncios, legendas, capítulos e capa.\n"
            f"3. Quando a edição termina, ela aparece aqui em “Prontas para revisar”.\n"
            "4. Assista, aprove e escolha quem pode ver. Os capítulos entram sozinhos na descrição do YouTube.")
    if not root.is_dir():
        st.warning(f"A pasta das aulas ({root}) não foi encontrada. Confira se o disco está conectado ou fale com quem cuida da instalação.")
        return
    folders = scan_lessons(data.settings, store)
    pending = [f for f in folders if f.package is not None and f.record_id is None]
    editing = [f for f in folders if f.package is None]
    records = [r for r in store.list() if r.kind == "aula"]
    if pending:
        st.subheader("📦 Prontas para revisar")
        for lesson in pending:
            _lesson_pending(data, store, lesson)
    if editing:
        st.subheader("✂️ Em edição")
        st.caption("Gravações recebidas; a edição ainda não terminou.")
        st.markdown("  \n".join(f"🎬 {f.name}" for f in editing))
    if records:
        st.subheader("🎓 Aulas no aplicativo")
        for record in records:
            _standalone_card(data, store, record)
    if not (pending or editing or records):
        st.info(f"Nenhuma aula ainda. Crie uma pasta dentro de {root} com a gravação e a apresentação.")


# ------------------------------------------------------------------------------------------------ Custos


def costs() -> None:
    ui.setup_page()
    data = ui.load_data()
    _header("💰 Custos e limites", "Quanto já foi gasto e quanto ainda dá para produzir.")
    col1, col2, col3 = st.columns(3)
    month = services.month_cost(data.db)
    produced = [v for v in data.shown if v.manifest and v.manifest.video.validated]
    average = (sum(v.cost for v in produced) / len(produced)) if produced else 0
    # The month and the voice are shared by kids stories and documentaries: this number covers both
    col1.metric("Gasto total no mês", f"US$ {month:.2f}")
    col2.metric("Custo médio por história" if _kids(data) else "Custo médio por documentário", f"US$ {average:.2f}")
    uploads = services.youtube_uploads_today(data.db)
    col3.metric("Envios ao YouTube hoje", f"{uploads} de ~6")

    st.subheader("🎙️ Voz (ElevenLabs)")
    if data.quota:
        used, limit = data.quota["used"], max(1, data.quota["limit"])
        per_story = _chars_per_story(data)
        st.progress(min(1.0, used / limit), text=f"Usados {used} de {limit} caracteres")
        resets = data.quota["resets_at"].strftime("%d/%m/%Y") if data.quota.get("resets_at") else "?"
        noun = "histórias" if _kids(data) else "documentários"
        st.markdown(f"Restam **{data.quota['remaining']} caracteres**, o suficiente para cerca de "
                    f"**{data.quota['remaining'] // max(1, per_story)} {noun}**. Renova em **{resets}**.")
    else:
        st.warning("Não foi possível consultar a voz agora.")

    st.subheader("📊 Custo por história" if _kids(data) else "📊 Custo por documentário")
    rows = services.cost_by_story(data.db, data.content_type)
    if rows:
        import pandas as pd

        frame = pd.DataFrame(rows)
        friendly = {v.story_id: f"{v.friendly.emoji} {v.friendly.label}" for v in data.views}
        frame["situacao"] = frame["story_id"].map(friendly).fillna("")
        frame["História"] = frame["story_id"] + " · " + frame["title"].fillna("")
        st.bar_chart(frame, x="História", y="cost_usd", x_label="US$", y_label="", horizontal=True,
                     color="#7B5CD6", height=max(160, 60 * len(frame)))
        st.dataframe(
            frame[["story_id", "title", "situacao", "cost_usd", "youtube_url"]],
            hide_index=True, width="stretch",
            column_config={
                "story_id": "Nº", "title": "História", "situacao": "Situação",
                "cost_usd": st.column_config.NumberColumn("Custo (US$)", format="%.2f"),
                "youtube_url": st.column_config.LinkColumn("YouTube", display_text="abrir"),
            })
    _billing_audit(data)


# ------------------------------------------------------------------------------------------------ Desempenho

# How much of a story people watch, turned into a verdict. Thresholds are deliberately generous:
# on kids' content anything above half is strong.
_RETENTION_STEPS = (
    (50.0, "Ótimo", "🟢", "O público fica até boa parte do fim."),
    (35.0, "Bom", "🟡", "A maioria assiste um bom pedaço."),
    (20.0, "Fraco", "🟠", "Muita gente sai no meio."),
    (0.0, "Preocupante", "🔴", "Quase todo mundo sai no começo."),
)


def _retention_verdict(percentage: float) -> tuple[str, str, str]:
    for minimum, label, emoji, explanation in _RETENTION_STEPS:
        if percentage >= minimum:
            return label, emoji, explanation
    return "", "", ""


def _freshness_banner(report) -> None:
    """Say plainly which numbers are live and which lag, so nothing on the page reads as a contradiction."""
    if not report.covers_through:
        st.info("**O número de pessoas está em dia.** Os detalhes — quanto assistem e de onde vieram — o YouTube "
                "ainda não liberou. Isso é normal nos primeiros dias.", icon="🕐")
        return
    dia = report.covers_through.strftime("%d/%m")
    st.info(f"**O número de pessoas está em dia.** Os detalhes — quanto assistem e de onde vieram — o YouTube "
            f"libera com cerca de dois dias de atraso: **hoje eles vão até {dia}**.", icon="🕐")


def analytics() -> None:
    ui.setup_page()
    data = ui.load_data()
    _header("📊 Desempenho no YouTube", "Como as histórias estão indo com quem assiste.")

    from kids_story_factory.youtube import analytics as yt_analytics

    if yt_analytics.missing_scope(data.settings):
        st.warning("Falta liberar o acesso aos números do YouTube. Peça para quem cuida da instalação rodar `youtube-auth`.", icon="🔒")
        return

    publicados = [v for v in data.shown if v.manifest and v.manifest.youtube.video_id]
    if not publicados:
        st.info(("Nenhuma história foi para o YouTube ainda." if _kids(data) else
                 "Nenhum documentário foi para o YouTube ainda.")
                + " Assim que o primeiro vídeo subir, os números aparecem aqui.",
                icon="📺")
        return

    if st.button("🔄 Buscar números atualizados", key="analytics-refresh"):
        ui.youtube_report.clear()
        st.rerun()

    por_video = {v.manifest.youtube.video_id: v for v in publicados}
    report = ui.youtube_report(tuple(por_video))
    if not report.ok:
        st.error("Não consegui falar com o YouTube agora. Tente de novo em alguns minutos.", icon="📉")
        with st.expander("Detalhes técnicos"):
            st.code(report.error)
        return

    _freshness_banner(report)

    def nome(stats) -> str:
        view = por_video.get(stats.video_id)
        return view.title if view else (stats.title.split("|")[0].strip() or stats.video_id)

    # Reach comes from the public counter: it is current and matches what the operator sees on YouTube.
    # Retention and traffic sources only exist in Analytics, which lags about two days.
    alcance = sorted(report.videos, key=lambda v: -v.public_views)
    com_dados = report.with_data
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Pessoas que assistiram", sum(v.public_views for v in report.videos))
    col2.metric("Histórias no ar", len(report.videos))
    col3.metric("Chega a mais gente", nome(alcance[0]), f"{alcance[0].public_views} pessoas")
    if com_dados:
        prende = max(com_dados, key=lambda v: v.average_percentage)
        col4.metric("Prende mais a atenção", nome(prende), f"{prende.average_percentage:.0f}% da história")
    else:
        col4.metric("Prende mais a atenção", "—", "chega em 2 dias", delta_color="off")

    st.divider()
    st.subheader("🧲 Quanto da história as crianças assistem" if _kids(data)
                 else "🧲 Quanto do documentário as pessoas assistem")
    st.caption("É o número mais importante da página: mostra se a história segura quem começou a ver.")
    if not com_dados:
        st.info("O YouTube ainda não fechou esse número para nenhuma história. Leva cerca de dois dias.",
                icon="🕐")
    # One note for the section, not one per card: a warning repeated five times stops being read.
    poucas = [v for v in com_dados if v.views < 20]
    if len(poucas) > len(com_dados) / 2:
        st.warning("Ainda são poucas pessoas por história (menos de 20). Use estes números como pista, "
                   "não como conclusão — eles ainda vão mudar bastante.", icon="🌱")
    for stats in sorted(com_dados, key=lambda v: -v.average_percentage):
        rotulo, emoji, explicacao = _retention_verdict(stats.average_percentage)
        with st.container(border=True):
            topo, lado = st.columns([3, 1])
            with topo:
                st.markdown(f"<div class='ksf-title'>{nome(stats)}</div>", unsafe_allow_html=True)
                st.progress(min(1.0, stats.average_percentage / 100),
                            text=f"Assistem {stats.average_percentage:.0f}% da história  ·  {explicacao}")
                if stats.views < 20 and len(poucas) <= len(com_dados) / 2:
                    st.caption(f"Ainda são poucas pessoas ({stats.views}) — esse número pode mudar bastante.")
            lado.markdown(f"### {emoji}\n**{rotulo}**")
    sem_retencao = [v for v in report.videos if not v.has_data]
    if sem_retencao:
        st.caption("⏳ Ainda sem esse número: " + ", ".join(nome(v) for v in sem_retencao)
                   + ". Aparecem aqui cerca de dois dias depois da publicação.")

    st.subheader("📣 Quantas pessoas cada história alcançou" if _kids(data)
                 else "📣 Quantas pessoas cada documentário alcançou")
    for stats in alcance:
        with st.container(border=True):
            st.markdown(f"<div class='ksf-title'>{nome(stats)} — {stats.public_views} pessoas</div>",
                        unsafe_allow_html=True)
            if stats.sources:
                st.caption("De onde vieram:")
                for rotulo, quantidade in stats.sources:
                    st.markdown(f"- **{quantidade}** — {rotulo}")
                if stats.pending_views >= 5:
                    st.caption(f"⏳ Esses detalhes cobrem {stats.views} das {stats.public_views} pessoas. "
                               "O resto entra em cerca de dois dias.")
            elif stats.public_views:
                st.caption("⏳ De onde vieram: o YouTube libera esse detalhe em cerca de dois dias.")
            else:
                st.caption("Ninguém assistiu ainda.")

    if report.daily:
        st.subheader("📈 O canal nos últimos 30 dias")
        import pandas as pd

        frame = pd.DataFrame(report.daily, columns=["Dia", "Pessoas"])
        st.line_chart(frame, x="Dia", y="Pessoas", color="#7B5CD6", height=240)

    with st.expander("❓ O que cada número quer dizer"):
        st.markdown(
            "**Quanto da história assistem** — se uma história de 6 minutos tem 50%, em média as pessoas "
            "viram 3 minutos. Quanto maior, melhor: quer dizer que a história prende.\n\n"
            "**Quantas pessoas alcançou** — quantas abriram o vídeo. Depende muito de sorte e do horário "
            "em que foi publicado, então varia bastante de uma história para outra.\n\n"
            "**De onde vieram** — *Sugerido ao lado de outro vídeo* é o melhor de todos: quer dizer que o "
            "YouTube resolveu mostrar a história sozinho, sem ninguém procurar por ela.\n\n"
            "**Por que os números demoram** — o YouTube fecha a conta de cada dia com cerca de dois dias de "
            "atraso. O contador que aparece na página do vídeo é mais rápido, mas não traz estes detalhes.")


def _billing_audit(data: ui.AppData) -> None:
    st.subheader("🧾 Conferir com o que as plataformas cobraram")
    st.caption("Busca os valores cobrados direto na ElevenLabs e na OpenAI (sem estimativa) e corrige o aplicativo.")
    if st.button("🔎 Conferir custos agora", key="billing-audit"):
        from kids_story_factory.billing import audit

        with st.spinner("Consultando as plataformas…"):
            st.session_state["billing_report"] = audit(data.settings, data.db, apply=True)
        st.rerun()
    report = st.session_state.get("billing_report")
    if not report:
        return
    el, oa = report.get("elevenlabs", {}), report.get("openai", {})
    col1, col2 = st.columns(2)
    with col1, st.container(border=True):
        st.markdown("**🎙️ ElevenLabs (voz)**")
        if "error" in el:
            st.warning("Não foi possível consultar a ElevenLabs agora.")
        else:
            st.metric("Cobrado neste mês", f"US$ {el['billed_usd']:.2f}")
            st.caption(f"{el['credits']:.0f} créditos a US\\$ {el['usd_per_1k_credits']:.4f} por mil. "
                       f"Histórias: US\\$ {el['billed_usd'] - el['usd_outside_pipeline']:.2f} · "
                       f"testes fora do app: US\\$ {el['usd_outside_pipeline']:.2f}.")
            st.success("Custos de voz do aplicativo corrigidos com os valores da ElevenLabs.", icon="✅")
    with col2, st.container(border=True):
        st.markdown("**🖼️ OpenAI (roteiros e imagens)**")
        if "error" in oa:
            st.info("Para conferir a OpenAI é preciso uma chave de administrador (OPENAI_ADMIN_KEY). "
                    "Fale com quem cuida da instalação. Até lá, os valores da OpenAI no app são calculados pelos tokens usados.")
        else:
            st.metric("Cobrado neste mês (este projeto)", f"US$ {oa['billed_usd']:.2f}")
            st.caption(f"Histórias: US\\$ {oa['billed_usd'] - oa['usd_outside_pipeline'] - oa['unpriced_usd']:.2f} · "
                       f"testes fora do app: US\\$ {oa['usd_outside_pipeline']:.2f}.")
            st.success("Custos de roteiro e imagens corrigidos com os valores da OpenAI.", icon="✅")
    if "error" not in el or "error" not in oa:
        import pandas as pd

        voice = {}
        if "error" not in el:
            rows = data.db._query("SELECT story_id, SUM(cost_usd) AS usd FROM api_usage WHERE provider='elevenlabs' "
                                  "GROUP BY story_id")
            voice = {r["story_id"]: float(r["usd"] or 0) for r in rows}
        images = oa.get("per_story_usd", {}) if "error" not in oa else {}
        titles = {v.story_id: v.title for v in data.views}
        table = [{"Nº": sid, "História": titles.get(sid, ""), "Voz (US$)": voice.get(sid, 0.0),
                  "Roteiro e imagens (US$)": images.get(sid, 0.0),
                  "Total (US$)": voice.get(sid, 0.0) + images.get(sid, 0.0)}
                 for sid in sorted(set(voice) | set(images))]
        table.append({"Nº": "—", "História": "Testes fora do aplicativo",
                      "Voz (US$)": el.get("usd_outside_pipeline", 0.0), "Roteiro e imagens (US$)": oa.get("usd_outside_pipeline", 0.0),
                      "Total (US$)": el.get("usd_outside_pipeline", 0.0) + oa.get("usd_outside_pipeline", 0.0)})
        frame = pd.DataFrame(table)
        st.dataframe(frame, hide_index=True, width="stretch", column_config={
            c: st.column_config.NumberColumn(c, format="%.4f") for c in ("Voz (US$)", "Roteiro e imagens (US$)", "Total (US$)")})
        st.caption(f"Soma: US$ {frame['Total (US$)'].sum():.4f} — igual ao total cobrado pelas duas plataformas.")
    st.caption(f"Conferido em {report['checked_at'].replace('T', ' ').replace('Z', ' UTC')} · registro salvo em "
               f"{report['saved_to']}")


# ------------------------------------------------------------------------------------------------ Conexões e ajuda


@st.cache_data(ttl=600, show_spinner="Verificando as conexões…")
def _checks() -> list[dict]:
    return services.connection_checks(ui.get_settings())


def connections() -> None:
    ui.setup_page()
    data = ui.load_data()
    _header("🔌 Conexões e ajuda", "Se algo estiver vermelho, siga a instrução ao lado.")
    if st.button("🔄 Verificar agora"):
        _checks.clear()
    for check in _checks():
        with st.container(border=True):
            icon_col, text_col, fix_col = st.columns([0.4, 4, 1.6], vertical_alignment="center")
            icon_col.markdown("<div style='font-size:1.8rem'>" + ("🟢" if check["ok"] else "🔴") + "</div>",
                              unsafe_allow_html=True)
            text_col.markdown(f"**{check['name']}**  \n{check['detail']}"
                              + (f"  \n👉 {check['fix']}" if check["fix"] else ""))
            if check["fix_action"]:
                if fix_col.button(ACTIONS[check["fix_action"]].label, key=f"fix-{check['fix_action']}", type="primary"):
                    ui.enqueue(data, check["fix_action"], None)
                    _checks.clear()
                    st.info("Uma janela de login do Google vai abrir no navegador. Faça login e volte aqui.")

    _instagram_connect(data)
    _cloud_panel(data)

    st.subheader("❓ Ajuda rápida")
    with st.expander("📸 Como postar um vídeo no Instagram"):
        st.markdown(
            "1. Abra **📤 Vídeo avulso** (ou **🎓 Aulas técnicas**) e encontre o vídeo.\n"
            "2. Abra a parte **📸 Instagram (Reels)** do vídeo.\n"
            "3. Se tiver a versão **em pé** (9:16), anexe ali; sem ela, vai o mesmo vídeo do YouTube.\n"
            "4. Confira a **legenda** (com as hashtags) e clique em **Salvar para o Instagram**.\n"
            "5. Clique em **Postar no Instagram**, marque que assistiu e confirme.\n\n"
            "O Instagram **não tem modo privado**: o Reels aparece na hora para todo mundo. "
            "O sistema nunca posta o mesmo vídeo duas vezes.")
    if data.settings.cloud.provider != "none":
        with st.expander("☁️ Onde ficam guardados os vídeos"):
            st.markdown(
                "Os vídeos ficam **na nuvem** (Azure), não neste computador.\n\n"
                "- Enquanto uma tarefa trabalha, o vídeo existe aqui. Quando ela termina, ele vai para a nuvem e "
                "**sai do computador sozinho**.\n"
                "- Para assistir, é só abrir o vídeo no aplicativo: ele toca **direto da nuvem**.\n"
                "- Para enviar ao YouTube ou postar no Instagram, o aplicativo traz o vídeo, envia e tira de novo.\n"
                "- Cada vídeo mostra **☁️ Guardado na nuvem**. Em **☁️ Acervo de vídeos na nuvem**, aqui nesta "
                "página, aparece se sobrou algum arquivo no computador.\n\n"
                "Se o acesso à nuvem falhar, o vídeo **fica no computador** até dar certo — nada se perde. "
                "Avise quem cuida da instalação.")
    with st.expander("Como criar e publicar uma história", expanded=True):
        st.markdown(
            "1. **Planilha:** adicione uma linha nova com número, ideia, tema, idades, duração (1 a 30 min), "
            "protagonista, cenário e mensagem. Deixe `publication_status` como **PENDING**.\n"
            "2. **Aplicativo:** clique em **🔄 Atualizar** e depois em **Produzir vídeo** (6 min de história ≈ 15 min de produção).\n"
            "3. **Revisar:** quando aparecer “Pronta para você assistir”, assista ao vídeo inteiro.\n"
            "4. **Enviar:** clique em **Aprovar e enviar ao YouTube** (vai como privado).\n"
            "5. **Publicar:** confira no YouTube e clique em **Publicar para todos**.")
    doc = data.settings.documentary
    if doc.enabled:
        with st.expander("🎓 Como criar e publicar um documentário", expanded=not _kids(data)):
            st.markdown(
                f"Documentários **não são vídeos infantis**: vão para o YouTube como vídeo normal, com "
                f"comentários e recomendações, e têm narrador adulto.\n\n"
                f"**Mais rápido, sem planilha:** com 🎓 **Documentários** escolhido, abra **📝 Novo documentário a "
                f"partir de um texto** e cole o roteiro (ou salve um arquivo .md na pasta `{doc.markdown_folder}`).\n\n"
                f"1. **Escolha** 🎓 **Documentários** no topo da barra lateral.\n"
                f"2. **Planilha:** na aba **{doc.worksheet}**, adicione uma linha. O número (`story_id`) não pode "
                f"repetir nenhum outro, nem da aba de histórias. Use algo como **DOC002**.\n"
                f"3. Preencha como numa história (ideia, tema, duração, cenário) e também as colunas roxas:\n"
                f"   - **audience** — para quem é (ex.: família, a partir de 9 anos);\n"
                f"   - **hook** — a primeira imagem ou frase, que prende nos primeiros segundos;\n"
                f"   - **narrative_structure** — os capítulos, em ordem;\n"
                f"   - **key_facts** — os fatos certos que o roteiro deve usar, e uma lista **EVITAR** com o "
                f"que não pode aparecer. É a coluna mais importante: sem ela o roteiro não tem fonte;\n"
                f"   - **visual_direction** — como as imagens devem parecer.\n"
                f"   Em **protagonist**, coloque o fio condutor que aparece o vídeo todo (ex.: a cadela Nina); em "
                f"**moral**, a grande ideia final.\n"
                f"4. Depois é igual: **🔄 Atualizar**, **Produzir vídeo**, assistir, **Aprovar e enviar**.")
    with st.expander("O que significa cada aviso"):
        explanations = services.ERROR_EXPLANATIONS if _kids(data) else {
            **services.ERROR_EXPLANATIONS, **services.DOCUMENTARY_ERROR_EXPLANATIONS}
        for code, text in explanations.items():
            st.markdown(f"**{code}** — {text}")
    with st.expander("Dicas para a planilha"):
        st.markdown(
            "- Uma **única protagonista** por história; os outros personagens vão em *supporting_characters*.\n"
            "- **Voz**: deixe vazio para usar a voz padrão configurada.\n"
            "- **Estilo visual**: vazio usa o 3D de livro infantil; também existe `watercolor_picture_book` e "
            "`cozy_papercraft`. Não cite marcas nem estúdios.\n"
            "- **Música** (criada por IA na ElevenLabs, uma vez por clima e reaproveitada): `calm`, `bedtime`, "
            "`gentle`, `soft`, `dreamy`, `magical`, `wonder`, `space`, `happy`, `playful`, `cheerful`, "
            "`adventure` ou `sports`.\n"
            "- Não reutilize o número de uma história já publicada.")
        if doc.enabled:
            st.markdown(
                "**Nos documentários:**\n"
                "- **Voz**: deixe vazio para usar a mesma voz das histórias (a voz padrão configurada).\n"
                "- **Estilo visual**: vazio usa `documentary_natural_history` (pintura realista de história natural); "
                "para oceano, clima e tempo use `documentary_cinematic_earth` (pintura cinematográfica épica).\n"
                "- **Música**: `documentary`, `discovery`, `nature`, `epic`, `mysterious` ou `awe` — ou descreva "
                "com suas palavras.")
    st.caption(f"Planilha em uso: {data.settings.paths.input}")


def _instagram_connect(data: ui.AppData) -> None:
    """Paste the access token once; the app keeps the Page token of the configured profile and nothing else."""
    from kids_story_factory import instagram_auth

    settings = data.settings
    token = instagram_auth.load_token(settings)
    title = "📸 Conectar o Instagram" + (f" — conectado a @{token.username}" if token else "")
    with st.expander(title, expanded=False):
        st.markdown(
            (f"O aplicativo publica **somente** no perfil **@{settings.instagram.username}**. "
             if settings.instagram.username else
             "O aplicativo publica no perfil do token conectado (para travar em um perfil, preencha "
             "`instagram.username` em config/settings.yaml). ")
            + "O perfil precisa ser "
            "**profissional** e estar ligado a uma **Página do Facebook**.\n\n"
            "1. Entre em **developers.facebook.com** com a conta que administra a Página e abra o seu aplicativo "
            "(ou crie um, do tipo *Empresa*).\n"
            "2. Abra o **Explorador da Graph API**, escolha o aplicativo e peça um **token de usuário** com as "
            "permissões `instagram_basic`, `instagram_content_publish`, `pages_show_list` e "
            "`pages_read_engagement`.\n"
            "3. Na janela que abrir, marque a **Página** e o **perfil do Instagram**.\n"
            "4. Copie o token e cole abaixo. Com o **ID** e a **chave secreta** do aplicativo (Configurações → "
            "Básico) o acesso passa a **não vencer**; sem eles, vence em cerca de uma hora.\n\n"
            "O passo a passo completo está em `docs/instagram.md`.")
        with st.form("instagram-connect", clear_on_submit=True, border=False):
            pasted = st.text_input("Token de acesso", type="password")
            left, right = st.columns(2)
            app_id = left.text_input("ID do aplicativo (opcional)", value=settings.secrets.instagram_app_id or "")
            app_secret = right.text_input("Chave secreta do aplicativo (opcional)", type="password")
            submitted = st.form_submit_button("🔗 Conectar", type="primary", width="stretch")
        if submitted:
            try:
                saved = instagram_auth.connect(settings, pasted, app_id=app_id or None, app_secret=app_secret or None)
            except instagram_auth.InstagramAuthError as exc:
                st.error(str(exc))
            else:
                _checks.clear()
                days = saved.days_left()
                validity = "O acesso não vence." if days is None else f"O acesso vale por {days:.1f} dias."
                st.success(f"Conectado ao perfil @{saved.username} (Página {saved.page_name}). {validity}")
        if token is not None and st.button("Desconectar o Instagram", key="instagram-forget"):
            instagram_auth.forget_token(settings)
            _checks.clear()
            st.rerun()
