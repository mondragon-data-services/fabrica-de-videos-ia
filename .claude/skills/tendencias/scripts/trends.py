"""Coleta os assuntos em alta (Google Trends + Google Notícias) para a pesquisa de pautas.

Só biblioteca padrão; não precisa de chave. Uso:

    python trends.py                       # Brasil + mundo, nichos do canal (../nichos.txt)
    python trends.py --geo BR US PT        # países do Google Trends
    python trends.py --topic "docker" --topic "energia solar"
    python trends.py --json                # saída em JSON (para o agente cruzar os dados)

Os feeds do Google Notícias são de uso pessoal/não comercial: aqui servem só para ler manchetes e
decidir pauta — nunca republique o texto das notícias.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

HT = "{https://trends.google.com/trending/rss}"
USER_AGENT = "Mozilla/5.0 (pesquisa de pautas; uso interno)"
TIMEOUT = 20

# Países que representam "o mundo" no Google Trends (não existe feed global).
DEFAULT_GEOS = ["BR", "US", "GB", "PT"]

# Nichos do canal: um por linha em ../nichos.txt (linhas com # são comentário). Edite esse arquivo com os assuntos do SEU canal.
NICHOS_ARQUIVO = Path(__file__).resolve().parents[1] / "nichos.txt"
NICHOS_PADRAO = ["inteligência artificial", "ciência e tecnologia"]


def nichos_do_canal() -> list[str]:
    if NICHOS_ARQUIVO.exists():
        linhas = [ln.strip() for ln in NICHOS_ARQUIVO.read_text(encoding="utf-8").splitlines()]
        nichos = [ln for ln in linhas if ln and not ln.startswith("#")]
        if nichos:
            return nichos
    return NICHOS_PADRAO


NEWS_EDITIONS = {
    "BR": "hl=pt-BR&gl=BR&ceid=BR:pt-419",
    "US": "hl=en-US&gl=US&ceid=US:en",
}


def fetch(url: str) -> ET.Element:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 - URLs fixas do Google
        return ET.fromstring(response.read())


def trending_searches(geo: str) -> list[dict]:
    root = fetch(f"https://trends.google.com/trending/rss?geo={geo}")
    items = []
    for item in root.iter("item"):
        news = [
            {
                "title": (n.findtext(f"{HT}news_item_title") or "").strip(),
                "source": (n.findtext(f"{HT}news_item_source") or "").strip(),
                "url": (n.findtext(f"{HT}news_item_url") or "").strip(),
            }
            for n in item.findall(f"{HT}news_item")
        ]
        items.append({
            "term": (item.findtext("title") or "").strip(),
            "traffic": (item.findtext(f"{HT}approx_traffic") or "").strip(),
            "published": (item.findtext("pubDate") or "").strip(),
            "news": news,
        })
    return items


def news(query: str | None, edition: str, limit: int) -> list[dict]:
    params = NEWS_EDITIONS[edition]
    if query:
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}+when:7d&{params}"
    else:
        url = f"https://news.google.com/rss?{params}"
    root = fetch(url)
    items = []
    for item in list(root.iter("item"))[:limit]:
        items.append({
            "title": (item.findtext("title") or "").strip(),
            "source": (item.findtext("source") or "").strip(),
            "published": (item.findtext("pubDate") or "").strip(),
            "url": (item.findtext("link") or "").strip(),
        })
    return items


def collect(geos: list[str], topics: list[str], limit: int) -> dict:
    data: dict = {
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "trends": {}, "headlines": {}, "topics": {}, "errors": [],
    }
    for geo in geos:
        try:
            data["trends"][geo] = trending_searches(geo)[:limit]
        except Exception as exc:  # noqa: BLE001 - um feed fora do ar não derruba a coleta
            data["errors"].append(f"trends {geo}: {exc}")
    for edition in NEWS_EDITIONS:
        try:
            data["headlines"][edition] = news(None, edition, limit)
        except Exception as exc:  # noqa: BLE001
            data["errors"].append(f"manchetes {edition}: {exc}")
    for topic in topics:
        try:
            data["topics"][topic] = news(topic, "BR", min(limit, 8))
        except Exception as exc:  # noqa: BLE001
            data["errors"].append(f"tema {topic}: {exc}")
    return data


def as_markdown(data: dict) -> str:
    lines = [f"# Assuntos em alta — coleta de {data['collected_at']}", ""]
    for geo, items in data["trends"].items():
        lines += [f"## Google Trends — {geo}", ""]
        for item in items:
            first = item["news"][0] if item["news"] else None
            context = f" — {first['title']} ({first['source']})" if first else ""
            lines.append(f"- **{item['term']}** ({item['traffic']} buscas){context}")
        lines.append("")
    for edition, items in data["headlines"].items():
        lines += [f"## Manchetes — Google Notícias {edition}", ""]
        lines += [f"- {item['title']}" for item in items]
        lines.append("")
    for topic, items in data["topics"].items():
        lines += [f"## Nicho: {topic} (últimos 7 dias)", ""]
        lines += [f"- {item['title']} — {item['published'][:16]}" for item in items] or ["- (nada encontrado)"]
        lines.append("")
    if data["errors"]:
        lines += ["## Fontes que falharam", ""] + [f"- {error}" for error in data["errors"]] + [""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Assuntos em alta no Brasil e no mundo.")
    parser.add_argument("--geo", nargs="+", default=DEFAULT_GEOS, help="países do Google Trends (ex.: BR US)")
    parser.add_argument("--topic", action="append", help="nicho a pesquisar no Google Notícias (repetível)")
    parser.add_argument("--limit", type=int, default=15, help="itens por lista")
    parser.add_argument("--json", action="store_true", help="saída em JSON")
    args = parser.parse_args()

    data = collect([g.upper() for g in args.geo], args.topic or nichos_do_canal(), args.limit)
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else as_markdown(data))
    return 0 if data["trends"] or data["headlines"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
