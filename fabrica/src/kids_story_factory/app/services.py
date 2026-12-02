"""App data layer: combines spreadsheet rows, manifests, jobs and quotas into plain-language story views.

No Streamlit imports here, so everything is unit-testable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kids_story_factory.app.jobs import Job, JobStore
from kids_story_factory.config import Settings
from kids_story_factory.database import Database
from kids_story_factory.models import ContentType, Manifest, StoryInput, StoryStatus
from kids_story_factory.pipeline import stages
from kids_story_factory.pipeline.checkpoints import ManifestStore
from kids_story_factory.spreadsheet.validator import RowValidation, SheetValidation

S = StoryStatus

PRODUCTION_STEPS: list[tuple[StoryStatus, str]] = [
    (S.VALIDATED, "Conferindo a planilha"),
    (S.SCRIPT_GENERATED, "Escrevendo o roteiro"),
    (S.SCRIPT_APPROVED, "Verificando segurança infantil"),
    (S.VISUAL_BIBLE_CREATED, "Criando os personagens"),
    (S.AUDIO_GENERATED, "Gravando a narração"),
    (S.IMAGES_GENERATED, "Desenhando as cenas"),
    (S.VIDEO_RENDERED, "Montando o vídeo"),
    (S.THUMBNAIL_GENERATED, "Criando a capa"),
    (S.QUALITY_CHECKED, "Conferindo a qualidade"),
]
UPLOAD_STEPS: list[tuple[StoryStatus, str]] = [
    (S.READY_TO_UPLOAD, "Aprovado"),
    (S.UPLOADED, "Enviando o vídeo ao YouTube"),
    (S.PUBLISHED, "YouTube processando o vídeo"),
]

QUALITY_LABELS = {
    "content_safety": "Conteúdo seguro para crianças",
    "script_safety": "Roteiro seguro para crianças",
    "script_validation": "Roteiro bem estruturado",
    "audio_validation": "Narração com a duração certa",
    "narration_transcript": "Conferência da fala",
    "image_validation": "Ilustrações em Full HD",
    "visual_consistency": "Personagens iguais em todas as cenas",
    "video_validation": "Vídeo Full HD que toca até o fim",
    "metadata_validation": "Título e descrição do YouTube",
    "thumbnail_validation": "Capa (thumbnail) legível",
    "originality": "História original",
    "budget": "Dentro do orçamento",
    "final_quality_gate": "Aprovação geral de qualidade",
}

# Documentary wording, only where the kids wording above would be wrong for a documentary.
# The kids texts are not touched: the operator keeps reading exactly what they always read for kids stories.
DOCUMENTARY_STEP_LABELS: dict[StoryStatus, str] = {
    S.SCRIPT_APPROVED: "Conferindo o conteúdo",
    S.VISUAL_BIBLE_CREATED: "Definindo o visual",
}
DOCUMENTARY_QUALITY_LABELS = {
    "content_safety": "Conteúdo adequado ao público",
    "script_safety": "Roteiro adequado ao público",
    "visual_consistency": "Personagens e animais iguais em todas as cenas",
    "originality": "Roteiro original",
}


def production_steps(content_type: ContentType = ContentType.KIDS) -> list[tuple[StoryStatus, str]]:
    if content_type is ContentType.KIDS:
        return PRODUCTION_STEPS
    return [(status, DOCUMENTARY_STEP_LABELS.get(status, label)) for status, label in PRODUCTION_STEPS]


def quality_label(check_type: str, content_type: ContentType = ContentType.KIDS) -> str:
    if content_type is not ContentType.KIDS and check_type in DOCUMENTARY_QUALITY_LABELS:
        return DOCUMENTARY_QUALITY_LABELS[check_type]
    return QUALITY_LABELS.get(check_type, check_type)


@dataclass(frozen=True)
class Friendly:
    key: str
    label: str
    emoji: str
    color: str  # blue | green | orange | red | violet | gray
    explanation: str = ""


@dataclass(frozen=True)
class Action:
    key: str  # job action, or "review" / "open_sheet" / "open_youtube" / "progress"
    label: str
    primary: bool = False
    disabled_reason: str = ""
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class StoryView:
    story_id: str
    title: str
    row: RowValidation | None
    story: StoryInput | None
    manifest: Manifest | None
    job: Job | None
    friendly: Friendly
    actions: list[Action]
    progress: float = 0.0
    progress_label: str = ""
    content_type: ContentType = ContentType.KIDS

    @property
    def is_kids(self) -> bool:
        return self.content_type is ContentType.KIDS

    @property
    def thumbnail(self) -> Path | None:
        path = self.manifest.thumbnail.path if self.manifest else None
        return Path(path) if path and Path(path).exists() else None

    @property
    def video(self) -> Path | None:
        path = self.manifest.video.path if self.manifest else None
        return Path(path) if path and Path(path).exists() else None

    @property
    def cost(self) -> float:
        return self.manifest.cost.total_usd if self.manifest else 0.0

    @property
    def youtube_url(self) -> str | None:
        return self.manifest.youtube.url if self.manifest and self.manifest.youtube.video_id else None

    @property
    def duration_label(self) -> str:
        if self.manifest and self.manifest.video.duration_seconds:
            return format_duration(self.manifest.video.duration_seconds)
        if self.story:
            return f"{self.story.duration_minutes:g} min (pedido)"
        return ""


def estimated_production_minutes(story_minutes: float | None, motion_graphics: bool = True) -> int:
    """Measured: ~6 min story ≈ 14 min of production with the ffmpeg render (script, voice, images, 1080p render,
    quality). The HyperFrames render (motion graphics, default since 2026-09-25) adds ~3.5 min per video minute."""
    minutes = story_minutes or 6
    return max(4, round(3 + 1.9 * minutes + (3.5 * minutes if motion_graphics else 0)))


def format_duration(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes} min {secs:02d} s"


# ---------------------------------------------------------------------------------- plain-language explanations

ERROR_EXPLANATIONS = {
    "SAFETY_BLOCKED": ("O roteiro foi barrado pela verificação de segurança infantil. Nada de voz ou imagem foi gasto. "
                       "Clique em “Gerar outro roteiro”. Se acontecer de novo, ajuste o tema ou os personagens na planilha."),
    "ORIGINALITY_BLOCKED": ("A história ficou parecida demais com outra já feita. Mude o tema, a moral ou os personagens "
                            "na planilha e gere outro roteiro."),
    "BUDGET_EXCEEDED": ("A história ia custar mais que o limite de segurança, então o sistema parou antes de gastar. "
                        "Diminua a duração na planilha ou peça a quem cuida da instalação para aumentar o limite."),
    "DURATION_OUT_OF_RANGE": ("A narração ficou muito mais curta ou mais longa que a duração pedida. "
                              "Clique em “Continuar produção”; se parar de novo, fale com quem cuida da instalação."),
    "QUALITY_GATE_FAILED": "O vídeo não passou na conferência de qualidade. Veja os itens em vermelho e clique em continuar.",
    "YOUTUBE_QUOTA_EXCEEDED": "O YouTube limita os envios por dia. Espere até amanhã e clique em “Tentar enviar de novo”.",
    "YOUTUBE_PROCESSING_FAILED": "O YouTube não conseguiu processar o vídeo. Fale com quem cuida da instalação.",
    "UPLOAD_UNCERTAIN": ("Um envio foi interrompido e não dá para saber se chegou ao YouTube. "
                         "Confira no YouTube Studio e fale com quem cuida da instalação antes de enviar de novo."),
    "VALIDATION_ERROR": "O sistema não conseguiu escrever um roteiro válido. Clique em “Gerar outro roteiro”.",
    "INTERNAL_ERROR": "Aconteceu um erro técnico na montagem. Clique em “Continuar produção”; se repetir, fale com quem cuida da instalação.",
    "PROVIDER_ERROR": "Um serviço externo (voz, imagens ou YouTube) não respondeu. Clique para continuar daqui a pouco.",
}
DOCUMENTARY_ERROR_EXPLANATIONS = {
    "SAFETY_BLOCKED": ("O roteiro foi barrado pela verificação de conteúdo (cenas violentas demais, informação "
                       "duvidosa ou linguagem imprópria). Nada de voz ou imagem foi gasto. Clique em “Gerar outro "
                       "roteiro”. Se acontecer de novo, revise os fatos e o tema na planilha."),
    "ORIGINALITY_BLOCKED": ("O documentário ficou parecido demais com outro já feito. Mude o tema, o gancho ou a "
                            "estrutura na planilha e gere outro roteiro."),
    "BUDGET_EXCEEDED": ("O documentário ia custar mais que o limite de segurança, então o sistema parou antes de "
                        "gastar. Diminua a duração na planilha ou peça a quem cuida da instalação para aumentar o limite."),
}

SHEET_ERROR_TRANSLATIONS: list[tuple[str, str]] = [
    (r"duration_minutes must be between ([\d.]+) and ([\d.]+)", r"a duração precisa ficar entre \1 e \2 minutos"),
    (r"duration_minutes must be a number", "a duração precisa ser um número (ex.: 6)"),
    (r"(\w+) is required", r"a coluna “\1” está vazia"),
    (r"age_min must be <= age_max", "a idade mínima está maior que a máxima"),
    # Exactly the kids message: "between 0 and 12.*" would also swallow a documentary's "between 0 and 120"
    (r"age_min/age_max must be between 0 and 12 \(children's content\)", "as idades precisam ficar entre 0 e 12 anos"),
    (r"(\w+) must be an integer", r"“\1” precisa ser um número inteiro"),
    (r"duplicate story_id.*", "este story_id já existe em outra linha"),
    (r"story_id is empty", "falta o story_id (ex.: 004)"),
    (r"story_id must contain.*", "o story_id só pode ter letras, números, - ou _"),
    (r"language '.*' must look like.*", "o idioma precisa ser algo como pt-BR"),
    (r"publication_status must be one of.*", "publication_status deve ser PENDING, PRIVATE, PUBLISHED ou SKIP"),
    (r"scheduled_at must be an ISO datetime.*", "a data de agendamento está num formato inválido"),
    (r"voice_id is empty.*", "falta a voz (deixe vazio para usar a voz padrão, ou fale com quem cuida da instalação)"),
    # Documentaries and the two-tab spreadsheet
    (r"age_min/age_max must be between (\d+) and (\d+)", r"as idades precisam ficar entre \1 e \2 anos"),
    (r"story_id '(.+)' is already used on row (\d+) of (.+?);.*",
     r"o story_id “\1” já é usado na linha \2 da aba \3 (cada vídeo precisa de um número só dele, nas duas abas)"),
    (r"content_type '(.+)' does not match this tab.*",
     r"a coluna content_type diz “\1”, mas a linha está na aba de documentários (use DOCUMENTARY ou deixe vazia)"),
]


def translate_sheet_message(message: str) -> str:
    for pattern, replacement in SHEET_ERROR_TRANSLATIONS:
        if re.search(pattern, message):
            return re.sub(pattern, replacement, message)
    return message


def explain_error(manifest: Manifest) -> str:
    code = manifest.error_code or ""
    message = (manifest.error_message or "").lower()
    if "character" in message and ("quota" in message or "limit" in message) or "quota_exceeded" in message:
        return ("Acabaram os caracteres de voz da ElevenLabs deste mês. Espere a renovação (veja em Custos e limites) "
                "ou peça a quem cuida da instalação para aumentar o plano.")
    if "401" in message and "elevenlabs" in message:
        return "A ElevenLabs recusou a chave de acesso. Fale com quem cuida da instalação."
    if manifest.content_type is not ContentType.KIDS and code in DOCUMENTARY_ERROR_EXPLANATIONS:
        return DOCUMENTARY_ERROR_EXPLANATIONS[code]
    return ERROR_EXPLANATIONS.get(code, "Algo parou nesta história. Clique para continuar; se repetir, fale com quem cuida da instalação.")


# ---------------------------------------------------------------------------------- status & actions


def production_progress(manifest: Manifest | None) -> tuple[float, str]:
    steps = production_steps(manifest.content_type if manifest else ContentType.KIDS)
    if manifest is None:
        return 0.0, steps[0][1]
    base = stages.resume_point(manifest)
    done = sum(1 for status, _ in steps if stages.reached(base, status))
    if done >= len(steps):
        return 1.0, "Pronto"
    return done / len(steps), steps[done][1]


def production_checklist(manifest: Manifest | None, running: bool) -> list[tuple[str, str]]:
    """[(icon, label)] for every production step: ✅ done, ⏳ in progress (when running), ⬜ to do."""
    base = stages.resume_point(manifest) if manifest else S.PENDING
    items, current_marked = [], False
    for status, label in production_steps(manifest.content_type if manifest else ContentType.KIDS):
        if manifest is not None and stages.reached(base, status):
            items.append(("✅", label))
        elif running and not current_marked:
            items.append(("⏳", label + "…"))
            current_marked = True
        else:
            items.append(("⬜", label))
    return items


def friendly_status(row: RowValidation | None, manifest: Manifest | None, job: Job | None) -> Friendly:
    if job is not None and job.active:
        queued = job.status == "queued"
        return Friendly("working", "Na fila" if queued else job.running_label, "⏳" if queued else "⚙️", "blue",
                        "Aguardando a tarefa anterior terminar." if queued else "Pode fechar esta página, o trabalho continua.")
    if manifest is None:
        if row is not None and not row.ok:
            return Friendly("invalid", "Planilha precisa de ajuste", "📝", "orange",
                            "; ".join(translate_sheet_message(e) for e in row.errors))
        if row is not None and row.story and row.story.publication_status.upper() == "SKIP":
            return Friendly("skip", "Ignorada (SKIP)", "⏭️", "gray")
        return Friendly("new", "Nova, pronta para produzir", "✨", "violet")
    status = manifest.status
    if status in stages.ERROR_STATES:
        return Friendly("attention", "Precisa de atenção", "⚠️", "red", explain_error(manifest))
    if status is S.PUBLISHED:
        if manifest.youtube.privacy_status == "public":
            return Friendly("public", "Publicada para todos", "✅", "green")
        return Friendly("private", "No YouTube (privado)", "🔒", "orange",
                        "O vídeo está no YouTube, mas só você vê. Confira e clique em “Publicar para todos”.")
    if status in (S.UPLOADING, S.UPLOADED, S.YOUTUBE_PROCESSING):
        return Friendly("uploading", "Envio ao YouTube incompleto", "📤", "orange",
                        "O envio parou no meio. Clique em “Tentar enviar de novo”; o sistema evita vídeo duplicado.")
    if status is S.READY_TO_UPLOAD:
        return Friendly("approved", "Aprovada, falta enviar", "👍", "blue")
    if status is S.QUALITY_CHECKED:
        if manifest.approval.approved:
            return Friendly("approved", "Aprovada, falta enviar", "👍", "blue")
        return Friendly("review", "Pronta para você assistir e aprovar", "👀", "violet")
    return Friendly("interrupted", "Produção parada no meio", "⏸️", "orange",
                    "Clique em “Continuar produção”. O que já foi feito é reaproveitado, sem gastar de novo.")


def available_actions(friendly: Friendly, manifest: Manifest | None, settings: Settings,
                      quota_problem: str = "") -> list[Action]:
    key = friendly.key
    if key == "working":
        return [Action("progress", "Ver andamento", primary=True)]
    if key == "invalid":
        return [Action("open_sheet", "Abrir a planilha para corrigir", primary=True)]
    if key == "new":
        return [Action("produce", "Produzir vídeo", primary=True, disabled_reason=quota_problem)]
    if key == "interrupted":
        return [Action("retry", "Continuar produção", primary=True, disabled_reason=quota_problem)]
    if key == "review":
        return [Action("review", "Assistir e aprovar", primary=True)]
    if key == "approved":
        return [Action("approve_upload", "Enviar ao YouTube", primary=True,
                       options={"privacy": settings.app.default_upload_privacy})]
    if key == "uploading":
        return [Action("upload_again", "Tentar enviar de novo", primary=True)]
    if key == "private":
        return [Action("review", "Conferir e publicar", primary=True), Action("open_youtube", "Ver no YouTube")]
    if key == "public":
        return [Action("open_youtube", "Ver no YouTube", primary=True), Action("review", "Detalhes")]
    if key == "attention" and manifest is not None:
        code = manifest.error_code or ""
        if code in ("SAFETY_BLOCKED", "ORIGINALITY_BLOCKED", "VALIDATION_ERROR"):
            return [Action("regenerate_script", "Gerar outro roteiro", primary=True, disabled_reason=quota_problem),
                    Action("open_sheet", "Abrir a planilha")]
        if code in ("YOUTUBE_QUOTA_EXCEEDED", "UPLOAD_UNCERTAIN") or stages.reached(
                stages.resume_point(manifest), S.READY_TO_UPLOAD):
            return [Action("upload_again", "Tentar enviar de novo", primary=True), Action("review", "Detalhes")]
        if code == "BUDGET_EXCEEDED":
            return [Action("open_sheet", "Abrir a planilha", primary=True), Action("retry", "Tentar de novo")]
        return [Action("retry", "Continuar produção", primary=True, disabled_reason=quota_problem),
                Action("review", "Detalhes")]
    return [Action("review", "Detalhes", primary=True)]


# ---------------------------------------------------------------------------------- assembling views


def build_story_views(settings: Settings, validation: SheetValidation | None, store: ManifestStore,
                      jobs: list[Job], quota_remaining: int | None = None,
                      estimate_chars: dict[str, int] | None = None) -> list[StoryView]:
    latest_job: dict[str, Job] = {}
    for job in sorted(jobs, key=lambda j: j.created_at):
        if job.story_id:
            latest_job[job.story_id] = job
    rows = {r.story_id: r for r in (validation.rows if validation else []) if r.story_id}
    ids = list(rows)
    ids += [i for i in store.list_ids() if i not in rows]
    return [_story_view(settings, story_id, rows.get(story_id), store.load(story_id), latest_job.get(story_id),
                        quota_remaining, (estimate_chars or {}).get(story_id, 0)) for story_id in ids]


def _content_type(row: RowValidation | None, manifest: Manifest | None) -> ContentType:
    """The tab a row lives in decides its type; a story that left the sheet keeps what it was produced as."""
    if row is not None:
        return row.content_type
    return manifest.content_type if manifest else ContentType.KIDS


def _view_title(story_id: str, row: RowValidation | None, manifest: Manifest | None, story: StoryInput | None,
                kind: ContentType) -> str:
    raw_title = str(row.values.get("title_seed") or "").strip() if row is not None else ""
    fallback = f"{'História' if kind is ContentType.KIDS else 'Documentário'} {story_id}"
    return (manifest.title if manifest else "") or (story.title_seed if story else "") or raw_title or fallback


def _quota_problem(settings: Settings, quota_remaining: int | None, needed: int, kind: ContentType) -> str:
    if quota_remaining is None or not needed or quota_remaining >= needed * settings.app.quota_safety_margin:
        return ""
    noun = "esta história" if kind is ContentType.KIDS else "este documentário"
    return (f"Faltam caracteres de voz: restam {quota_remaining}, {noun} precisa de ~{needed}. "
            "Espere a renovação da ElevenLabs.")


def _story_view(settings: Settings, story_id: str, row: RowValidation | None, manifest: Manifest | None,
                job: Job | None, quota_remaining: int | None, needed: int) -> StoryView:
    friendly = friendly_status(row, manifest, job if job and job.active else None)
    kind = _content_type(row, manifest)
    story = row.story if row and row.ok else (StoryInput.model_validate(manifest.input) if manifest else None)
    progress, progress_label = production_progress(manifest)
    actions = available_actions(friendly, manifest, settings, _quota_problem(settings, quota_remaining, needed, kind))
    return StoryView(story_id=story_id, title=_view_title(story_id, row, manifest, story, kind), row=row, story=story,
                     manifest=manifest, job=job, friendly=friendly, actions=actions, progress=progress,
                     progress_label=progress_label, content_type=kind)


def review_page_actions(view: StoryView, settings: Settings) -> list[Action]:
    """On the review page the decision itself is the main button (the cards only navigate here)."""
    key = view.friendly.key
    if key == "review":
        return [Action("approve_upload", "✅ Aprovar e enviar ao YouTube", primary=True,
                       options={"privacy": settings.app.default_upload_privacy})]
    if key == "private":
        return [Action("publish", "🌍 Publicar para todos", primary=True), Action("open_youtube", "Ver no YouTube")]
    return [a for a in view.actions if a.key != "review"]


GROUPS = {
    "review": "Para você assistir e aprovar",
    "private": "No YouTube, esperando publicar",
    "approved": "Aprovadas, falta enviar",
    "attention": "Precisam de atenção",
    "uploading": "Envio incompleto",
    "interrupted": "Produção parada",
    "new": "Novas na planilha",
    "invalid": "Linhas da planilha para corrigir",
    "working": "Em produção agora",
    "public": "Publicadas",
    "skip": "Ignoradas",
}
TODO_ORDER = ["review", "private", "approved", "attention", "uploading", "interrupted", "invalid", "new"]


def group_counts(views: list[StoryView]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for view in views:
        counts[view.friendly.key] = counts.get(view.friendly.key, 0) + 1
    return counts


def review_notes(manifest: Manifest) -> list[dict[str, str]]:
    """What the content reviewer flagged without blocking (e.g. a claim stated more firmly than the science
    allows): a human must read these before approving a documentary. Deduplicated across the checks."""
    # The bare "unsafe" verdict carries no excerpt: its substance is in the reviewer's other findings
    findings = [f for check in manifest.quality.checks if check.check_type in ("script_safety", "content_safety")
                for f in (check.details or {}).get("findings", [])
                if f.get("layer") == "llm_review" and f.get("severity") == "review" and f.get("category") != "unsafe"]
    notes: dict[str, dict[str, str]] = {}
    for finding in findings:
        key = str(finding.get("source") or finding.get("detail") or "")
        if key:
            notes.setdefault(key, {"excerpt": str(finding.get("source") or ""),
                                   "explanation": str(finding.get("detail") or ""),
                                   "category": str(finding.get("category") or "")})
    return list(notes.values())


def quality_items(manifest: Manifest) -> list[dict[str, Any]]:
    items = []
    for check in manifest.quality.checks:
        if check.check_type == "script_safety":
            continue
        icon = {"PASS": "✅", "WARN": "🟡", "FAIL": "❌", "SKIP": "⚪"}.get(check.status, "•")
        details = check.details or {}
        notes = [str(x) for x in (details.get("errors") or []) + (details.get("warnings") or [])][:3]
        items.append({"icon": icon, "label": quality_label(check.check_type, manifest.content_type),
                      "status": check.status, "notes": notes})
    return items


# ---------------------------------------------------------------------------------- costs & YouTube usage


def youtube_uploads_today(db: Database) -> int:
    """API uploads started since the last quota reset (midnight Pacific ≈ 07:00/08:00 UTC)."""
    now = datetime.now(UTC)
    reset = now.replace(hour=7, minute=0, second=0, microsecond=0)
    if now < reset:
        reset -= timedelta(days=1)
    rows = db._query("SELECT started_at FROM youtube_uploads WHERE marker != 'manual'")
    return sum(1 for r in rows if r["started_at"] and r["started_at"] >= reset.strftime("%Y-%m-%dT%H:%M:%SZ"))


def cost_by_story(db: Database, content_type: ContentType | None = None) -> list[dict[str, Any]]:
    """Cost per story, optionally of one content type only."""
    if content_type is None:
        return db._query("""SELECT s.story_id, s.title, s.status, s.estimated_cost AS cost_usd, s.youtube_url
                            FROM stories s ORDER BY s.story_id""")
    return db._query("""SELECT s.story_id, s.title, s.status, s.estimated_cost AS cost_usd, s.youtube_url
                        FROM stories s WHERE s.content_type = ? ORDER BY s.story_id""", (content_type.value,))


def month_cost(db: Database) -> float:
    start = datetime.now(UTC).strftime("%Y-%m-01T00:00:00Z")
    rows = db._query("SELECT COALESCE(SUM(cost_usd), 0) AS total FROM api_usage WHERE created_at >= ?", (start,))
    return float(rows[0]["total"])


def jobs_store(settings: Settings) -> JobStore:
    return JobStore(settings)


def youtube_live_info(settings: Settings, video_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Live privacy / processing / public stats for our videos (1 quota unit per 50 ids). Empty on any failure."""
    ids = [v for v in video_ids if v]
    if not ids or settings.providers.youtube != "youtube":
        return {}
    try:
        from googleapiclient.discovery import build

        from kids_story_factory.youtube.auth import load_credentials

        service = build("youtube", "v3", credentials=load_credentials(settings), cache_discovery=False)
        info: dict[str, dict[str, Any]] = {}
        for start in range(0, len(ids), 50):
            response = service.videos().list(part="status,statistics,processingDetails,snippet",
                                             id=",".join(ids[start:start + 50])).execute()
            for item in response.get("items", []):
                stats = item.get("statistics", {})
                info[item["id"]] = {
                    "privacy": item.get("status", {}).get("privacyStatus"),
                    "processing": item.get("processingDetails", {}).get("processingStatus"),
                    "title": item.get("snippet", {}).get("title"),
                    "views": int(stats.get("viewCount", 0) or 0),
                    "likes": int(stats.get("likeCount", 0) or 0),
                    "made_for_kids": item.get("status", {}).get("madeForKids"),
                }
        return info
    except Exception:  # noqa: BLE001 - live stats are optional
        return {}


def reconcile_youtube_state(settings: Settings, store: ManifestStore, db: Database,
                            live: dict[str, dict[str, Any]] | None = None) -> list[str]:
    """Bring manifests/DB in line with YouTube (e.g. a video published by hand in YouTube Studio).

    Returns the story ids that changed; the caller refreshes the spreadsheet for them.
    """
    manifests = [m for m in (store.load(i) for i in store.list_ids()) if m and m.youtube.video_id]
    if not manifests:
        return []
    live = live if live is not None else youtube_live_info(settings, [m.youtube.video_id or "" for m in manifests])
    changed = []
    for manifest in manifests:
        info = live.get(manifest.youtube.video_id or "")
        if not info or not info.get("privacy"):
            continue
        updates = {}
        if info["privacy"] != manifest.youtube.privacy_status:
            updates["privacy_status"] = info["privacy"]
        if info.get("processing") and info["processing"] != manifest.youtube.processing_status:
            updates["processing_status"] = info["processing"]
        if not updates:
            continue
        for key, value in updates.items():
            setattr(manifest.youtube, key, value)
        manifest.youtube.last_checked_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        store.save(manifest)
        db.upsert_upload(manifest.story_id, **updates)
        changed.append(manifest.story_id)
    return changed


def connection_checks(settings: Settings) -> list[dict[str, Any]]:
    """Plain-language health of every external dependency (read-only, free calls)."""
    import requests

    results: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, fix: str = "", fix_action: str = "") -> None:
        results.append({"name": name, "ok": ok, "detail": detail, "fix": fix, "fix_action": fix_action})

    key = settings.secrets.openai_api_key
    if key is None:
        add("OpenAI (roteiros e imagens)", False, "Chave não configurada.", "Fale com quem cuida da instalação.")
    else:
        try:
            response = requests.get("https://api.openai.com/v1/models", timeout=15,
                                    headers={"Authorization": f"Bearer {key.get_secret_value()}"})
            models = {m["id"] for m in response.json().get("data", [])} if response.status_code == 200 else set()
            wanted = {settings.openai.text_model, settings.openai.image_model, settings.openai.edit_model}
            missing = sorted(wanted - models)
            if response.status_code != 200:
                add("OpenAI (roteiros e imagens)", False, f"A OpenAI recusou o acesso (HTTP {response.status_code}).",
                    "Fale com quem cuida da instalação.")
            elif missing:
                add("OpenAI (roteiros e imagens)", False, f"Modelos indisponíveis: {', '.join(missing)}.", "Fale com quem cuida da instalação.")
            else:
                add("OpenAI (roteiros e imagens)", True, "Conectado; modelos de texto e imagem disponíveis.")
        except requests.RequestException:
            add("OpenAI (roteiros e imagens)", False, "Sem conexão com a internet ou com a OpenAI.", "Verifique a internet.")

    from kids_story_factory.estimates import elevenlabs_quota

    quota = elevenlabs_quota(settings)
    if quota is None:
        add("ElevenLabs (voz)", False, "Não foi possível consultar a voz.", "Verifique a internet ou fale com quem cuida da instalação.")
    else:
        resets = quota["resets_at"].strftime("%d/%m/%Y") if quota.get("resets_at") else "?"
        add("ElevenLabs (voz)", quota["remaining"] > 0,
            f"Restam {quota['remaining']} de {quota['limit']} caracteres (renova em {resets}).",
            "" if quota["remaining"] > 0 else "Espere a renovação ou fale com quem cuida da instalação.")

    try:
        from googleapiclient.discovery import build

        from kids_story_factory.youtube.auth import load_credentials

        service = build("youtube", "v3", credentials=load_credentials(settings), cache_discovery=False)
        channel = service.channels().list(part="snippet", mine=True).execute().get("items", [])
        add("YouTube (envio dos vídeos)", bool(channel),
            f"Conectado ao canal “{channel[0]['snippet']['title']}”." if channel else "Nenhum canal nesta conta.",
            "" if channel else "Reconecte com a conta do canal.", "" if channel else "youtube_auth")
    except Exception:  # noqa: BLE001
        add("YouTube (envio dos vídeos)", False, "Login do YouTube ausente ou expirado.",
            "Clique em reconectar e faça login com a conta do canal.", "youtube_auth")

    from kids_story_factory.instagram_auth import load_token

    instagram = "Instagram (Reels)"
    token = load_token(settings)
    if token is None:
        who = f"O perfil @{settings.instagram.username}" if settings.instagram.username else "O perfil do Instagram"
        add(instagram, False, f"{who} ainda não está conectado.",
            "Abra “Conectar o Instagram” logo abaixo e cole o token de acesso.")
    else:
        try:
            from kids_story_factory.providers.factory import ProviderRegistry

            account = ProviderRegistry(settings).instagram.account()
            days = token.days_left()
            if days is None:
                add(instagram, True, f"Conectado ao perfil @{account['username']}. O acesso não expira.")
            elif days > settings.instagram.token_warning_days:
                add(instagram, True, f"Conectado ao perfil @{account['username']}. O acesso vale por mais {days:.0f} dias.")
            else:
                add(instagram, True, f"Conectado ao perfil @{account['username']}, mas o acesso vence em {max(days, 0):.0f} dias.",
                    "Gere um token novo e cole em “Conectar o Instagram” antes de vencer.")
        except Exception:  # noqa: BLE001
            add(instagram, False, "O Instagram recusou o acesso (token vencido ou revogado).",
                "Gere um token novo e cole em “Conectar o Instagram” logo abaixo.")

    try:
        from kids_story_factory.spreadsheet.workbook import read_tabs

        parts = []
        for t in read_tabs(settings):
            count = (len(t.data.rows) if t.data is not None else 0) + len(t.markdown)
            parts.append(f"{count} {t.profile.label_plural.lower()}" + (f" ({len(t.markdown)} em Markdown)"
                                                                          if t.markdown else "")
                         if t.data is not None or t.markdown else f"aba '{t.profile.worksheet}' ainda não existe")
        add("Planilha de histórias", True, "Planilha lida: " + "; ".join(parts) + ".")
    except Exception as exc:  # noqa: BLE001
        needs_login = "authoriz" in str(exc).lower() or "sheets-auth" in str(exc)
        add("Planilha de histórias", False, "Não foi possível ler a planilha." + ("" if needs_login else f" ({str(exc)[:160]})"),
            "Clique em reconectar e faça login com a conta dona da planilha." if needs_login else "Fale com quem cuida da instalação.",
            "sheets_auth" if needs_login else "")

    try:
        from kids_story_factory.video.ffmpeg import resolve_tools

        resolve_tools(settings.ffmpeg_path, settings.ffprobe_path)
        add("Montagem de vídeo (FFmpeg)", True, "Instalado.")
    except Exception:  # noqa: BLE001
        add("Montagem de vídeo (FFmpeg)", False, "Programa de montagem de vídeo não encontrado.", "Fale com quem cuida da instalação.")

    ok, detail, fix = ytdlp_check()
    add("Baixar vídeos do YouTube (yt-dlp)", ok, detail, fix)

    if settings.cloud.provider != "none":
        from kids_story_factory import cloud

        ok, detail = cloud.check(settings)
        add("Acervo de vídeos na nuvem (Azure)", ok, detail, "" if ok else "Fale com quem cuida da instalação (login do Azure: `az login`).")
    return results


def cloud_status(settings: Settings, *, story_id: str | None = None, record: Any = None) -> Any:
    """What the cloud archive holds of a story or of a standalone video (None when the archive is off)."""
    if settings.cloud.provider == "none":
        return None
    from kids_story_factory import cloud

    if record is not None:
        from kids_story_factory.downloads import DownloadRecord, DownloadStore
        from kids_story_factory.standalone import StandaloneStore

        if isinstance(record, DownloadRecord):
            return cloud.status_of(settings, cloud.download_items(DownloadStore(settings), record))
        return cloud.status_of(settings, cloud.standalone_items(StandaloneStore(settings), record))
    return cloud.status_of(settings, cloud.story_items(settings, story_id or ""))


def cloud_pending(settings: Settings) -> list[str]:
    """Finished videos that are not in the cloud archive yet."""
    if settings.cloud.provider == "none":
        return []
    from kids_story_factory import cloud
    from kids_story_factory.downloads import DownloadStore
    from kids_story_factory.standalone import StandaloneStore

    store, downloads = StandaloneStore(settings), DownloadStore(settings)
    groups = [(story_id, cloud.story_items(settings, story_id)) for story_id in cloud.story_ids(settings)]
    groups += [(r.id, cloud.standalone_items(store, r)) for r in store.list()]
    groups += [(r.id, cloud.download_items(downloads, r)) for r in downloads.list()]
    return [key for key, items in groups if not cloud.status_of(settings, items).saved]


def cloud_local_videos(settings: Settings) -> list[Path]:
    """Video files of the app still on this computer (none, once everything lives in the cloud)."""
    if settings.cloud.provider == "none":
        return []
    from kids_story_factory import cloud

    return cloud.Archive(settings).local_videos()


def cloud_video_url(settings: Settings, blob: str, download_name: str = "") -> str:
    """Link the app plays a video from, straight from the cloud ('' when it cannot be made). With download_name the
    link saves the file under that name instead."""
    from kids_story_factory import cloud

    try:
        return cloud.Archive(settings).playback_url(blob, download_name)
    except cloud.CloudError:
        return ""


def download_jobs(jobs: JobStore) -> list[Job]:
    """Tasks that are saving YouTube videos right now (running or waiting)."""
    return [j for j in jobs.active_jobs() if j.action == "youtube_download"]


def last_download_failure(jobs: JobStore) -> Job | None:
    """The newest YouTube download task, when it failed (a later success hides an old failure)."""
    newest = next((j for j in jobs.list(limit=30) if j.action == "youtube_download"), None)
    return newest if newest is not None and newest.status == "failed" else None


def ytdlp_check(today: datetime | None = None) -> tuple[bool, str, str]:
    """(ok, detail, fix) for the YouTube download program. YouTube changes often and breaks old copies, so one that
    is more than 90 days old is reported."""
    import shutil
    from importlib.metadata import PackageNotFoundError, version

    try:
        installed = version("yt-dlp")
    except PackageNotFoundError:
        return False, "O programa de download do YouTube (yt-dlp) não está instalado.", "Fale com quem cuida da instalação."
    if not (shutil.which("node") or shutil.which("deno")):
        return (False, f"yt-dlp {installed} instalado, mas falta o Node.js: as qualidades altas ficam lentas ou somem.",
                "Fale com quem cuida da instalação (instalar o Node.js).")
    try:
        released = datetime.strptime(installed, "%Y.%m.%d").replace(tzinfo=UTC)
    except ValueError:
        return True, f"Instalado (versão {installed}).", ""
    age = ((today or datetime.now(UTC)) - released).days
    if age > 90:
        return (False, f"Versão {installed}, de {age} dias atrás. O YouTube muda sempre e versões velhas deixam de funcionar.",
                "Fale com quem cuida da instalação (atualizar o yt-dlp: pip install -U yt-dlp).")
    return True, f"Instalado (versão {installed}).", ""


# ------------------------------------------------------------------------------------------ standalone videos


INSTAGRAM_ACTION = "standalone_instagram"


def standalone_job(jobs: JobStore, video_id: str) -> Job | None:
    """The active YouTube task of a standalone video, or its latest one (Instagram tasks have their own status)."""
    mine = [j for j in jobs.list(limit=200) if j.story_id == video_id and j.action.startswith("standalone_")
            and not j.action.startswith(INSTAGRAM_ACTION)]
    return next((j for j in mine if j.active), mine[0] if mine else None)


def instagram_job(jobs: JobStore, video_id: str) -> Job | None:
    """The active Instagram task of a standalone video, or its latest one."""
    mine = [j for j in jobs.list(limit=200) if j.story_id == video_id and j.action.startswith(INSTAGRAM_ACTION)]
    return next((j for j in mine if j.active), mine[0] if mine else None)


def instagram_connected(settings: Settings) -> bool:
    """A token is stored (a cheap local check; the connections page asks Instagram whether it still works)."""
    if settings.providers.instagram == "mock":
        return True
    from kids_story_factory.instagram_auth import load_token

    return load_token(settings) is not None


def instagram_status(record: Any, job: Job | None, connected: bool) -> Friendly:  # record: standalone.StandaloneVideo
    if job is not None and job.active:
        queued = job.status == "queued"
        return Friendly("working", "Na fila" if queued else job.running_label, "⏳" if queued else "⚙️", "blue",
                        "Aguardando a tarefa anterior terminar." if queued
                        else "Pode fechar esta página, a postagem continua.")
    if record.instagram_media_id:
        return Friendly("published", "Publicado no Instagram", "✅", "green")
    if record.instagram_state in ("UPLOADING", "PROCESSING", "PUBLISHING"):
        return Friendly("resume", "Postagem no Instagram incompleta", "📤", "orange",
                        "A postagem parou no meio. Clique em “Tentar postar de novo”: o sistema confere com o "
                        "Instagram antes e nunca posta duas vezes.")
    # a failed task only counts while what was approved is still what would be posted
    if record.instagram_state == "FAILED" or (job is not None and job.status == "failed" and record.instagram_approved):
        return Friendly("attention", "A postagem no Instagram deu problema", "⚠️", "red",
                        "Clique em “Tentar postar de novo”. Se falhar outra vez, fale com quem cuida da instalação.")
    if not connected:
        return Friendly("disconnected", "Instagram não conectado", "🔌", "gray",
                        "Conecte o perfil em “Conexões e ajuda” para poder postar daqui.")
    return Friendly("ready", "Ainda não foi para o Instagram", "📸", "violet")


def instagram_actions(status: Friendly) -> list[Action]:
    if status.key == "working":
        return [Action("progress", "Ver o andamento")]
    if status.key == "published":
        return [Action("open_instagram", "Abrir no Instagram")]
    if status.key in ("resume", "attention"):
        return [Action("standalone_instagram_again", "Tentar postar de novo", primary=True)]
    if status.key == "ready":
        return [Action("standalone_instagram", "Postar no Instagram", primary=True)]
    return []


def standalone_status(record: Any, job: Job | None) -> Friendly:  # record: standalone.StandaloneVideo
    if job is not None and job.active:
        queued = job.status == "queued"
        return Friendly("working", "Na fila" if queued else job.running_label, "⏳" if queued else "⚙️", "blue",
                        "Aguardando a tarefa anterior terminar." if queued else "Pode fechar esta página, o envio continua.")
    if record.video_id:
        privacy = record.privacy_status or "private"
        if privacy == "public":
            return Friendly("public", "Publicado para todos", "✅", "green")
        if privacy == "unlisted":
            return Friendly("unlisted", "No YouTube (só quem tem o link)", "🔗", "blue",
                            "Não aparece no canal nem nas buscas; quem recebe o link consegue assistir.")
        return Friendly("private", "No YouTube (privado)", "🔒", "orange",
                        "O vídeo está no YouTube, mas só você vê. Confira lá e escolha quem pode assistir.")
    if record.upload_state == "UPLOADING":
        return Friendly("uploading", "Envio ao YouTube incompleto", "📤", "orange",
                        "O envio parou no meio. Clique em “Tentar enviar de novo”; o sistema evita vídeo duplicado.")
    if record.upload_state == "FAILED" or (job is not None and job.status == "failed"):
        return Friendly("attention", "O envio deu problema", "⚠️", "red",
                        "Clique em “Tentar enviar de novo”. Se falhar outra vez, fale com quem cuida da instalação.")
    return Friendly("review", "Pronto para você assistir e aprovar", "👀", "violet")


def standalone_actions(status: Friendly, record: Any) -> list[Action]:
    if status.key == "working":
        return [Action("progress", "Ver o andamento")]
    if status.key == "review":
        return [Action("standalone_upload", "Aprovar e enviar ao YouTube", primary=True)]
    if status.key in ("uploading", "attention"):
        return [Action("standalone_upload_again", "Tentar enviar de novo", primary=True)]
    visibility = [Action("standalone_public", "Publicar para todos", primary=True),
                  Action("standalone_unlisted", "Deixar só com link"),
                  Action("standalone_private", "Deixar privado")]
    return [Action("open_youtube", "Abrir no YouTube")] + [a for a in visibility if a.key != f"standalone_{status.key}"]
