"""Cataloga as trilhas que os clipes já pagaram (Eleven Music) em `biblioteca.json`, para reaproveitar em vídeos de assunto parecido.

Uso: python clipes/_musica/catalogar.py        (sem custo; refaz as medidas e mantém o que foi escrito à mão: moods, assuntos, notas)

Cada trilha vira uma entrada: arquivo, duração, andamento (bpm), tom, "receita" (os estilos pedidos ao gerar), partes (intro/miolo/final, tiradas do plano de geração),
loudness e tags de assunto. Várias trilhas com a MESMA receita aparecem agrupadas: pagar de novo a mesma receita é o desperdício que esta biblioteca evita.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import laco  # noqa: E402

CLIPES = Path(__file__).resolve().parents[1]
BIBLIOTECA = Path(__file__).resolve().parent / "biblioteca.json"
CREDITOS_POR_SEGUNDO = 13.75      # medido em 20/10/2026: music_v2, 5.303 créditos / 385,7 s
USD_POR_MIL_CREDITOS = 0.364      # taxa efetiva medida pelo projeto (settings.yaml)

FORMATO = ("Gerado por catalogar.py a partir de clipes/<clipe>/assets/bgm*.mp3 (trilhas originais que você gerou). Cada faixa: id, arquivo "
           "(relativo a clipes/), origem, duracao_s, bpm_pedido, bpm_medido, tom, receita (estilos pedidos ao gerar), partes "
           "[{rotulo, ini, fim}], lufs, voz_por_cima, custo estimado, tags e notas (editáveis à mão: catalogar.py preserva), licenca, receita_id.")

# palavras da receita -> tags de assunto (editável à mão no JSON depois)
TAGS = [
    ("business explainer", ["explicativo", "tecnologia", "IA", "negócios", "dados", "lançamento"]),
    ("tech explainer", ["explicativo", "tecnologia", "IA", "lançamento"]),
    ("curious explainer", ["didático", "tutorial", "história", "curiosidade", "tecnologia"]),
    ("do-it-yourself tutorial", ["tutorial", "como fazer", "didático", "casa", "automotivo", "passo a passo"]),
    ("countdown", ["ranking", "contagem regressiva", "carros", "dados", "números"]),
    ("hopeful groove", ["saúde", "alerta", "prevenção", "esperança", "serviço público"]),
    ("football", ["esporte", "futebol", "emoção", "épico"]),
    ("orchestral", ["emoção", "épico", "esporte"]),
]


def receita_de(plano: dict) -> tuple[str, list[str]]:
    chunks = plano.get("chunks", [])
    meio = chunks[1] if len(chunks) > 1 else (chunks[0] if chunks else {})
    estilos = meio.get("positive_styles", [])
    # a receita é a base do miolo: tira só os estilos que variam de trecho para trecho
    return ", ".join(estilos[:9]), estilos


def partes_do_plano(plano: dict) -> list[dict]:
    t, out = 0.0, []
    for c in plano.get("chunks", []):
        d = c["duration_ms"] / 1000
        out.append({"rotulo": c.get("text", ""), "ini": round(t, 2), "fim": round(t + d, 2)})
        t += d
    return out


def acha_musica_json(arq: Path) -> Path | None:
    base = arq.parent.parent  # <clipe>/ ou <clipe>/<sub>/
    for cand in (base / "producao" / "musica.json", base / "producao" / "musica_loop.json"):
        if cand.exists():
            return cand
    return None


def faixas() -> list[Path]:
    achadas = sorted(CLIPES.glob("*/assets/bgm*.mp3")) + sorted(CLIPES.glob("*/*/assets/bgm*.mp3"))
    # trilha DERIVADA da biblioteca (tem `musica_biblioteca.json` ao lado) não é original: não entra de novo no catálogo
    return [a for a in achadas if not a.parent.parent.name.startswith("_")
            and not (a.name == "bgm.mp3" and (a.parent.parent / "producao" / "musica_biblioteca.json").exists())]


def entrada(arq: Path) -> dict:
    rel = arq.relative_to(CLIPES).as_posix()
    clipe = rel.split("/assets/")[0]
    mj = acha_musica_json(arq)
    plano = json.loads(mj.read_text(encoding="utf-8")).get("plano", {}) if mj else {}
    loop = arq.parent.parent / "producao" / "musica_loop.json"
    if "bgm_base_120s" in arq.name and loop.exists():  # trilha-base de 120 s gerada para virar laço: o plano dela fica em musica_loop.json
        plano = json.loads(loop.read_text(encoding="utf-8")).get("plano", {})
    receita, estilos = receita_de(plano) if plano else ("", [])
    partes = partes_do_plano(plano)
    x = laco.ler(arq)
    dur = round(len(x) / laco.SR, 1)
    env, fs = laco.envelope(x)
    bpm_pedido = re.search(r"(\d+)\s*bpm", " ".join(estilos))
    tom = re.search(r"\b([A-G]#?\s(?:major|minor)(?:\sto\s[A-G]#?\s(?:major|minor))?)", " ".join(estilos))
    tags: list[str] = []
    for chave, t in TAGS:
        if chave in receita.lower() or chave in " ".join(estilos).lower():
            tags += [i for i in t if i not in tags]
    return {
        "id": clipe.replace("/", "-") + ("-base-120s" if "bgm_base_120s" in arq.name else ""),
        "arquivo": rel,
        "origem": clipe,
        "duracao_s": dur,
        "bpm_pedido": int(bpm_pedido.group(1)) if bpm_pedido else None,
        "bpm_medido": round(laco.andamento(env, fs), 1),
        "tom": tom.group(1) if tom else "",
        "receita": receita,
        "partes": partes,
        "lufs": laco.lufs(arq),
        "voz_por_cima": "voice-over" in " ".join(estilos),
        "custo_creditos_estimado": round(dur * CREDITOS_POR_SEGUNDO),
        "custo_usd_estimado": round(dur * CREDITOS_POR_SEGUNDO * USD_POR_MIL_CREDITOS / 1000, 2),
        "tags": tags,
        "notas": "",
        "licenca": "Gerada no Eleven Music (confira os termos atuais do seu plano antes de uso comercial)",
    }


def main() -> None:
    dados = json.loads(BIBLIOTECA.read_text(encoding="utf-8")) if BIBLIOTECA.exists() else {}
    antigo = {e["id"]: e for e in dados.get("faixas", [])}
    itens = []
    for arq in faixas():
        e = entrada(arq)
        if e["id"] in antigo:  # mantém o que foi escrito à mão
            for k in ("tags", "notas"):
                if antigo[e["id"]].get(k):
                    e[k] = antigo[e["id"]][k]
        itens.append(e)
        print(f'{e["id"]:48s} {e["duracao_s"]:6.1f}s  {e["bpm_pedido"] or "-"!s:>4} bpm (medido {e["bpm_medido"]:5.1f})  {e["lufs"]} LUFS')
    grupos: dict[str, list[dict]] = defaultdict(list)
    for e in itens:
        grupos[e["receita"] or "(sem receita registrada)"].append(e)
    for e in itens:
        e["receita_id"] = f"R{list(grupos).index(e['receita'] or '(sem receita registrada)') + 1}"
    BIBLIOTECA.write_text(json.dumps({"_formato": dados.get("_formato") or FORMATO, "atualizado_em": date.today().isoformat(), "faixas": itens}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\nReceitas repetidas (cada uma paga mais de uma vez):")
    for r, lst in grupos.items():
        if len(lst) > 1:
            seg = sum(e["duracao_s"] for e in lst)
            print(f'  {len(lst)} faixas, {seg:.0f} s, ~US$ {sum(e["custo_usd_estimado"] for e in lst):.2f}: {", ".join(e["origem"] for e in lst)}\n    receita: {r[:110]}')


if __name__ == "__main__":
    main()
