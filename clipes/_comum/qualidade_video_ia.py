"""Engenharia de qualidade de vídeo gerado por IA: evidências, portão de aprovação e limite de 3 rodadas.

O modelo pode achar que está bom; quem aprova é o `registrar`, pela conta dos defeitos. O limite, o orçamento e "só refazer o plano
reprovado" também moram aqui, em código, para não dependerem de instrução no prompt. Tudo aqui é grátis (só ffmpeg).

Uso (a partir da raiz do repositório):
    python clipes/_comum/qualidade_video_ia.py evidencias clipes/<nome> --video renders/<nome>.mp4
    python clipes/_comum/qualidade_video_ia.py recorte <video> --de 2.5 --ate 5 --caixa x,y,l,a --saida <jpg>
    python clipes/_comum/qualidade_video_ia.py registrar clipes/<nome> <parecer.json>
    python clipes/_comum/qualidade_video_ia.py abrir-rodada clipes/<nome> --alvos entrega=redesenho,bandeira=quadro --motivo "..."
    python clipes/_comum/qualidade_video_ia.py status clipes/<nome>
    python clipes/_comum/qualidade_video_ia.py avaliar-inspetor <parecer.json> <casos.json>

Processo completo: .claude/skills/qualidade-video-ia/SKILL.md
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

MAX_RODADAS = 3  # regra do projeto: o loop nunca passa de 3 rodadas de correção
PESOS = {"bloqueante": 100, "grave": 10, "leve": 1}
REPROVA = ("bloqueante", "grave")  # "leve" (só se vê pausando) não reprova
CATEGORIAS = ("anatomia", "interpenetracao", "objeto_fantasma", "permanencia", "continuidade_no_plano", "continuidade_entre_planos",
              "fisica", "texto_inventado", "geografia", "camera_corte", "luz_cor", "intencao", "artefato", "som")
ESTRATEGIAS = ("montagem", "edicao", "quadro", "prompt", "redesenho")  # da mais barata para a mais radical; ver references/correcoes.md
MONTAGEM = "montagem"  # "plano" dos defeitos que não pertencem a um plano só (corte, ritmo, som)
LIMIAR_CORTE = 0.35
LIMIAR_CINTILACAO = 12.0
LIMIAR_ARRANQUE = 0.35
LIMIAR_ESTATICO = 0.4
LIMIAR_SILENCIO_DB = -45.0
GRADE_FPS, GRADE_LARGURA, GRADE_COLUNAS = 3, 640, 4
QUADROS_FPS = 4


# --- Projeto e estado -------------------------------------------------------------------------------------------------------------

def carregar_plano(projeto: Path) -> dict:
    caminho = projeto / "producao" / "plano_ia.json"
    if not caminho.exists():
        raise SystemExit(f"{caminho} não existe")
    return json.loads(caminho.read_text(encoding="utf-8"))


def caminho_estado(projeto: Path) -> Path:
    return projeto / "qualidade" / "estado.json"


def ler_estado(projeto: Path) -> dict:
    caminho = caminho_estado(projeto)
    if caminho.exists():
        return json.loads(caminho.read_text(encoding="utf-8"))
    return {"versoes": [], "rodadas": [], "takes": {}, "gasto_usd": 0.0, "encerrado": None}


def gravar_estado(projeto: Path, estado: dict) -> None:
    caminho = caminho_estado(projeto)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")


def melhor_take(estado: dict, plano_id: str) -> dict | None:
    """Take ainda não julgado primeiro (precisa ser visto); depois o de menos pontos. Refazer pode piorar: o pior nunca volta à montagem."""
    takes = estado["takes"].get(plano_id, [])
    if not takes:
        return None
    novos = [t for t in takes if t.get("pontos") is None]
    return novos[-1] if novos else min(reversed(takes), key=lambda t: t["pontos"])


def pode_gerar(estado: dict, plano_id: str) -> str | None:
    """Motivo para recusar um take novo, ou None. Antes da 1ª inspeção vale um take por plano; depois, um por rodada e só nos planos reprovados."""
    if estado.get("encerrado"):
        return f"o loop já terminou ({estado['encerrado']}); uma nova rodada só com pedido do responsável pelo projeto"
    takes = estado["takes"].get(plano_id, [])
    if not estado["versoes"]:
        return f"o plano '{plano_id}' já tem o primeiro take; inspecione antes de gastar de novo" if takes else None
    if not estado["rodadas"] or estado["rodadas"][-1].get("fechada"):
        return "abra uma rodada antes de gerar (abrir-rodada)"
    rodada = estado["rodadas"][-1]
    if plano_id not in rodada["alvos"]:
        return f"o plano '{plano_id}' não é alvo da rodada {rodada['n']}: plano aprovado fica travado"
    if any(t.get("rodada") == rodada["n"] for t in takes):
        return f"o plano '{plano_id}' já tem take na rodada {rodada['n']}: um por rodada; julgue antes de gastar de novo"
    return None


def conferir_orcamento(plano: dict, estado: dict, custo_previsto: float) -> None:
    limite = plano.get("orcamento_usd")
    if limite is None:
        raise SystemExit("plano_ia.json sem orcamento_usd: o responsável pelo projeto aprova um teto antes de gastar")
    if estado["gasto_usd"] + custo_previsto > limite:
        raise SystemExit(f"orçamento: gasto US$ {estado['gasto_usd']:.2f} + previsto US$ {custo_previsto:.2f} passa do teto de US$ {limite:.2f}")


# --- Medições (indícios, não veredito) --------------------------------------------------------------------------------------------

def _rodar(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")


def duracao(video: Path) -> float:
    r = _rodar("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video))
    if r.returncode:
        raise SystemExit(f"ffprobe falhou em {video}: {r.stderr[-400:]}")
    return float(r.stdout.strip())


def medir_video(video: Path) -> dict:
    filtro = ("freezedetect=n=0.003:d=0.5,blackdetect=d=0.3:pix_th=0.08,signalstats,select='gte(scene,0)',metadata=print:file=-")
    r = _rodar("ffmpeg", "-hide_banner", "-nostats", "-v", "info", "-i", str(video), "-an", "-vf", filtro, "-f", "null", "-")
    if r.returncode:
        raise SystemExit(f"ffmpeg falhou em {video}: {r.stderr[-600:]}")
    quadros: list[dict] = []
    for linha in r.stdout.splitlines():
        if linha.startswith("frame:"):
            quadros.append({"t": float(linha.rsplit("pts_time:", 1)[1])})
        elif quadros and (m := re.match(r"lavfi\.(signalstats\.YDIF|signalstats\.YAVG|scene_score)=([\d.]+)", linha)):
            quadros[-1][m[1].rsplit(".", 1)[-1]] = float(m[2])
    return {"duracao": duracao(video), "quadros": quadros,
            "congelados": [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", r.stderr)],
            "pretos": [float(x) for x in re.findall(r"black_start:([\d.]+)", r.stderr)]}


def alertas_de_plano(plano_id: str, m: dict, movimento: str | None = None) -> list[dict]:
    """Indícios objetivos para o inspetor confirmar ou descartar. Sozinhos não reprovam: chuva e flash enganam estes números."""
    alertas: list[dict] = []

    def alerta(tipo: str, t: float, texto: str) -> None:
        alertas.append({"id": f"{plano_id}:{tipo}:{t:.2f}", "plano": plano_id, "tipo": tipo, "t": round(t, 2), "texto": texto})

    quadros = m["quadros"]
    for q in quadros[1:]:
        if q.get("scene_score", 0) > LIMIAR_CORTE:
            alerta("corte", q["t"], f"possível corte não pedido (scene {q['scene_score']:.2f})")
    for anterior, q in zip(quadros, quadros[1:]):
        salto = abs(q.get("YAVG", 0) - anterior.get("YAVG", 0))
        if salto > LIMIAR_CINTILACAO and q.get("scene_score", 0) <= LIMIAR_CORTE:
            alerta("cintilacao", q["t"], f"salto de brilho de {salto:.1f} entre quadros")
    for t in m["congelados"]:
        alerta("congelado", t, "imagem parada por mais de 0,5 s")
    for t in m["pretos"]:
        alerta("preto", t, "trecho preto")
    difs = [q["YDIF"] for q in quadros[1:] if "YDIF" in q]
    if difs:
        mediana = statistics.median(difs)
        if mediana < LIMIAR_ESTATICO:
            alerta("estatico", 0.0, f"quase sem movimento (mediana {mediana:.2f}): consistência alta pode ser só imagem parada")
        primeiros = [q["YDIF"] for q in quadros[1:] if q["t"] <= 1.0 and "YDIF" in q]
        resto = [q["YDIF"] for q in quadros[1:] if q["t"] > 1.0 and "YDIF" in q]
        if movimento == "rapido" and primeiros and resto and statistics.median(primeiros) < LIMIAR_ARRANQUE * statistics.median(resto):
            alerta("arranque_parado", 0.0, "o 1º segundo tem bem menos movimento que o resto: o sujeito pode nascer parado e só depois andar")
    return alertas


def medir_audio(video: Path) -> dict | None:
    filtro = "aresample=48000,asetnsamples=n=48000,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-"
    r = _rodar("ffmpeg", "-hide_banner", "-nostats", "-v", "error", "-i", str(video), "-vn", "-af", filtro, "-f", "null", "-")
    if r.returncode:
        return None
    rms = []
    for valor in re.findall(r"RMS_level=(-?[\d.]+|-?inf|nan)", r.stdout):
        rms.append(-120.0 if not math.isfinite(float(valor)) else round(float(valor), 1))
    volume = _rodar("ffmpeg", "-hide_banner", "-nostats", "-i", str(video), "-vn", "-af", "loudnorm=print_format=json", "-f", "null", "-")
    achado = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", volume.stderr)
    bruto = json.loads(achado[0]) if achado else {}
    return {"rms_por_segundo": rms, "lufs": bruto.get("input_i"), "pico_dbtp": bruto.get("input_tp"), "lra": bruto.get("input_lra")}


def alertas_do_final(m: dict, audio: dict | None, n_planos: int) -> list[dict]:
    alertas = alertas_de_plano(MONTAGEM, {**m, "congelados": m["congelados"], "pretos": []})
    cortes = [a for a in alertas if a["tipo"] == "corte"]
    alertas = [a for a in alertas if a["tipo"] != "corte"]
    if len(cortes) > n_planos - 1:
        lista = ", ".join(f"{a['t']:.2f}" for a in cortes)
        alertas.append({"id": f"{MONTAGEM}:cortes:{len(cortes)}", "plano": MONTAGEM, "tipo": "cortes", "t": cortes[0]["t"],
                        "texto": f"{len(cortes)} cortes ({lista} s) para {n_planos} planos: esperado no máximo {n_planos - 1}"})
    if audio is None or not audio["rms_por_segundo"]:
        alertas.append({"id": f"{MONTAGEM}:sem_audio:0.00", "plano": MONTAGEM, "tipo": "sem_audio", "t": 0.0, "texto": "sem faixa de áudio"})
        return alertas
    for s, valor in enumerate(audio["rms_por_segundo"][:-2]):  # o fim pode escurecer em silêncio
        if valor < LIMIAR_SILENCIO_DB:
            alertas.append({"id": f"{MONTAGEM}:buraco_de_som:{s}.00", "plano": MONTAGEM, "tipo": "buraco_de_som", "t": float(s),
                            "texto": f"som quase mudo no segundo {s} ({valor} dB)"})
    return alertas


# --- Evidências -------------------------------------------------------------------------------------------------------------------

def _ffmpeg_saida(*args: str) -> None:
    r = _rodar("ffmpeg", "-y", "-hide_banner", "-v", "error", *args)
    if r.returncode:
        raise SystemExit(f"ffmpeg falhou: {r.stderr[-800:]}")


def grade(video: Path, saida: Path, fps: int = GRADE_FPS) -> None:
    linhas = max(1, math.ceil(duracao(video) * fps / GRADE_COLUNAS))
    _ffmpeg_saida("-i", str(video), "-vf", f"fps={fps},scale={GRADE_LARGURA}:-2,tile={GRADE_COLUNAS}x{linhas}", "-frames:v", "1", "-q:v", "3", str(saida))


def quadros_nativos(video: Path, pasta: Path) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    _ffmpeg_saida("-i", str(video), "-vf", f"fps={QUADROS_FPS}", "-q:v", "2", str(pasta / "q%03d.jpg"))


def recorte(video: Path, de: float, ate: float, caixa: tuple[int, int, int, int], saida: Path, fps: int = 4) -> Path:
    """Tira temporal de uma região, em resolução nativa (dobrada se for pequena): é aqui que aparece o que a miniatura esconde."""
    x, y, largura, altura = caixa
    escala = 2 if largura < 400 else 1
    n = max(1, math.ceil((ate - de) * fps))
    colunas = min(4, n)
    filtro = f"crop={largura}:{altura}:{x}:{y},scale=iw*{escala}:ih*{escala}:flags=lanczos,fps={fps},tile={colunas}x{math.ceil(n / colunas)}"
    saida.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg_saida("-ss", str(de), "-t", str(ate - de), "-i", str(video), "-vf", filtro, "-frames:v", "1", "-q:v", "2", str(saida))
    return saida


def folha_de_continuidade(videos: list[tuple[str, Path]], saida: Path) -> None:
    """Início, meio e fim de cada plano, um plano por linha, na ordem: é onde se vê a manga que troca de cor entre um plano e outro."""
    entradas: list[str] = []
    filtros: list[str] = []
    linhas: list[str] = []
    for i, (_, video) in enumerate(videos):
        d = duracao(video)
        rotulos = ""
        for j, t in enumerate((0.0, d / 2, max(0.0, d - 0.1))):
            k = 3 * i + j
            entradas += ["-ss", f"{t:.2f}", "-i", str(video)]
            filtros.append(f"[{k}:v]scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:-1:-1,setsar=1,trim=end_frame=1[q{k}]")
            rotulos += f"[q{k}]"
        filtros.append(f"{rotulos}hstack=inputs=3[l{i}]")
        linhas.append(f"[l{i}]")
    if len(linhas) > 1:
        filtros.append("".join(linhas) + f"vstack=inputs={len(linhas)}[s]")
    else:
        filtros.append(f"{linhas[0]}null[s]")
    _ffmpeg_saida(*entradas, "-filter_complex", ";".join(filtros), "-map", "[s]", "-frames:v", "1", "-q:v", "3", str(saida))


def pontos_a_reconferir(estado: dict, projeto: Path) -> list[str]:
    """Só o lugar, em termos neutros: o inspetor não recebe o diagnóstico nem o que foi feito, para não enxergar o conserto que espera."""
    if not estado["versoes"]:
        return []
    arquivo = projeto / "qualidade" / f"v{estado['versoes'][-1]['v']}" / "parecer.json"
    if not arquivo.exists():
        return []
    defeitos = json.loads(arquivo.read_text(encoding="utf-8")).get("defeitos", [])
    return sorted({f"{d['plano']}: {d['onde']}" for d in defeitos if d["severidade"] in REPROVA})


def escrever_brief(projeto: Path, plano: dict, versao: int, final: Path, usados: dict, alertas: list[dict], reconferir: list[str],
                  audio: dict | None = None) -> Path:
    pasta = projeto / "qualidade" / f"v{versao}"
    ev = pasta / "evidencias"
    linhas = [f"# Inspeção: {plano.get('titulo', projeto.name)} (v{versao})", "",
              f"Vídeo montado: `{final}`", f"Folha de continuidade (início, meio e fim de cada plano, um por linha): `{ev / 'continuidade.jpg'}`",
              f"Grade do vídeo montado (1 quadro/s): `{ev / 'final.jpg'}`", "", "## O que não pode mudar entre os planos (bíblia)", ""]
    linhas += [f"- **{k}**: {v}" for k, v in plano.get("biblia", {}).items()] or ["- (não informado)"]
    linhas += ["", f"## Planos (grade: {GRADE_FPS} quadros/s, da esquerda para a direita; quadros nativos: q001 = 0,00 s, +{1 / QUADROS_FPS:.2f} s por arquivo)", ""]
    for p in plano["planos"]:
        arquivo = usados[p["id"]]
        linhas += [f"### {p['id']}", f"- Deve mostrar: {p.get('intencao', '(não informado)')}", f"- Arquivo: `{projeto / arquivo}` ({duracao(projeto / arquivo):.2f} s)",
                   f"- Grade: `{ev / ('grade_' + p['id'] + '.jpg')}`", f"- Quadros nativos: `{ev / 'quadros' / p['id']}`", ""]
    linhas += ["## Alertas das medições (responda todos: defeito ou falso alarme)", ""]
    linhas += [f"- `{a['id']}`: {a['texto']}" for a in alertas] or ["- nenhum"]
    linhas += ["", "## Som do vídeo montado (medições: ninguém ouve)", ""]
    if audio:
        linhas += [f"- RMS por segundo (dB): {audio['rms_por_segundo']}", f"- Volume: {audio.get('lufs')} LUFS; pico {audio.get('pico_dbtp')} dBTP; LRA {audio.get('lra')}"]
    else:
        linhas += ["- sem faixa de áudio"]
    linhas += ["", "## Pontos a reconferir (responda todos: resolvido, persiste ou nao_visivel)", ""]
    linhas += [f"- {r}" for r in reconferir] or ["- nenhum"]
    linhas += ["", "## Recortes", "", f"Grave em `{ev / 'recortes'}`, com:", "```",
               f"\"{Path(sys.executable).as_posix()}\" \"{Path(__file__).resolve().as_posix()}\" recorte <arquivo do plano> --de <s> --ate <s> --caixa x,y,largura,altura "
               f"--saida \"{(ev / 'recortes').as_posix()}/<nome>.jpg\"",
               "```", ""]
    destino = pasta / "brief.md"
    destino.write_text("\n".join(linhas), encoding="utf-8")
    return destino


def gerar_evidencias(projeto: Path, video: Path) -> Path:
    projeto = projeto.resolve()  # o brief vai para um subagente: caminho absoluto não depende da pasta em que ele roda
    plano, estado = carregar_plano(projeto), ler_estado(projeto)
    if estado["versoes"] and not estado["versoes"][-1].get("registrada"):
        raise SystemExit(f"a v{estado['versoes'][-1]['v']} ainda não tem parecer registrado")
    # Sem trava de "encerrado": inspecionar não gasta, e a melhor combinação de takes ainda precisa ser vista depois que o loop para
    final = video if video.is_absolute() else projeto / video
    if not final.exists():
        raise SystemExit(f"{final} não existe (se foi para a nuvem: kids_story_factory cloud-restore --extra clipes/{projeto.name})")
    versao = len(estado["versoes"])
    ev = projeto / "qualidade" / f"v{versao}" / "evidencias"
    if ev.exists():
        shutil.rmtree(ev)
    (ev / "recortes").mkdir(parents=True)
    usados: dict[str, str] = {}
    alertas: list[dict] = []
    for p in plano["planos"]:
        take = melhor_take(estado, p["id"])
        if not take:
            raise SystemExit(f"o plano '{p['id']}' não tem take")
        arquivo = projeto / take["arquivo"]
        if not arquivo.exists():
            raise SystemExit(f"{arquivo} não existe (se foi para a nuvem: kids_story_factory cloud-restore --extra clipes/{projeto.name})")
        usados[p["id"]] = take["arquivo"]
        grade(arquivo, ev / f"grade_{p['id']}.jpg")
        quadros_nativos(arquivo, ev / "quadros" / p["id"])
        alertas += alertas_de_plano(p["id"], medir_video(arquivo), p.get("movimento"))
    folha_de_continuidade([(i, projeto / a) for i, a in usados.items()], ev / "continuidade.jpg")
    grade(final, ev / "final.jpg", fps=1)
    audio = medir_audio(final)
    alertas += alertas_do_final(medir_video(final), audio, len(plano["planos"]))
    estado["versoes"].append({"v": versao, "video": str(final.relative_to(projeto)).replace("\\", "/") if final.is_relative_to(projeto) else str(final),
                              "takes": usados, "alertas": alertas, "audio": audio, "registrada": False, "pontos": None, "aprovado": None})
    brief = escrever_brief(projeto, plano, versao, final, usados, alertas, pontos_a_reconferir({"versoes": estado["versoes"][:-1]}, projeto), audio)
    gravar_estado(projeto, estado)
    return brief


# --- Parecer e portão -------------------------------------------------------------------------------------------------------------

def validar_parecer(parecer: dict, plano: dict, alertas: list[dict], reconferir: list[str], base: Path | None = None) -> list[str]:
    """Parecer sem prova não entra: plano sem recorte em resolução nativa é plano não olhado, e é assim que um defeito pequeno passa despercebido."""
    erros: list[str] = []
    ids = [p["id"] for p in plano["planos"]]
    vistos = {p.get("id"): p for p in parecer.get("planos", [])}
    for i in ids:
        visto = vistos.get(i)
        if not visto:
            erros.append(f"plano '{i}' não foi inspecionado")
            continue
        if not visto.get("zonas_conferidas"):
            erros.append(f"plano '{i}': faltam as zonas_conferidas")
        if not visto.get("recortes"):
            erros.append(f"plano '{i}': sem recorte em resolução nativa")
        elif base is not None:
            erros += [f"plano '{i}': recorte {r} não existe" for r in visto["recortes"] if not (base / r).exists()]
    for n, d in enumerate(parecer.get("defeitos", []), 1):
        nome = f"defeito {n}"
        if d.get("plano") not in (*ids, MONTAGEM):
            erros.append(f"{nome}: plano desconhecido {d.get('plano')!r}")
        if d.get("categoria") not in CATEGORIAS:
            erros.append(f"{nome}: categoria desconhecida {d.get('categoria')!r}")
        if d.get("severidade") not in PESOS:
            erros.append(f"{nome}: severidade desconhecida {d.get('severidade')!r}")
        for campo in ("onde", "o_que_se_ve", "evidencia"):
            if not d.get(campo):
                erros.append(f"{nome}: falta {campo}")
        if not isinstance(d.get("inicio"), (int, float)) or not isinstance(d.get("fim"), (int, float)):
            erros.append(f"{nome}: inicio e fim precisam ser números")
    respondidos = {a.get("id") for a in parecer.get("alertas", []) if a.get("conclusao") in ("defeito", "falso_alarme") and a.get("motivo")}
    erros += [f"alerta sem resposta: {a['id']}" for a in alertas if a["id"] not in respondidos]
    rechecados = {r.get("ponto") for r in parecer.get("rechecagem", []) if r.get("resultado") in ("resolvido", "persiste", "nao_visivel")}
    erros += [f"ponto sem reconferência: {r}" for r in reconferir if r not in rechecados]
    return erros


def pontuar(defeitos: list[dict]) -> dict:
    por_plano: dict[str, int] = {}
    contagem = dict.fromkeys(PESOS, 0)
    for d in defeitos:
        por_plano[d["plano"]] = por_plano.get(d["plano"], 0) + PESOS[d["severidade"]]
        contagem[d["severidade"]] += 1
    return {"pontos": sum(por_plano.values()), "por_plano": por_plano, "contagem": contagem, "aprovado": not any(contagem[s] for s in REPROVA)}


def sem_progresso(versoes: list[dict]) -> bool:
    """Duas rodadas seguidas sem baixar os pontos: gastar mais não vai resolver."""
    julgadas = [v["pontos"] for v in versoes if v.get("registrada")]
    return len(julgadas) >= 3 and julgadas[-1] >= julgadas[-2] >= julgadas[-3]


def registrar_parecer(projeto: Path, arquivo: Path) -> dict:
    plano, estado = carregar_plano(projeto), ler_estado(projeto)
    if not estado["versoes"] or estado["versoes"][-1].get("registrada"):
        raise SystemExit("não há versão aguardando parecer: rode evidencias antes")
    versao = estado["versoes"][-1]
    parecer = json.loads(arquivo.read_text(encoding="utf-8"))
    reconferir = pontos_a_reconferir({"versoes": estado["versoes"][:-1]}, projeto)
    erros = validar_parecer(parecer, plano, versao["alertas"], reconferir, base=projeto / "qualidade" / f"v{versao['v']}" / "evidencias" / "recortes")
    if erros:
        raise SystemExit("Parecer recusado; devolva ao inspetor:\n- " + "\n- ".join(erros))
    conta = pontuar(parecer.get("defeitos", []))
    destino = projeto / "qualidade" / f"v{versao['v']}" / "parecer.json"
    if arquivo.resolve() != destino.resolve():
        destino.write_text(json.dumps(parecer, ensure_ascii=False, indent=1), encoding="utf-8")
    versao.update(registrada=True, pontos=conta["pontos"], aprovado=conta["aprovado"], contagem=conta["contagem"])
    for plano_id, take_arq in versao["takes"].items():
        for take in estado["takes"].get(plano_id, []):
            if take["arquivo"] == take_arq:
                take["pontos"] = conta["por_plano"].get(plano_id, 0)
    if estado["rodadas"]:
        estado["rodadas"][-1]["fechada"] = True
    if conta["aprovado"]:
        estado["encerrado"] = "aprovado"
    elif len(estado["rodadas"]) >= MAX_RODADAS:
        estado["encerrado"] = "limite_de_rodadas"
    elif sem_progresso(estado["versoes"]) or estado.get("encerrado"):
        estado["encerrado"] = estado.get("encerrado") or "sem_progresso"
    gravar_estado(projeto, estado)
    return conta


def defeitos_de(projeto: Path, versao: int) -> list[dict]:
    arquivo = projeto / "qualidade" / f"v{versao}" / "parecer.json"
    return json.loads(arquivo.read_text(encoding="utf-8")).get("defeitos", []) if arquivo.exists() else []


def abrir_rodada(projeto: Path, alvos: dict[str, str], motivo: str) -> int:
    estado = ler_estado(projeto)
    if estado.get("encerrado"):
        raise SystemExit(f"o loop já terminou ({estado['encerrado']})")
    if not estado["versoes"] or not estado["versoes"][-1].get("registrada"):
        raise SystemExit("só se abre rodada depois de um parecer registrado")
    if estado["rodadas"] and not estado["rodadas"][-1].get("fechada"):
        raise SystemExit(f"a rodada {estado['rodadas'][-1]['n']} ainda está aberta")
    if len(estado["rodadas"]) >= MAX_RODADAS:
        raise SystemExit(f"limite de {MAX_RODADAS} rodadas atingido")
    v = estado["versoes"][-1]["v"]
    atuais = defeitos_de(projeto, v)
    reprovados = {d["plano"] for d in atuais if d["severidade"] in REPROVA}
    if not alvos:
        raise SystemExit("informe os alvos da rodada")
    for alvo, estrategia in alvos.items():
        if alvo not in reprovados:
            raise SystemExit(f"'{alvo}' não está reprovado na v{v}: plano aprovado fica travado (reprovados: {sorted(reprovados)})")
        if estrategia not in ESTRATEGIAS:
            raise SystemExit(f"estratégia '{estrategia}' desconhecida (use {ESTRATEGIAS})")
        if estado["rodadas"]:
            antes = estado["rodadas"][-1]
            persiste = {d["categoria"] for d in atuais if d["plano"] == alvo} & {d["categoria"] for d in defeitos_de(projeto, v - 1) if d["plano"] == alvo}
            if persiste and antes["alvos"].get(alvo) == estrategia:
                raise SystemExit(f"'{alvo}': {sorted(persiste)} persistiu com '{estrategia}' na rodada {antes['n']}: troque de estratégia, não insista")
    n = len(estado["rodadas"]) + 1
    estado["rodadas"].append({"n": n, "alvos": alvos, "motivo": motivo, "aberta_em": datetime.now(timezone.utc).isoformat(timespec="seconds"), "fechada": False})
    gravar_estado(projeto, estado)
    return n


def resumo(projeto: Path) -> str:
    plano, estado = carregar_plano(projeto), ler_estado(projeto)
    linhas = [f"{plano.get('titulo', projeto.name)}: rodadas {len(estado['rodadas'])}/{MAX_RODADAS} | gasto US$ {estado['gasto_usd']:.2f}"
              f" de US$ {plano.get('orcamento_usd', 0):.2f} | situação: {estado.get('encerrado') or 'em andamento'}"]
    for v in estado["versoes"]:
        linhas.append(f"  v{v['v']}: {v['video']} | {v.get('pontos')} pontos | {v.get('contagem', 'aguardando parecer')} | aprovado: {v.get('aprovado')}")
    julgadas = [v for v in estado["versoes"] if v.get("registrada")]
    if julgadas:
        melhor = min(reversed(julgadas), key=lambda v: v["pontos"])
        linhas.append(f"  melhor versão: v{melhor['v']} ({melhor['video']})")
        for d in defeitos_de(projeto, melhor["v"]):
            linhas.append(f"    [{d['severidade']}] {d['plano']} {d['inicio']}-{d['fim']} s, {d['onde']}: {d['o_que_se_ve']}")
    for p in plano["planos"]:
        take = melhor_take(estado, p["id"])
        linhas.append(f"  plano {p['id']}: melhor take {take['arquivo'] if take else '(nenhum)'}")
    return "\n".join(linhas)


# --- Avaliação do próprio inspetor ------------------------------------------------------------------------------------------------

def avaliar_inspetor(parecer: dict, casos: dict) -> dict:
    """Mede o inspetor contra defeitos já conhecidos. Rodar depois de mudar o agente: inspetor que afrouxa aprova vídeo ruim sem ninguém notar."""
    achados, perdidos = [], []
    for caso in casos["defeitos"]:
        acertou = any(d.get("plano") == caso["plano"] and d.get("categoria") in caso["categorias"] and d.get("severidade") in caso["severidades"]
                      and d.get("inicio", 0) <= caso["fim"] and d.get("fim", 0) >= caso["inicio"] for d in parecer.get("defeitos", []))
        (achados if acertou else perdidos).append(caso["id"])
    total = len(casos["defeitos"])
    return {"achados": achados, "perdidos": perdidos, "cobertura": round(len(achados) / total, 2) if total else 1.0}


# --- Linha de comando -------------------------------------------------------------------------------------------------------------

def _alvos(texto: str) -> dict[str, str]:
    alvos: dict[str, str] = {}
    for parte in filter(None, texto.split(",")):
        if "=" not in parte:
            raise SystemExit(f"use plano=estrategia (recebi {parte!r}); estratégias: {ESTRATEGIAS}")
        plano_id, estrategia = parte.split("=", 1)
        alvos[plano_id.strip()] = estrategia.strip()
    return alvos


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="comando", required=True)
    s = sub.add_parser("evidencias")
    s.add_argument("projeto", type=Path)
    s.add_argument("--video", type=Path, required=True)
    s = sub.add_parser("recorte")
    s.add_argument("video", type=Path)
    s.add_argument("--de", type=float, required=True)
    s.add_argument("--ate", type=float, required=True)
    s.add_argument("--caixa", required=True, help="x,y,largura,altura em pixels do vídeo")
    s.add_argument("--saida", type=Path, required=True)
    s.add_argument("--fps", type=int, default=4)
    s = sub.add_parser("registrar")
    s.add_argument("projeto", type=Path)
    s.add_argument("parecer", type=Path)
    s = sub.add_parser("abrir-rodada")
    s.add_argument("projeto", type=Path)
    s.add_argument("--alvos", required=True, help=f"plano=estrategia,...; estratégias: {ESTRATEGIAS}")
    s.add_argument("--motivo", required=True)
    s = sub.add_parser("status")
    s.add_argument("projeto", type=Path)
    s = sub.add_parser("avaliar-inspetor")
    s.add_argument("parecer", type=Path)
    s.add_argument("casos", type=Path)
    a = ap.parse_args(argv)

    if a.comando == "evidencias":
        print(f"Brief do inspetor: {gerar_evidencias(a.projeto, a.video)}")
    elif a.comando == "recorte":
        x, y, largura, altura = (int(v) for v in a.caixa.split(","))
        print(recorte(a.video, a.de, a.ate, (x, y, largura, altura), a.saida, a.fps))
    elif a.comando == "registrar":
        conta = registrar_parecer(a.projeto, a.parecer)
        print(f"{'APROVADO' if conta['aprovado'] else 'REPROVADO'}: {conta['pontos']} pontos, {conta['contagem']}, por plano {conta['por_plano']}")
        print(resumo(a.projeto))
    elif a.comando == "abrir-rodada":
        print(f"Rodada {abrir_rodada(a.projeto, _alvos(a.alvos), a.motivo)} de {MAX_RODADAS} aberta.")
    elif a.comando == "status":
        print(resumo(a.projeto))
    else:
        nota = avaliar_inspetor(json.loads(a.parecer.read_text(encoding="utf-8")), json.loads(a.casos.read_text(encoding="utf-8")))
        print(json.dumps(nota, ensure_ascii=False, indent=1))
        return 0 if not nota["perdidos"] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
