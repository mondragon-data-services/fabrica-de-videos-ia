"""Technical diagrams for documentaries (engines, aerodynamics, tyres, gauges, comparisons, flows).

Every diagram is drawn by code (inline SVG / HTML animated by the composition's GSAP timeline), so it is exact,
seek-safe and free. The motion-graphics planner only chooses the variant, its texts and its numbers (fact-checked in
motion_graphics.py); nothing here invents a figure. Fixed labels (stroke names, zone names) come from LABELS in the
narration language.

`build(oid, ov, t0, dur, out)` returns (markup, gsap code lines) for the overlay type "diagram"; `DIAGRAM_CSS` holds
the styles (ACCENT is replaced by the style's accent colour).
"""

from __future__ import annotations

import html
import math
from typing import Any

VARIANTS = ("engine_cycle", "airflow", "tire", "gauge", "bars", "flow")

LABELS: dict[str, dict[str, Any]] = {
    "pt": {"strokes": ["1 Admissão", "2 Compressão", "3 Explosão", "4 Escape"], "downforce": "DOWNFORCE",
           "downforce_sub": "o ar empurra o carro contra o chão", "contact": "Área de contato",
           "cold": "Frio", "ideal": "Ideal", "hot": "Quente", "temp": "Temperatura do pneu"},
    "en": {"strokes": ["1 Intake", "2 Compression", "3 Power", "4 Exhaust"], "downforce": "DOWNFORCE",
           "downforce_sub": "the air pushes the car onto the track", "contact": "Contact patch",
           "cold": "Cold", "ideal": "Ideal", "hot": "Hot", "temp": "Tyre temperature"},
    "es": {"strokes": ["1 Admisión", "2 Compresión", "3 Explosión", "4 Escape"], "downforce": "CARGA AERO",
           "downforce_sub": "el aire empuja el coche contra el suelo", "contact": "Zona de contacto",
           "cold": "Frío", "ideal": "Ideal", "hot": "Caliente", "temp": "Temperatura del neumático"},
}

DIAGRAM_CSS = """
    .dg { position: absolute; right: 60px; top: 60px; width: 980px; padding: 28px 38px 26px; border-radius: 26px;
      background: rgba(6,12,24,.9); border: 2px solid ACCENT; box-shadow: 0 24px 70px rgba(0,0,0,.65); }
    .dg-title { font-size: 46px; font-weight: 900; letter-spacing: .02em; text-transform: uppercase; }
    .dg-rule { width: 120px; height: 6px; border-radius: 3px; background: ACCENT; margin: 12px 0 8px; transform-origin: left center; }
    .dg-svg { display: block; width: 100%; height: auto; }
    .dg-sub { margin-top: 10px; font-size: 34px; color: #c9d4e3; }
    .dg-svg text { font-family: Arial, sans-serif; }
    .dg-bars { display: flex; flex-direction: column; gap: 22px; padding: 26px 0 14px; }
    .dg-row { display: flex; align-items: center; gap: 22px; }
    .dg-lab { width: 230px; font-size: 32px; font-weight: 800; }
    .dg-track { position: relative; flex: 1; height: 44px; border-radius: 10px; background: rgba(255,255,255,.08); }
    .dg-bar { position: absolute; left: 0; top: 0; bottom: 0; border-radius: 10px; background: #4aa3ff; transform-origin: left center; }
    .dg-bar.star { background: ACCENT; box-shadow: 0 0 26px ACCENT; }
    .dg-val { width: 190px; font-size: 32px; font-weight: 900; color: ACCENT; }
    .dg-flow { display: flex; align-items: stretch; gap: 0; padding: 28px 0 16px; }
    .dg-box { flex: 1; min-width: 0; padding: 22px 14px; border-radius: 16px; text-align: center; background: rgba(255,255,255,.07);
      border: 3px solid #56657c; }
    .dg-box.star { border-color: ACCENT; }
    .dg-box-l { font-size: 34px; font-weight: 900; line-height: 1.1; }
    .dg-box-s { margin-top: 8px; font-size: 24px; color: #c9d4e3; line-height: 1.15; }
    .dg-flow.v { flex-direction: column; padding: 20px 0 10px; }
    .dg-flow.v .dg-box { flex: none; display: flex; align-items: baseline; justify-content: space-between; gap: 24px;
      padding: 14px 26px; text-align: left; }
    .dg-flow.v .dg-box-s { margin-top: 0; font-size: 26px; text-align: right; }
    .dg-flow.v .dg-arrow { flex: none; height: 38px; transform: rotate(90deg); font-size: 34px; }
    .dg-arrow { flex: 0 0 60px; display: flex; align-items: center; justify-content: center; font-size: 46px; color: #56657c; }
"""


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _labels(ov: dict[str, Any]) -> dict[str, Any]:
    return LABELS.get(str(ov.get("_lang", "pt")).split("-")[0].lower(), LABELS["pt"])


def _nice_max(value: float) -> float:
    """Scale end of a gauge: the first 'round' number at least 15% above the value."""
    if value <= 0:
        return 1.0
    target = value * 1.15
    magnitude = 10 ** math.floor(math.log10(target))
    for step in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if step * magnitude >= target:
            return step * magnitude
    return 10 * magnitude


def _panel(oid: str, ov: dict[str, Any], inner: str) -> str:
    sub = f'<div class="dg-sub" id="{oid}-sub">{esc(ov["sub"])}</div>' if ov.get("sub") else ""
    return (f'<div class="dg" id="{oid}-p"><div class="dg-title" id="{oid}-tt">{esc(ov["title"])}</div>'
            f'<div class="dg-rule" id="{oid}-ru"></div>{inner}{sub}</div>')


def _common_js(oid: str, ov: dict[str, Any], t0: float, out: str) -> list[str]:
    js = [f'tl.fromTo("#{oid}-p",{{opacity:0,x:80}},{{opacity:1,x:0,duration:.55,ease:"power3.out"}},{t0});',
          f'tl.fromTo("#{oid}-ru",{{scaleX:0}},{{scaleX:1,duration:.6,ease:"power2.inOut"}},{t0 + .25:.3f});']
    if ov.get("sub"):
        js.append(f'tl.fromTo("#{oid}-sub",{{opacity:0,y:14}},{{opacity:1,y:0,duration:.45}},{t0 + .6:.3f});')
    js.append(f'tl.to("#{oid}-p",{{opacity:0,x:40,duration:.4}},{out});')
    return js


# ----------------------------------------------------------------------------- engine (four-stroke cycle)

def _engine(oid: str, ov: dict[str, Any], t0: float, dur: float) -> tuple[str, list[str]]:
    lab = _labels(ov)
    rows = "".join(f'<text id="{oid}-st{k}" x="540" y="{125 + k * 72}" font-size="34" font-weight="800" fill="#8794ab">'
                   f'{esc(name)}</text>' for k, name in enumerate(lab["strokes"]))
    svg = f'''<svg class="dg-svg" viewBox="0 0 780 500" aria-hidden="true">
      <rect x="285" y="50" width="210" height="300" rx="10" fill="#17233a" stroke="#56657c" stroke-width="4"/>
      <rect id="{oid}-gas" x="300" y="70" width="180" height="85" fill="#4aa3ff" fill-opacity=".75"/>
      <g id="{oid}-vi"><rect x="322" y="52" width="16" height="36" rx="3" fill="#dbe4f2"/><rect x="310" y="84" width="40" height="8" rx="3" fill="#dbe4f2"/></g>
      <g id="{oid}-ve"><rect x="442" y="52" width="16" height="36" rx="3" fill="#dbe4f2"/><rect x="430" y="84" width="40" height="8" rx="3" fill="#dbe4f2"/></g>
      <polygon id="{oid}-spark" points="390,74 400,98 420,100 404,112 410,134 390,122 370,134 376,112 360,100 380,98"
        fill="#fff3a8" stroke="#ffb020" stroke-width="3" opacity="0"/>
      <line id="{oid}-rod" x1="390" y1="175" x2="390" y2="350" stroke="#9fb0c8" stroke-width="16" stroke-linecap="round"/>
      <g id="{oid}-pis"><rect x="300" y="155" width="180" height="40" rx="6" fill="#dbe4f2"/>
        <rect x="300" y="166" width="180" height="4" fill="#7f8fb0"/><rect x="300" y="176" width="180" height="4" fill="#7f8fb0"/></g>
      <circle cx="390" cy="415" r="24" fill="#2a3140" stroke="#9fb0c8" stroke-width="6"/>
      <circle id="{oid}-pin" cx="390" cy="350" r="11" fill="ACCENT"/>
      {rows}
    </svg>'''
    hub_y, r, rod = 415, 65, 175
    cycles = max(1, min(3, int((dur - 1.2) // 4.8)))
    span = min(cycles * 4.8, max(2.4, dur - 1.2))
    js = [f'''{{
      const P = {{ a: 0 }}, $ = (s) => document.querySelector(s);
      const pis = $("#{oid}-pis"), rod = $("#{oid}-rod"), gas = $("#{oid}-gas"), pin = $("#{oid}-pin"),
            spark = $("#{oid}-spark"), vi = $("#{oid}-vi"), ve = $("#{oid}-ve");
      const cols = ["#4aa3ff", "#7f8fb0", "#ffb020", "#8b93a3"];
      const names = [0, 1, 2, 3].map((k) => $("#{oid}-st" + k));
      function paint(a) {{
        const s = Math.sin(a), c = Math.cos(a), py = {hub_y} - ({r} * c + Math.sqrt({rod} * {rod} - {r} * {r} * s * s));
        const top = py - 20, px = 390 + {r} * s, pyy = {hub_y} - {r} * c;
        const turns = a / Math.PI, stage = Math.floor(((turns % 4) + 4) % 4), frac = ((turns % 1) + 1) % 1;
        pis.setAttribute("transform", "translate(0," + (top - 155).toFixed(2) + ")");
        rod.setAttribute("y1", py.toFixed(2)); rod.setAttribute("x2", px.toFixed(2)); rod.setAttribute("y2", pyy.toFixed(2));
        pin.setAttribute("cx", px.toFixed(2)); pin.setAttribute("cy", pyy.toFixed(2));
        gas.setAttribute("height", Math.max(4, top - 70).toFixed(2)); gas.setAttribute("fill", cols[stage]);
        gas.setAttribute("fill-opacity", stage === 2 ? (0.95 - 0.35 * frac).toFixed(2) : "0.75");
        spark.setAttribute("opacity", stage === 2 && frac < 0.2 ? "1" : "0");
        vi.setAttribute("transform", "translate(0," + (stage === 0 ? 16 : 0) + ")");
        ve.setAttribute("transform", "translate(0," + (stage === 3 ? 16 : 0) + ")");
        names.forEach((el, k) => {{ el.setAttribute("fill", k === stage ? "ACCENT" : "#8794ab"); }});
      }}
      paint(0);
      tl.fromTo(P, {{ a: 0 }}, {{ a: 4 * Math.PI * {cycles}, duration: {span:.2f}, ease: "none", immediateRender: false,
        onUpdate: () => paint(P.a) }}, {t0 + .7:.3f});
    }}''']
    return svg, js


# ----------------------------------------------------------------------------- aerodynamics

def _airflow(oid: str, ov: dict[str, Any], t0: float, dur: float) -> tuple[str, list[str]]:
    lab = _labels(ov)
    flow = [("M 0 96 C 250 96 420 150 560 160 C 660 165 720 150 780 150", "#7fd1ff", 4),
            ("M 0 176 C 180 176 300 200 400 196 C 480 192 560 172 650 168 C 710 165 750 170 780 178", "#7fd1ff", 4),
            ("M 0 240 C 140 240 230 250 330 232 C 430 214 540 226 640 236 C 700 242 750 246 780 246", "#7fd1ff", 3),
            ("M 0 292 C 130 292 200 270 300 262 C 420 254 560 290 700 300 C 740 303 760 304 780 304", "#7fd1ff", 3),
            ("M 0 339 L 780 339", "#ffd400", 5)]
    lines = "".join(f'<path id="{oid}-f{k}" d="{d}" fill="none" stroke="{c}" stroke-width="{w}" stroke-linecap="round" '
                    f'stroke-dasharray="26 20" opacity=".9"/>' for k, (d, c, w) in enumerate(flow))
    big = (f'<g id="{oid}-big"><rect x="20" y="28" width="250" height="70" rx="14" fill="rgba(0,0,0,.6)" stroke="ACCENT" '
           f'stroke-width="3"/><text x="145" y="78" text-anchor="middle" font-size="46" font-weight="900" fill="ACCENT">'
           f'{esc(ov["big"])}</text></g>') if ov.get("big") else ""
    svg = f'''<svg class="dg-svg" viewBox="0 0 780 420" aria-hidden="true">
      <line x1="0" y1="352" x2="780" y2="352" stroke="#3b4a63" stroke-width="4"/>
      {lines}
      <g transform="translate(780,0) scale(-1,1)">
        <path d="M 120 300 C 150 285 200 282 250 280 L 330 262 C 350 235 380 222 410 226 L 440 250 L 520 280 L 640 296 L 690 308 L 690 326 L 130 326 Z"
          fill="#d32f2f" stroke="#ffb3b3" stroke-opacity=".5" stroke-width="3"/>
        <path d="M 355 246 C 372 212 402 212 415 242 Z" fill="#0b1424"/>
        <rect x="92" y="196" width="94" height="12" rx="3" fill="#e5e9f0"/><rect x="92" y="178" width="8" height="46" rx="3" fill="#e5e9f0"/>
        <line x1="140" y1="208" x2="150" y2="292" stroke="#9fb0c8" stroke-width="6"/>
        <rect x="640" y="332" width="112" height="9" rx="3" fill="#e5e9f0"/><rect x="744" y="316" width="8" height="30" rx="3" fill="#e5e9f0"/>
        <circle cx="190" cy="312" r="42" fill="#10161f" stroke="#56657c" stroke-width="6"/><circle cx="190" cy="312" r="16" fill="#9fb0c8"/>
        <circle cx="600" cy="316" r="38" fill="#10161f" stroke="#56657c" stroke-width="6"/><circle cx="600" cy="316" r="15" fill="#9fb0c8"/>
      </g>
      <g id="{oid}-a1"><line x1="640" y1="104" x2="640" y2="164" stroke="ACCENT" stroke-width="12" stroke-linecap="round"/>
        <polygon points="620,158 660,158 640,192" fill="ACCENT"/></g>
      <g id="{oid}-a2"><line x1="90" y1="262" x2="90" y2="308" stroke="ACCENT" stroke-width="12" stroke-linecap="round"/>
        <polygon points="70,302 110,302 90,332" fill="ACCENT"/></g>
      <g id="{oid}-dl"><rect x="430" y="18" width="330" height="76" rx="12" fill="rgba(0,0,0,.62)"/>
        <text x="595" y="54" text-anchor="middle" font-size="36" font-weight="900" fill="ACCENT">{esc(lab["downforce"])}</text>
        <text x="595" y="82" text-anchor="middle" font-size="21" fill="#dbe4f2">{esc(lab["downforce_sub"])}</text></g>
      {big}
    </svg>'''
    js = []
    for k in range(len(flow)):
        speed = 700 if k == len(flow) - 1 else 460
        js.append(f'tl.fromTo("#{oid}-f{k}",{{attr:{{"stroke-dashoffset":0}}}},{{attr:{{"stroke-dashoffset":-{speed}}},'
                  f'duration:{max(2.0, dur - .6):.2f},ease:"none",immediateRender:false}},{t0 + .3:.3f});')
    for tag, delay in (("a1", 1.0), ("a2", 1.3), ("dl", 1.0)):
        js.append(f'tl.fromTo("#{oid}-{tag}",{{opacity:0,y:-24}},{{opacity:1,y:0,duration:.5,ease:"back.out(1.6)",'
                  f'immediateRender:false}},{t0 + delay:.3f});')
    for tag in ("a1", "a2"):
        js.append(f'tl.fromTo("#{oid}-{tag}",{{scale:1}},{{scale:1.12,duration:.45,yoyo:true,repeat:{max(1, int(dur // 1.2))},'
                  f'ease:"sine.inOut",svgOrigin:"{640 if tag == "a1" else 90} 200",immediateRender:false}},{t0 + 1.6:.3f});')
    if ov.get("big"):
        js.append(f'tl.fromTo("#{oid}-big",{{opacity:0,scale:.8}},{{opacity:1,scale:1,duration:.5,ease:"back.out(1.6)",'
                  f'svgOrigin:"145 60",immediateRender:false}},{t0 + 1.8:.3f});')
    return svg, js


# ----------------------------------------------------------------------------- tyre

def _tire(oid: str, ov: dict[str, Any], t0: float, dur: float) -> tuple[str, list[str]]:
    lab = _labels(ov)
    treads = "".join(f'<rect x="216" y="42" width="8" height="26" rx="2" fill="#2f3542" '
                     f'transform="rotate({k * 15} 220 205)"/>' for k in range(24))
    spokes = "".join(f'<line x1="220" y1="205" x2="220" y2="128" stroke="#3b4658" stroke-width="12" stroke-linecap="round" '
                     f'transform="rotate({k * 72} 220 205)"/>' for k in range(5))
    big = (f'<text id="{oid}-big" x="610" y="112" text-anchor="middle" font-size="50" font-weight="900" fill="#7CFC9A">'
           f'{esc(ov["big"])}</text>') if ov.get("big") else ""
    svg = f'''<svg class="dg-svg" viewBox="0 0 780 420" aria-hidden="true">
      <defs><linearGradient id="{oid}-g" x1="0" x2="1" y1="0" y2="0">
        <stop offset="0" stop-color="#3b82f6"/><stop offset=".42" stop-color="#22c55e"/><stop offset=".62" stop-color="#22c55e"/>
        <stop offset="1" stop-color="#ef4444"/></linearGradient></defs>
      <line x1="20" y1="366" x2="440" y2="366" stroke="#3b4a63" stroke-width="4"/>
      <g id="{oid}-wheel"><circle cx="220" cy="205" r="160" fill="#0f1115" stroke="#2b303a" stroke-width="6"/>{treads}
        <circle cx="220" cy="205" r="112" fill="#161a21" stroke="#2b303a" stroke-width="4"/>
        <circle cx="220" cy="205" r="100" fill="#aab6c8"/><circle cx="220" cy="205" r="82" fill="#6f7c93"/>{spokes}
        <circle cx="220" cy="205" r="22" fill="#2a3140"/></g>
      <ellipse id="{oid}-cp" cx="220" cy="362" rx="74" ry="9" fill="#3b82f6"/>
      <line x1="300" y1="362" x2="440" y2="362" stroke="#dbe4f2" stroke-width="3" stroke-dasharray="6 6"/>
      <text id="{oid}-cl" x="446" y="352" font-size="26" font-weight="800" fill="#dbe4f2">{esc(lab["contact"])}</text>
      <text x="610" y="158" text-anchor="middle" font-size="26" font-weight="800" fill="#dbe4f2">{esc(lab["temp"])}</text>
      {big}
      <rect x="470" y="206" width="280" height="34" rx="17" fill="url(#{oid}-g)"/>
      <text x="478" y="278" font-size="22" fill="#93c5fd">{esc(lab["cold"])}</text>
      <text x="610" y="278" text-anchor="middle" font-size="22" font-weight="800" fill="#7CFC9A">{esc(lab["ideal"])}</text>
      <text x="746" y="278" text-anchor="end" font-size="22" fill="#fca5a5">{esc(lab["hot"])}</text>
      <polygon id="{oid}-mk" points="0,0 -13,-24 13,-24" fill="#fff" transform="translate(485 204)"/>
    </svg>'''
    arrive = min(3.2, max(1.6, dur * .4))
    js = [f'tl.to("#{oid}-wheel",{{rotation:{int(360 * max(1, dur // 1.5))},svgOrigin:"220 205",duration:{dur:.2f},ease:"none",'
          f'immediateRender:false}},{t0:.3f});',
          f'tl.fromTo("#{oid}-mk",{{attr:{{transform:"translate(485 204)"}}}},{{attr:{{transform:"translate(610 204)"}},'
          f'duration:{arrive:.2f},ease:"power2.inOut",immediateRender:false}},{t0 + .8:.3f});',
          f'tl.to("#{oid}-cp",{{attr:{{fill:"#22c55e"}},duration:{arrive:.2f},ease:"power2.inOut"}},{t0 + .8:.3f});',
          f'tl.fromTo("#{oid}-cp",{{attr:{{rx:74}}}},{{attr:{{rx:84}},duration:.5,yoyo:true,repeat:{max(1, int(dur // 1.0))},'
          f'ease:"sine.inOut",immediateRender:false}},{t0 + .8 + arrive:.3f});',
          f'tl.fromTo("#{oid}-cl",{{opacity:0,x:-14}},{{opacity:1,x:0,duration:.5}},{t0 + 1.2:.3f});']
    if ov.get("big"):
        js.append(f'tl.fromTo("#{oid}-big",{{opacity:0,scale:.7}},{{opacity:1,scale:1,duration:.5,ease:"back.out(1.6)",'
                  f'svgOrigin:"610 100",immediateRender:false}},{t0 + .8 + arrive:.3f});')
    return svg, js


# ----------------------------------------------------------------------------- gauge

def _gauge(oid: str, ov: dict[str, Any], t0: float, dur: float) -> tuple[str, list[str]]:
    value = float(ov.get("value", 0) or 0)
    top = _nice_max(value)
    frac = max(0.02, min(1.0, value / top))
    radius, cx, cy = 250, 390, 352
    length = math.pi * radius
    ticks = "".join(
        f'<line x1="{cx - (radius + 30) * math.cos(math.pi * k / 20):.1f}" y1="{cy - (radius + 30) * math.sin(math.pi * k / 20):.1f}" '
        f'x2="{cx - (radius + (46 if k % 5 == 0 else 38)) * math.cos(math.pi * k / 20):.1f}" '
        f'y2="{cy - (radius + (46 if k % 5 == 0 else 38)) * math.sin(math.pi * k / 20):.1f}" stroke="#56657c" '
        f'stroke-width="{4 if k % 5 == 0 else 2}"/>' for k in range(21))
    arc = f"M {cx - radius} {cy} A {radius} {radius} 0 0 1 {cx + radius} {cy}"
    svg = f'''<svg class="dg-svg" viewBox="0 0 780 456" aria-hidden="true">
      {ticks}
      <path d="{arc}" fill="none" stroke="#26324a" stroke-width="34" stroke-linecap="butt"/>
      <path id="{oid}-arc" d="{arc}" fill="none" stroke="ACCENT" stroke-width="34" stroke-dasharray="{length:.1f}"
        stroke-dashoffset="{length:.1f}"/>
      <line id="{oid}-nd" x1="{cx - radius + 40}" y1="{cy}" x2="{cx}" y2="{cy}" stroke="#fff" stroke-width="10" stroke-linecap="round"/>
      <circle cx="{cx}" cy="{cy}" r="20" fill="#2a3140" stroke="#fff" stroke-width="6"/>
      <text x="{cx - radius}" y="{cy + 34}" text-anchor="middle" font-size="26" fill="#93a4bd">0</text>
      <text x="{cx}" y="{cy + 92}" text-anchor="middle" font-size="88" font-weight="900" fill="ACCENT"><tspan id="{oid}-v">0</tspan><tspan font-size="42" fill="#fff" dx="12">{esc(ov.get("suffix", ""))}</tspan></text>
      <text x="{cx}" y="36" text-anchor="middle" font-size="32" font-weight="800" fill="#dbe4f2">{esc(ov.get("label", ""))}</text>
    </svg>'''
    sweep = min(3.4, max(1.6, dur * .5))
    js = [f'tl.fromTo("#{oid}-arc",{{attr:{{"stroke-dashoffset":{length:.1f}}}}},{{attr:{{"stroke-dashoffset":{length * (1 - frac):.1f}}},'
          f'duration:{sweep:.2f},ease:"power2.out",immediateRender:false}},{t0 + .5:.3f});',
          f'tl.fromTo("#{oid}-nd",{{rotation:0}},{{rotation:{frac * 180:.2f},svgOrigin:"{cx} {cy}",duration:{sweep:.2f},'
          f'ease:"power2.out",immediateRender:false}},{t0 + .5:.3f});',
          f'countTo("#{oid}-v",{int(value)},{t0 + .5:.3f},{sweep:.2f});',
          f'tl.fromTo("#{oid}-nd",{{x:0}},{{x:0,duration:.01}},{t0 + .5 + sweep:.3f});']
    # a small shake at the top of the range makes a high reading feel high
    if frac > .75:
        js.append(f'tl.fromTo("#{oid}-nd",{{rotation:{frac * 180:.2f}}},{{rotation:{frac * 180 - 3:.2f},svgOrigin:"{cx} {cy}",'
                  f'duration:.09,yoyo:true,repeat:{max(2, int((dur - sweep - .8) / .18))},ease:"sine.inOut",'
                  f'immediateRender:false}},{t0 + .5 + sweep:.3f});')
    return svg, js


# ----------------------------------------------------------------------------- bars and flow (HTML)

def _bars(oid: str, ov: dict[str, Any], t0: float, dur: float) -> tuple[str, list[str]]:
    items = ov.get("items") or []
    top = max((float(i.get("value", 0) or 0) for i in items), default=0) or 1.0
    rows = "".join(
        f'<div class="dg-row"><div class="dg-lab" id="{oid}-l{k}">{esc(i.get("label", ""))}</div>'
        f'<div class="dg-track"><div class="dg-bar {esc(i.get("style", "plain"))}" id="{oid}-b{k}" '
        f'style="width:{max(2.0, 100.0 * float(i.get("value", 0) or 0) / top):.1f}%"></div></div>'
        f'<div class="dg-val" id="{oid}-v{k}">{esc(i.get("sub", ""))}</div></div>' for k, i in enumerate(items))
    js = []
    step = min(.55, max(.25, (dur * .5) / max(1, len(items))))
    for k in range(len(items)):
        at = t0 + .7 + k * step
        js += [f'tl.fromTo("#{oid}-l{k}",{{opacity:0,x:-20}},{{opacity:1,x:0,duration:.35}},{at:.3f});',
               f'tl.fromTo("#{oid}-b{k}",{{scaleX:0}},{{scaleX:1,duration:.9,ease:"power3.out"}},{at:.3f});',
               f'tl.fromTo("#{oid}-v{k}",{{opacity:0}},{{opacity:1,duration:.4}},{at + .6:.3f});']
    return f'<div class="dg-bars">{rows}</div>', js


def _flow(oid: str, ov: dict[str, Any], t0: float, dur: float) -> tuple[str, list[str]]:
    items = ov.get("items") or []
    parts = []
    for k, i in enumerate(items):
        parts.append(f'<div class="dg-box {esc(i.get("style", "plain"))}" id="{oid}-x{k}"><div class="dg-box-l">'
                     f'{esc(i.get("label", ""))}</div>' + (f'<div class="dg-box-s">{esc(i["sub"])}</div>'
                                                          if i.get("sub") else "") + '</div>')
        if k < len(items) - 1:
            parts.append(f'<div class="dg-arrow" id="{oid}-r{k}">▶</div>')
    js = []
    step = min(.5, max(.2, (dur * .4) / max(1, len(items))))
    for k in range(len(items)):
        js.append(f'tl.fromTo("#{oid}-x{k}",{{opacity:0,y:26}},{{opacity:1,y:0,duration:.4,ease:"power2.out"}},{t0 + .6 + k * step:.3f});')
        if k < len(items) - 1:
            js.append(f'tl.fromTo("#{oid}-r{k}",{{opacity:0}},{{opacity:1,duration:.3}},{t0 + .75 + k * step:.3f});')
    # energy travelling along the chain, as many rounds as the time allows
    lap = .45
    start = t0 + .9 + len(items) * step
    rounds = max(1, int((dur - (start - t0) - .6) // (lap * max(1, len(items) - 1) + .4)))
    for n in range(rounds):
        for k in range(len(items) - 1):
            at = start + n * (lap * (len(items) - 1) + .4) + k * lap
            js.append(f'tl.fromTo("#{oid}-r{k}",{{color:"#56657c",scale:1}},{{color:"ACCENT",scale:1.5,duration:{lap / 2:.2f},'
                      f'yoyo:true,repeat:1,ease:"sine.inOut",immediateRender:false}},{at:.3f});')
    vertical = " v" if len(items) >= 4 else ""
    return f'<div class="dg-flow{vertical}">{"".join(parts)}</div>', js


BUILDERS = {"engine_cycle": _engine, "airflow": _airflow, "tire": _tire, "gauge": _gauge, "bars": _bars, "flow": _flow}


def build(oid: str, ov: dict[str, Any], t0: float, dur: float, out: str, accent: str = "#ffd400") -> tuple[str, list[str]]:
    """(markup, gsap lines) of one diagram overlay; raises KeyError for an unknown variant."""
    inner, js = BUILDERS[ov["variant"]](oid, ov, t0, dur)
    markup = _panel(oid, ov, inner).replace("ACCENT", accent)
    return markup, [line.replace("ACCENT", accent) for line in _common_js(oid, ov, t0, out) + js]
