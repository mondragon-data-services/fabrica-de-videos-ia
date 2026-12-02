"""Monta o index.html (HyperFrames) de um clipe vertical 9:16 (1080×1920): PONTO DE PARTIDA simples para você trocar pelas suas cenas.

O que já vem pronto:
- uma cena por segmento do roteiro (cor de fundo + título opcional `"tela"` no segmento do roteiro.json);
- legenda sincronizada com a voz (trechos do producao/linha.json);
- convite CURTIR · SEGUIR · INSCREVER-SE no começo (curto, só visual) e no fim;
- chamada do serviço no fim, SÓ se você preencher CHAMADA_SERVICO (deixe vazio em conteúdo infantil, de família ou eleitoral);
- texto fora das zonas da interface do Reels/Shorts (~210 px no topo, ~400 px embaixo).

Uso: python producao/montar_video.py     (sem custo; precisa de producao/linha.json e assets/audio_mix.wav)
Depois: npm run check && npm run render -- -o renders/<nome>.mp4
"""
from __future__ import annotations

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
W, H = 1080, 1920

# ── personalize aqui ─────────────────────────────────────────────────────────────────────────────────────────────
MARCA = "SUA MARCA"                       # selo pequeno no topo
PERFIL = "@seu_perfil"                    # aparece na tela final
CHAMADA_SERVICO = ""                      # ex.: "Quer vídeos assim na sua empresa? Me chama no direct"; vazio = não aparece
FONTES_RODAPE = ""                        # ex.: "Fontes: IBGE (2026) e Anvisa" — crédito curto na tela, se o vídeo usa números
CORES = ["#0F2A36", "#1B3A4B", "#22313F", "#2B2D42"]  # um fundo por cena (repete em ciclo)
DESTAQUE = "#F2B35B"
# ────────────────────────────────────────────────────────────────────────────────────────────────────────────────

CSS = f"""
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{margin:0;width:{W}px;height:{H}px;overflow:hidden;background:#081820}}
#root{{position:relative;width:100%;height:100%;overflow:hidden;font-family:"Montserrat","Segoe UI",Arial,sans-serif;color:#fff}}
.cena{{position:absolute;inset:0;opacity:0}}
.selo{{position:absolute;left:60px;top:230px;padding:10px 22px;border-radius:999px;background:rgba(255,255,255,.1);
  border:2px solid rgba(255,255,255,.2);font-weight:800;font-size:26px;letter-spacing:.1em}}
.tela{{position:absolute;left:60px;right:60px;top:560px;font-weight:900;font-size:92px;line-height:1.05;letter-spacing:-.02em;opacity:0}}
.tela b{{color:{DESTAQUE}}}
.cap{{position:absolute;left:60px;right:60px;top:1330px;text-align:center;font-weight:800;font-size:54px;line-height:1.2;opacity:0;
  text-shadow:0 4px 18px rgba(0,0,0,.45)}}
.cta{{position:absolute;left:0;right:0;display:flex;justify-content:center;gap:18px;opacity:0}}
.pill{{padding:16px 30px;border-radius:999px;font-weight:900;font-size:34px;letter-spacing:.04em}}
.like{{background:#2D7FF9}}.seg{{background:#0095F6}}.ins{{background:#E62117}}
.fim{{position:absolute;inset:0;opacity:0;background:#081820}}
.fim .big{{position:absolute;left:60px;right:60px;top:560px;text-align:center;font-weight:900;font-size:96px}}
.fim .perfil{{position:absolute;left:60px;right:60px;top:980px;text-align:center;font-weight:800;font-size:44px;color:{DESTAQUE}}}
.fim .serv{{position:absolute;left:60px;right:60px;top:1070px;text-align:center;font-weight:700;font-size:38px;line-height:1.3;opacity:.9}}
.fonte{{position:absolute;left:60px;right:60px;top:1488px;text-align:center;font-weight:600;font-size:24px;color:rgba(255,255,255,.75)}}
"""


def cta(id_: str, top: int) -> str:
    return (f'<div class="cta" id="{id_}" style="top:{top}px"><div class="pill like">👍 CURTIR</div>'
            f'<div class="pill seg">SEGUIR</div><div class="pill ins">INSCREVER-SE</div></div>')


def main() -> None:
    linha = json.loads((ROOT / "producao" / "linha.json").read_text(encoding="utf-8"))
    roteiro = json.loads((ROOT / "producao" / "roteiro.json").read_text(encoding="utf-8"))
    telas = {s["id"]: s.get("tela", "") for s in roteiro["segmentos"]}
    total, segs = linha["total"], linha["segmentos"]
    corpo, legendas, js = [], [], []  # ordem das camadas: cenas < tela final < legendas e selo

    def entra(sel: str, t: float, de: str = "y:24", dur: float = .45) -> None:
        js.append(f'tl.fromTo("{sel}",{{opacity:0,{de}}},{{opacity:1,y:0,x:0,scale:1,duration:{dur},ease:"power3.out"}},{t:.3f});')

    def sai(sel: str, t: float) -> None:
        js.append(f'tl.to("{sel}",{{opacity:0,duration:.25}},{t:.3f});')

    for i, s in enumerate(segs):
        ini = 0.0 if i == 0 else s["ini"] - .15
        fim = segs[i + 1]["ini"] - .15 if i + 1 < len(segs) else total
        corpo.append(f'<div class="cena" id="c{i}" style="background:{CORES[i % len(CORES)]}">'
                     + (f'<div class="tela" id="t{i}">{telas.get(s["id"], "")}</div>' if telas.get(s["id"]) else "") + "</div>")
        js.append(f'tl.fromTo("#c{i}",{{opacity:0}},{{opacity:1,duration:.3}},{ini:.3f});')
        if telas.get(s["id"]):
            entra(f"#t{i}", ini + .2, "y:40", .6)
        if i + 1 < len(segs):
            sai(f"#c{i}", fim)
        for k, c in enumerate(s["chunks"]):
            legendas.append(f'<div class="cap" id="cap{i}_{k}" data-layout-allow-overlap>{html.escape(c["texto"])}</div>')
            entra(f"#cap{i}_{k}", c["ini"], "y:12", .2)
            sai(f"#cap{i}_{k}", c["fim"])

    legendas.append(f'<div class="selo">{html.escape(MARCA)}</div>')
    # convite do começo: curto e só visual, logo depois do gancho
    legendas.append(cta("cta_ini", 1080))
    entra("#cta_ini", 1.2, "scale:.85")
    sai("#cta_ini", 4.6)
    # tela final: durante o último segmento
    t_fim = segs[-1]["ini"]
    corpo.append('<div class="fim" id="fim"><div class="big">Gostou?</div>' + cta("cta_fim", 820).replace('class="cta"', 'class="cta" style="opacity:1"', 1)
                 + f'<div class="perfil">{html.escape(PERFIL)}</div>'
                 + (f'<div class="serv" id="serv">{html.escape(CHAMADA_SERVICO)}</div>' if CHAMADA_SERVICO else "") + "</div>")
    js.append(f'tl.fromTo("#fim",{{opacity:0}},{{opacity:1,duration:.4}},{t_fim:.3f});')
    entra("#cta_fim", t_fim + .3, "scale:.85")
    if CHAMADA_SERVICO:
        entra("#serv", t_fim + 1.2)
    if FONTES_RODAPE:
        legendas.append(f'<div class="fonte" id="rod">{html.escape(FONTES_RODAPE)}</div>')
        entra("#rod", .1, "y:0", .3)

    pagina = f"""<!doctype html>
<html lang="pt-BR">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <title>{html.escape(roteiro.get("titulo", "clipe"))}</title>
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
    <style>{CSS}</style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{total}" data-width="{W}" data-height="{H}">
      <audio id="mix" src="assets/audio_mix.wav" data-start="0" data-duration="{total}" data-track-index="0" data-volume="1"></audio>
{chr(10).join(corpo + legendas)}
    </div>
    <script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{ paused: true }});
{chr(10).join(js)}
tl.to({{}}, {{ duration: {total} }}, 0);
window.__timelines["main"] = tl;
    </script>
  </body>
</html>
"""
    (ROOT / "index.html").write_text(pagina, encoding="utf-8")
    print("index.html:", total, "s;", len(segs), "cenas")


if __name__ == "__main__":
    main()
