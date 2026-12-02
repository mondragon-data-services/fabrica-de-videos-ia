"""Vídeo realista por IA, plano a plano: confere o plano, gera quadros iniciais e takes, e controla o gasto.

Cada plano é um pedido: 5 s, uma ação, um take. A montagem fica no ffmpeg (`producao/montar.py` de cada clipe), nunca em extensões em turnos.
Depois da 1ª inspeção, quem libera take novo é o loop de qualidade: ver `.claude/skills/qualidade-video-ia/SKILL.md`.

Uso (a partir da raiz do repositório, com o Python da fábrica, porque o quadro usa o provedor de imagem dela):
    python clipes/_comum/video_ia.py conferir clipes/<nome>                        # grátis: acha o que costuma dar errado, antes de pagar
    python clipes/_comum/video_ia.py quadro clipes/<nome> <plano> --confirmo       # PAGO, ~US$ 0,10 (gpt-image)
    python clipes/_comum/video_ia.py gerar clipes/<nome> <plano> --confirmo        # PAGO, ~US$ 0,10 por segundo (Google)
    python clipes/_comum/video_ia.py editar clipes/<nome> <plano> "instrução" --confirmo   # PAGO: conserta o último take gerado, sem refazer do zero
    python clipes/_comum/video_ia.py congelar clipes/<nome> <video> --t 3.25 --saida assets/ia/quadros/ref.jpg
    python clipes/_comum/video_ia.py importar clipes/<nome> <plano> <video> [--de 7.3 --dur 2.7]   # material que já existe, sem custo
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _comum import chaves  # noqa: E402
from _comum import qualidade_video_ia as q  # noqa: E402

API = "https://generativelanguage.googleapis.com/v1beta"
MODELO_PADRAO = "gemini-omni-1.1-flash"  # confira na sua chave do Gemini quais modelos de vídeo existem antes de planejar
# Preços de blogs (a página oficial não foi lida): US$ por milhão de tokens. Servem só para estimar.
USD_POR_M = {"video": 17.50, "entrada": 1.50, "raciocinio": 9.00}
USD_POR_SEGUNDO = 0.102
USD_POR_QUADRO = 0.10
TAMANHO_QUADRO = {"16:9": "1920x1088", "9:16": "1088x1920"}
DURACAO_MAXIMA = 8

CAMERAS = re.compile(r"\b(sony|venice|fx[369]|arri|alexa|red komodo|red v-raptor|canon|blackmagic|panavision|cooke|zeiss)\b", re.I)
NEGATIVAS = re.compile(r"\b(no (logos?|text|brands?|sponsors?|watermark)|without (logos?|text))\b", re.I)
VARIAS_ACOES = re.compile(r"\[\s*\d+\s*-\s*\d+\s*s\s*\]|\b(and then|after that|next,|finally,)\b", re.I)
CONTATO = re.compile(r"\b(hands?|arms?|fingers?|grips?|gripping|holds?|holding|takes?|grabs?|reaches|passes)\b", re.I)
ACOMPANHA = re.compile(r"\b(camera tracks|tracking shot|alongside the|pans? .{0,40}follow|follows? the car)\b", re.I)
VELOZ = re.compile(r"\b(full (racing )?speed|at speed|racing|sprint|rushes|hurtles)\b", re.I)


def conferir_plano(plano: dict) -> list[tuple[str, str]]:
    """Revisão antes de pagar: (erro|aviso, texto). Cada regra veio de um defeito real; ver references/correcoes.md da skill."""
    achados: list[tuple[str, str]] = []
    if plano.get("orcamento_usd") is None:
        achados.append(("erro", "falta orcamento_usd: o responsável pelo projeto aprova um teto antes de gastar"))
    if not plano.get("biblia"):
        achados.append(("aviso", "sem biblia: nada descreve o que não pode mudar entre os planos (roupa, carro, clima)"))
    ids = [p.get("id") for p in plano.get("planos", [])]
    if len(ids) != len(set(ids)):
        achados.append(("erro", "há planos com o mesmo id"))
    pessoas = [n.lower() for n in plano.get("pessoas_reais", [])]
    for p in plano.get("planos", []):
        nome = p.get("id", "?")
        textos = [p.get("prompt", ""), (p.get("quadro") or {}).get("prompt", "")]
        tudo = " ".join(textos)
        if not p.get("intencao"):
            achados.append(("erro", f"{nome}: falta intencao (é o que o inspetor confere)"))
        if p.get("importado"):
            continue
        if not p.get("prompt"):
            achados.append(("erro", f"{nome}: falta prompt"))
            continue
        if p.get("duracao", 5) > DURACAO_MAXIMA:
            achados.append(("aviso", f"{nome}: {p['duracao']} s; plano longo inventa mais (prefira até 5 s e monte)"))
        if "single continuous shot" not in p["prompt"].lower():
            achados.append(("aviso", f"{nome}: sem 'single continuous shot', o modelo tende a cortar sozinho"))
        if m := CAMERAS.search(tudo):
            achados.append(("erro", f"{nome}: nome de câmera ou lente ({m[0]}) vira texto na imagem; descreva só o visual"))
        if m := NEGATIVAS.search(tudo):
            achados.append(("aviso", f"{nome}: lista de proibição ({m[0]}) não é respeitada e puxa o que se quer evitar"))
        if len(VARIAS_ACOES.findall(p["prompt"])) >= 2:
            achados.append(("aviso", f"{nome}: parece ter várias ações; é o que gera corte não pedido e objeto do nada"))
        if p.get("movimento") == "rapido" and p.get("quadro"):
            achados.append(("aviso", f"{nome}: plano veloz com quadro inicial; a imagem parada faz o sujeito 'derrapar' antes de andar"))
        if p.get("movimento") != "rapido" and VELOZ.search(p["prompt"]) and "movimento" not in p:
            achados.append(("aviso", f"{nome}: parece veloz; declare movimento: rapido para medir o arranque"))
        if p.get("movimento") == "lento" and ACOMPANHA.search(p["prompt"]):
            achados.append(("aviso", f"{nome}: acompanhar sujeito lento com a câmera fez o carro parecer andar de ré, com as rodas paradas; prefira câmera fixa e o sujeito se afastando"))
        if CONTATO.search(tudo):
            if not p.get("quadro"):
                achados.append(("aviso", f"{nome}: mão pegando objeto sem quadro inicial: é o maior risco de alucinação"))
            if not p.get("risco_aceito"):
                achados.append(("aviso", f"{nome}: mão em contato com objeto; vale mostrar a ação por outro ângulo, ou cortar antes do contato? "
                                         "Se decidir manter, escreva o motivo em risco_aceito"))
        achados += [("erro", f"{nome}: pessoa real ({n}) no prompt; descreva sem nome e sem rosto") for n in pessoas if n in tudo.lower()]
    return achados


def custo_de(uso: dict) -> float:
    video = sum(m.get("tokens", 0) for m in uso.get("output_tokens_by_modality", []) if m.get("modality") == "video")
    return (video * USD_POR_M["video"] + uso.get("total_input_tokens", 0) * USD_POR_M["entrada"]
            + uso.get("total_thought_tokens", 0) * USD_POR_M["raciocinio"]) / 1e6


def procurar_video(no) -> dict | None:
    """Acha o primeiro item de vídeo em qualquer ponto da resposta (a estrutura exata vem de documentação resumida)."""
    if isinstance(no, dict):
        if no.get("type") == "video" or str(no.get("mime_type", "")).startswith("video/"):
            return no
        for v in no.values():
            if achado := procurar_video(v):
                return achado
    elif isinstance(no, list):
        for v in no:
            if achado := procurar_video(v):
                return achado
    return None


def baixar(chave: str, video: dict, interacao: str | None, destino: Path) -> None:
    """Grava o mp4: inline se veio inline; senão espera o arquivo ficar ACTIVE; por último, relê a interação (sempre vem inline)."""
    h = {"x-goog-api-key": chave}
    if video.get("data"):
        destino.write_bytes(base64.b64decode(video["data"]))
        return
    uri = video.get("uri") or video.get("file_uri") or ""
    if uri:
        arquivo = "files/" + uri.split("files/")[-1].split(":")[0].split("?")[0]
        for _ in range(60):
            st = requests.get(f"{API}/{arquivo}", headers=h, timeout=60)
            estado = st.json().get("state") if st.ok else None
            if estado == "ACTIVE":
                v = requests.get(f"{API}/{arquivo}:download", headers=h, params={"alt": "media"}, timeout=600)
                v.raise_for_status()
                destino.write_bytes(v.content)
                return
            if estado == "FAILED":
                break
            time.sleep(5)
    if not interacao:
        raise SystemExit(f"Não consegui baixar: chaves do item = {list(video)}")
    r = requests.get(f"{API}/interactions/{interacao}", headers=h, timeout=600)
    r.raise_for_status()
    item = procurar_video(r.json())
    if not item or not item.get("data"):
        raise SystemExit("A interação relida não trouxe o vídeo.")
    destino.write_bytes(base64.b64decode(item["data"]))


def imagem_b64(caminho: Path) -> str:
    """Reduz para 1280x720 JPEG: o pedido fica leve e o vídeo sai em 720p de qualquer forma."""
    from PIL import Image

    with Image.open(caminho) as im:
        im = im.convert("RGB")
        im.thumbnail((1280, 720))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=92)
    return base64.b64encode(buf.getvalue()).decode()


def _plano(plano: dict, plano_id: str) -> dict:
    for p in plano["planos"]:
        if p["id"] == plano_id:
            return p
    raise SystemExit(f"plano '{plano_id}' não existe (planos: {[p['id'] for p in plano['planos']]})")


def _bloquear_erros(plano: dict) -> None:
    erros = [t for nivel, t in conferir_plano(plano) if nivel == "erro"]
    if erros:
        raise SystemExit("Corrija o plano antes de gastar:\n- " + "\n- ".join(erros))


def quadro_atual(projeto: Path, plano_id: str) -> Path | None:
    achados = sorted((projeto / "assets" / "ia" / "quadros").glob(f"{plano_id}_q*.png"), key=lambda a: int(a.stem.rsplit("_q", 1)[1]))
    return achados[-1] if achados else None


def gerar_quadro(projeto: Path, plano_id: str) -> Path:
    plano, estado = q.carregar_plano(projeto), q.ler_estado(projeto)
    _bloquear_erros(plano)
    p = _plano(plano, plano_id)
    if not p.get("quadro"):
        raise SystemExit(f"o plano '{plano_id}' não tem quadro inicial")
    q.conferir_orcamento(plano, estado, USD_POR_QUADRO)
    sys.path.insert(0, str(chaves.FABRICA / "src"))
    from kids_story_factory.config import load_settings
    from kids_story_factory.providers.openai_provider import OpenAIImageProvider

    provedor = OpenAIImageProvider(load_settings())
    tamanho = TAMANHO_QUADRO.get(plano.get("aspecto", "16:9"), "1920x1088")
    referencias = [(projeto / r).read_bytes() for r in p["quadro"].get("referencias", [])]
    if referencias:
        res = provedor.edit(p["quadro"]["prompt"], reference_images=referencias, size=tamanho, quality="high")
    else:
        res = provedor.generate(p["quadro"]["prompt"], size=tamanho, quality="high")
    pasta = projeto / "assets" / "ia" / "quadros"
    pasta.mkdir(parents=True, exist_ok=True)
    existentes = len(list(pasta.glob(f"{plano_id}_q*.png")))
    destino = pasta / f"{plano_id}_q{existentes + 1}.png"
    destino.write_bytes(res.image_bytes)
    estado["gasto_usd"] = round(estado["gasto_usd"] + USD_POR_QUADRO, 3)
    q.gravar_estado(projeto, estado)
    return destino


def gerar_take(projeto: Path, plano_id: str) -> Path:
    plano, estado = q.carregar_plano(projeto), q.ler_estado(projeto)
    _bloquear_erros(plano)
    p = _plano(plano, plano_id)
    if motivo := q.pode_gerar(estado, plano_id):
        raise SystemExit(f"Recusado: {motivo}")
    previsto = USD_POR_SEGUNDO * p.get("duracao", 5)
    q.conferir_orcamento(plano, estado, previsto)
    corpo: dict = {"model": plano.get("modelo", MODELO_PADRAO), "background": False, "store": True, "stream": False,
                   "response_format": {"type": "video", "resolution": plano.get("resolucao", "720p"),
                                       "aspect_ratio": plano.get("aspecto", "16:9"), "delivery": "uri"}}
    texto = " ".join(filter(None, (p["prompt"], plano.get("estilo"))))
    if p.get("referencias_video"):
        # Imagens de referência (ou primeiro + último quadro): a documentação manda deixar o modelo decidir pelo prompt e só usar task se isso falhar.
        # Forçar task "reference_to_video" deu content_blocked nos primeiros testes mesmo sem marcas (causa não isolada). Este caminho ainda não foi testado.
        imagens = [{"type": "image", "data": imagem_b64(projeto / r), "mime_type": "image/jpeg"} for r in p["referencias_video"]]
        corpo["input"] = [*imagens, {"type": "text", "text": texto}]
    elif p.get("quadro"):
        quadro = quadro_atual(projeto, plano_id)
        if not quadro:
            raise SystemExit(f"gere e confira o quadro inicial de '{plano_id}' antes do take")
        corpo["input"] = [{"type": "image", "data": imagem_b64(quadro), "mime_type": "image/jpeg"}, {"type": "text", "text": texto}]
        corpo["generation_config"] = {"video_config": {"task": "image_to_video"}}
    else:
        corpo["input"] = texto
    chave = chaves.obter("GEMINI_API_KEY")
    r = requests.post(f"{API}/interactions", headers={"x-goog-api-key": chave, "Content-Type": "application/json"}, json=corpo, timeout=900)
    respostas = projeto / "assets" / "ia" / "respostas"
    respostas.mkdir(parents=True, exist_ok=True)
    numero = len(estado["takes"].get(plano_id, [])) + 1
    (respostas / f"{plano_id}_t{numero}.json").write_bytes(r.content)  # primeiro guarda, depois lê: o vídeo já foi pago
    if r.status_code == 402:
        raise SystemExit("Sem crédito na chave do Gemini (HTTP 402): o loop para aqui. Recarga é decisão do responsável pelo projeto (ai.studio/projects).")
    if r.status_code >= 500:
        raise SystemExit(f"Falha temporária do servidor (HTTP {r.status_code}): não é o conteúdo, tente de novo sem mudar nada. {r.text[:300]}")
    if not r.ok:
        raise SystemExit(f"Recusado (recusa não cobra; reescreva, não insista igual): HTTP {r.status_code} {r.text[:500]}")
    dados = r.json()
    usd = custo_de(dados.get("usage", {}))
    video = procurar_video(dados)
    if not video:
        raise SystemExit(f"Sem vídeo na resposta (pode ser bloqueio de segurança); ver {respostas / f'{plano_id}_t{numero}.json'}")
    pasta = projeto / "assets" / "ia" / "takes"
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"{plano_id}_t{numero}.mp4"
    baixar(chave, video, dados.get("id"), destino)
    _anotar_take(projeto, estado, plano_id, destino, usd, texto)
    return destino


def editar_take(projeto: Path, plano_id: str, instrucao: str, de_take: str | None = None) -> Path:
    """Edição em turnos no vídeo já gerado (previous_interaction_id): troca um detalhe e preserva o que ficou bom. Conta como o take da rodada."""
    plano, estado = q.carregar_plano(projeto), q.ler_estado(projeto)
    p = _plano(plano, plano_id)
    if motivo := q.pode_gerar(estado, plano_id):
        raise SystemExit(f"Recusado: {motivo}")
    q.conferir_orcamento(plano, estado, USD_POR_SEGUNDO * p.get("duracao", 5))
    respostas = projeto / "assets" / "ia" / "respostas"
    takes = estado["takes"].get(plano_id, [])
    origem = de_take or next((Path(t["arquivo"]).stem for t in reversed(takes) if (respostas / f"{Path(t['arquivo']).stem}.json").exists()), None)
    if not origem:
        raise SystemExit(f"o plano '{plano_id}' não tem take gerado para editar")
    interacao = json.loads((respostas / f"{origem}.json").read_text(encoding="utf-8")).get("id")
    if not interacao:
        raise SystemExit(f"a resposta de {origem} não guarda o id da interação")
    corpo = {"model": plano.get("modelo", MODELO_PADRAO), "background": False, "store": True, "stream": False, "previous_interaction_id": interacao, "input": instrucao,
             "response_format": {"type": "video", "resolution": plano.get("resolucao", "720p"), "aspect_ratio": plano.get("aspecto", "16:9"), "delivery": "uri"}}
    chave = chaves.obter("GEMINI_API_KEY")
    r = requests.post(f"{API}/interactions", headers={"x-goog-api-key": chave, "Content-Type": "application/json"}, json=corpo, timeout=900)
    numero = len(takes) + 1
    (respostas / f"{plano_id}_t{numero}.json").write_bytes(r.content)  # primeiro guarda, depois lê: o vídeo já foi pago
    if r.status_code == 402:
        raise SystemExit("Sem crédito na chave do Gemini (HTTP 402): o loop para aqui. Recarga é decisão do responsável pelo projeto (ai.studio/projects).")
    if r.status_code >= 500:
        raise SystemExit(f"Falha temporária do servidor (HTTP {r.status_code}): não é o conteúdo, tente de novo sem mudar nada. {r.text[:300]}")
    if not r.ok:
        raise SystemExit(f"Recusado (recusa não cobra; reescreva, não insista igual): HTTP {r.status_code} {r.text[:500]}")
    dados = r.json()
    video = procurar_video(dados)
    if not video:
        raise SystemExit(f"Sem vídeo na resposta; ver {respostas / f'{plano_id}_t{numero}.json'}")
    destino = projeto / "assets" / "ia" / "takes" / f"{plano_id}_t{numero}.mp4"
    baixar(chave, video, dados.get("id"), destino)
    _anotar_take(projeto, estado, plano_id, destino, custo_de(dados.get("usage", {})), f"edição de {origem}: {instrucao}")
    return destino


def _anotar_take(projeto: Path, estado: dict, plano_id: str, destino: Path, usd: float, texto: str) -> None:
    rodada = estado["rodadas"][-1]["n"] if estado["rodadas"] and not estado["rodadas"][-1].get("fechada") else 0
    estado["takes"].setdefault(plano_id, []).append({
        "arquivo": destino.relative_to(projeto).as_posix(), "rodada": rodada, "usd": round(usd, 3), "pontos": None,
        "prompt_sha": hashlib.sha256(texto.encode()).hexdigest()[:12], "prompt": texto, "em": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    estado["gasto_usd"] = round(estado["gasto_usd"] + usd, 3)
    q.gravar_estado(projeto, estado)


def importar(projeto: Path, plano_id: str, video: Path, de: float | None, dur: float | None) -> Path:
    """Traz para o projeto um vídeo já gerado, sem custo. Com --de/--dur, recorta e recodifica."""
    plano, estado = q.carregar_plano(projeto), q.ler_estado(projeto)
    _plano(plano, plano_id)
    pasta = projeto / "assets" / "ia" / "takes"
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"{plano_id}_t{len(estado['takes'].get(plano_id, [])) + 1}.mp4"
    for anterior in estado["takes"].get(plano_id, []):
        if anterior.get("pontos") is None:  # o importado deriva dele; sem isto, um take nunca julgado voltaria à frente na montagem
            anterior["pontos"], anterior["substituido"] = 9999, True
    corte = ["-ss", str(de), "-t", str(dur)] if de is not None and dur is not None else []
    codec = ["-c:v", "libx264", "-preset", "slow", "-crf", "14", "-c:a", "aac", "-b:a", "256k"] if corte else ["-c", "copy"]
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *corte, "-i", str(video), *codec, str(destino)], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"ffmpeg falhou: {r.stderr[-500:]}")
    _anotar_take(projeto, estado, plano_id, destino, 0.0, f"importado de {video.name}")
    return destino


def congelar(projeto: Path, video: Path, t: float, saida: Path) -> Path:
    destino = saida if saida.is_absolute() else projeto / saida
    destino.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", str(video), "-frames:v", "1", "-q:v", "2", str(destino)], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"ffmpeg falhou: {r.stderr[-500:]}")
    return destino


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="comando", required=True)
    s = sub.add_parser("conferir")
    s.add_argument("projeto", type=Path)
    for nome in ("quadro", "gerar"):
        s = sub.add_parser(nome)
        s.add_argument("projeto", type=Path)
        s.add_argument("plano")
        s.add_argument("--confirmo", action="store_true", help="gera de verdade (GASTA dinheiro)")
    s = sub.add_parser("editar")
    s.add_argument("projeto", type=Path)
    s.add_argument("plano")
    s.add_argument("instrucao")
    s.add_argument("--de-take", help="ex.: entrega_t1 (padrão: o último take gerado)")
    s.add_argument("--confirmo", action="store_true", help="gera de verdade (GASTA dinheiro)")
    s = sub.add_parser("congelar")
    s.add_argument("projeto", type=Path)
    s.add_argument("video", type=Path)
    s.add_argument("--t", type=float, required=True)
    s.add_argument("--saida", type=Path, required=True)
    s = sub.add_parser("importar")
    s.add_argument("projeto", type=Path)
    s.add_argument("plano")
    s.add_argument("video", type=Path)
    s.add_argument("--de", type=float)
    s.add_argument("--dur", type=float)
    a = ap.parse_args(argv)

    if a.comando == "conferir":
        achados = conferir_plano(q.carregar_plano(a.projeto))
        for nivel, texto in achados:
            print(f"[{nivel}] {texto}")
        print(f"{sum(n == 'erro' for n, _ in achados)} erro(s), {sum(n == 'aviso' for n, _ in achados)} aviso(s).")
        return 1 if any(n == "erro" for n, _ in achados) else 0
    if a.comando in ("quadro", "gerar", "editar") and not a.confirmo:
        print("Nada foi gerado. Rode de novo com --confirmo.")
        return 0
    if a.comando == "quadro":
        print(f"QUADRO (confira em resolução nativa antes de pagar o vídeo): {gerar_quadro(a.projeto, a.plano)}")
    elif a.comando == "gerar":
        print(f"TAKE: {gerar_take(a.projeto, a.plano)}")
    elif a.comando == "editar":
        print(f"TAKE: {editar_take(a.projeto, a.plano, a.instrucao, a.de_take)}")
    elif a.comando == "congelar":
        print(congelar(a.projeto, a.video, a.t, a.saida))
    else:
        print(f"TAKE: {importar(a.projeto, a.plano, a.video, a.de, a.dur)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
