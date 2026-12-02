"""A marca do canal num lugar só: brand/marca.json (nome, slogan, apresentador, cores, fontes, redes, convites,
chamada do serviço, voz da narração).

Os templates HyperFrames (graphics/*/index.html) não têm nome nem cor da marca escritos: cada peça lê
assets/brand.css (fontes e cores em variáveis CSS) e assets/brand.js (textos), gerados daqui por
graphics.sync_assets(). O Python (capa, cabeçalho dos slides, Reels) usa as mesmas funções.
"""
from __future__ import annotations

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from aula_video.config import BRAND, TOOLKIT

MARCA_FILE = BRAND / "marca.json"

# fontes padrão (todas com licença livre: SIL Open Font License, ver brand/fonts/OFL.txt)
DEFAULT_FONTS = {
    "display": "BarlowCondensed-Black.ttf", "titulo": "BarlowCondensed-ExtraBold.ttf",
    "numero": "BarlowCondensed-Black.ttf", "texto": "Barlow-Regular.ttf", "texto_medio": "Barlow-Medium.ttf",
    "texto_seminegrito": "Barlow-SemiBold.ttf", "texto_negrito": "Barlow-Bold.ttf",
    "mono": "JetBrainsMono-Regular.woff2", "mono_negrito": "JetBrainsMono-Bold.woff2",
}
DEFAULT_COLORS = {
    "destaque": "#e3b964", "destaque_escuro": "#d9ae55", "fundo": "#1c2437", "fundo_claro": "#26334f",
    "fundo_escuro": "#0f141f", "painel": "#121826", "texto": "#ffffff", "texto_secundario": "#c5cde0",
    "botao_inscrever": "#e62117", "botao_curtir": "#2d7ff9", "botao_seguir": "#0095f6",
}


@lru_cache(maxsize=1)
def data() -> dict[str, Any]:
    if not MARCA_FILE.exists():
        return {}
    return json.loads(MARCA_FILE.read_text(encoding="utf-8"))


def get(path: str, default: Any = None) -> Any:
    """get("convites.inicio_texto") -> valor do marca.json (ou default se faltar / estiver vazio)."""
    node: Any = data()
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return default if node in (None, "") and default is not None else node


def name() -> str:
    return str(get("nome", "Sua Marca"))


def color(key: str) -> str:
    return str(get(f"cores.{key}", DEFAULT_COLORS[key]))


def rgb(key: str, alpha: int | None = None) -> tuple[int, ...]:
    h = color(key).lstrip("#")
    c = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    return c if alpha is None else (*c, alpha)


def font(key: str) -> Path:
    """Caminho da fonte (brand/fonts/<arquivo>) para o Pillow e o FFmpeg."""
    return BRAND / "fonts" / str(get(f"fontes.{key}", DEFAULT_FONTS[key]))


def ass_color(key: str) -> str:
    """Cor no formato das legendas ASS (&H00BBGGRR)."""
    r, g, b = rgb(key)
    return f"&H00{b:02X}{g:02X}{r:02X}"


def font_name(key: str) -> str:
    """Nome completo da fonte (ex.: "Barlow Condensed ExtraBold"), usado pelas legendas ASS queimadas no vídeo."""
    from PIL import ImageFont

    family, style = ImageFont.truetype(str(font(key)), 10).getname()
    return family if style in ("Regular", "", None) else f"{family} {style}"


def signature() -> str:
    """Muda quando a marca muda: entra no cache das peças e cenas, que então são refeitas."""
    blob = MARCA_FILE.read_bytes() if MARCA_FILE.exists() else b""
    for p in sorted(BRAND.glob("*.png")):
        blob += p.name.encode() + str(p.stat().st_size).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------ HyperFrames
def _face(family: str, key: str, weight: int | None = None) -> str:
    f = font(key).name
    fmt = {"ttf": "truetype", "otf": "opentype", "woff2": "woff2", "woff": "woff"}[f.rsplit(".", 1)[1].lower()]
    w = f" font-weight: {weight};" if weight else ""
    return f'@font-face {{ font-family: "{family}"; src: url("fonts/{f}") format("{fmt}");{w} }}'


def css() -> str:
    """assets/brand.css: as fontes da marca e as cores como variáveis CSS (--brand-*)."""
    faces = [
        _face("Brand Display", "display"), _face("Brand Title", "titulo"), _face("Brand Num", "numero"),
        _face("Brand Sans", "texto", 400), _face("Brand Sans", "texto_medio", 500),
        _face("Brand Sans", "texto_seminegrito", 600), _face("Brand Sans", "texto_negrito", 700),
        _face("Brand Mono", "mono", 400), _face("Brand Mono", "mono_negrito", 700),
        # emoji: fonte do sistema (não é distribuída com o projeto)
        '@font-face { font-family: "Brand Emoji"; src: local("Segoe UI Emoji"), local("Apple Color Emoji"), '
        'local("Noto Color Emoji"); }',
    ]
    vars_ = "\n".join(f"  --brand-{k.replace('_', '-')}: {color(k)};" for k in DEFAULT_COLORS)
    return "/* gerado de brand/marca.json por aula_video/marca.py: não edite à mão */\n" + "\n".join(faces) + \
        f"\n:root {{\n{vars_}\n}}\n"


def js() -> str:
    """assets/brand.js: window.BRAND + preenche os elementos com data-brand="nome|slogan|instagram|youtube"."""
    payload = {"nome": name(), "slogan": str(get("slogan", "")), "instagram": str(get("redes.instagram", "")),
               "youtube": str(get("redes.youtube", "")), "cores": {k: color(k) for k in DEFAULT_COLORS}}
    return ("/* gerado de brand/marca.json por aula_video/marca.py: não edite à mão */\n"
            f"window.BRAND = {json.dumps(payload, ensure_ascii=False)};\n"
            "document.querySelectorAll('[data-brand]').forEach(function (el) {\n"
            "  var v = window.BRAND[el.getAttribute('data-brand')] || '';\n"
            "  el.textContent = el.hasAttribute('data-brand-upper') ? v.toUpperCase() : v;\n"
            "});\n")


# ------------------------------------------------------------------------------------------------ chaves
def api_key(var: str = "ELEVENLABS_API_KEY") -> str:
    """Chave da ElevenLabs: variável de ambiente, ou o .env do toolkit, da fábrica (../fabrica/.env), da raiz do
    repositório ou da skill video-use. Nunca imprime a chave."""
    if os.environ.get(var):
        return os.environ[var].strip()
    candidates = [TOOLKIT / ".env", TOOLKIT.parent / "fabrica" / ".env", TOOLKIT.parent / ".env",
                  Path.home() / ".claude" / "skills" / "video-use" / ".env"]  # skill video-use, se instalada
    for env in candidates:
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith(f"{var}="):
                    value = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if value:
                        return value
    raise SystemExit(f"{var} não encontrada. Coloque a chave no arquivo .env (fabrica/.env ou aulas-tecnicas/.env) "
                     "ou numa variável de ambiente. Nunca cole a chave no chat.")
