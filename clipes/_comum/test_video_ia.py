"""Testes do vídeo por IA e do loop de qualidade. Rodam sem rede e sem gastar crédito (vídeos sintéticos do ffmpeg).

    pytest clipes/_comum/test_video_ia.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _comum import qualidade_video_ia as q  # noqa: E402
from _comum import video_ia  # noqa: E402

precisa_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg não está no PATH")


def _video(destino: Path, fonte: str = "testsrc2=size=320x180:rate=24", segundos: float = 2.0, audio: bool = True) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    args = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{fonte}:duration={segundos}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={segundos}"]
    subprocess.run([*args, "-pix_fmt", "yuv420p", "-shortest", str(destino)], check=True, capture_output=True)
    return destino


def _plano() -> dict:
    return {"titulo": "teste", "orcamento_usd": 2.0, "biblia": {"carro": "prata"},
            "planos": [{"id": "a", "intencao": "carro passa", "movimento": "rapido", "prompt": "A 5-second video. In a single continuous shot, a car."},
                       {"id": "b", "intencao": "bandeira", "prompt": "A 5-second video. In a single continuous shot, a flag.",
                        "quadro": {"prompt": "a flag"}}]}


@pytest.fixture
def projeto(tmp_path: Path) -> Path:
    (tmp_path / "producao").mkdir()
    (tmp_path / "producao" / "plano_ia.json").write_text(json.dumps(_plano()), encoding="utf-8")
    return tmp_path


def _take(projeto: Path, plano_id: str, n: int = 1, rodada: int = 0) -> str:
    rel = f"assets/ia/takes/{plano_id}_t{n}.mp4"
    (projeto / rel).parent.mkdir(parents=True, exist_ok=True)
    (projeto / rel).write_bytes(b"x")
    estado = q.ler_estado(projeto)
    estado["takes"].setdefault(plano_id, []).append({"arquivo": rel, "rodada": rodada, "usd": 0.5, "pontos": None})
    q.gravar_estado(projeto, estado)
    return rel


def _defeito(plano: str, severidade: str = "bloqueante", categoria: str = "interpenetracao", onde: str = "braço") -> dict:
    return {"plano": plano, "categoria": categoria, "severidade": severidade, "inicio": 1.0, "fim": 2.0, "onde": onde, "o_que_se_ve": "atravessa", "evidencia": "r.jpg"}


def _parecer(defeitos: list[dict] | None = None, recortes: list[str] | None = None, **extra) -> dict:
    return {"planos": [{"id": i, "zonas_conferidas": ["mãos"], "recortes": ["r.jpg"] if recortes is None else recortes} for i in ("a", "b")],
            "defeitos": defeitos or [], "alertas": [], "rechecagem": [], **extra}


def _versao_pendente(projeto: Path) -> None:
    """Simula o `evidencias` sem ffmpeg: abre uma versão usando os melhores takes."""
    estado = q.ler_estado(projeto)
    v = len(estado["versoes"])
    usados = {i: q.melhor_take(estado, i)["arquivo"] for i in ("a", "b")}
    estado["versoes"].append({"v": v, "video": "renders/x.mp4", "takes": usados, "alertas": [], "registrada": False, "pontos": None, "aprovado": None})
    q.gravar_estado(projeto, estado)
    recortes = projeto / "qualidade" / f"v{v}" / "evidencias" / "recortes"
    recortes.mkdir(parents=True, exist_ok=True)
    (recortes / "r.jpg").write_bytes(b"x")


def _julgar(projeto: Path, parecer: dict, tmp_path: Path) -> dict:
    parecer["rechecagem"] = [{"ponto": r, "resultado": "persiste"} for r in q.pontos_a_reconferir(q.ler_estado(projeto), projeto)]
    _versao_pendente(projeto)
    arquivo = tmp_path / "entrada.json"
    arquivo.write_text(json.dumps(parecer, ensure_ascii=False), encoding="utf-8")
    return q.registrar_parecer(projeto, arquivo)


# --- Portão ------------------------------------------------------------------------------------------------------------------------

def test_defeito_leve_nao_reprova_e_grave_reprova():
    assert q.pontuar([_defeito("a", "leve")])["aprovado"] is True
    assert q.pontuar([_defeito("a", "grave")])["aprovado"] is False
    assert q.pontuar([_defeito("a"), _defeito("b", "leve")])["pontos"] == 101


def test_parecer_sem_recorte_e_recusado():
    """O erro original: julgar por miniatura. Plano sem recorte em resolução nativa conta como não olhado."""
    erros = q.validar_parecer(_parecer(recortes=[]), _plano(), [], [])
    assert any("sem recorte" in e for e in erros)


def test_parecer_precisa_cobrir_todos_os_planos_alertas_e_pontos():
    parecer = _parecer()
    parecer["planos"].pop()
    alertas = [{"id": "a:corte:1.00"}]
    erros = q.validar_parecer(parecer, _plano(), alertas, ["a: braço"])
    assert any("'b' não foi inspecionado" in e for e in erros)
    assert any("alerta sem resposta" in e for e in erros)
    assert any("ponto sem reconferência" in e for e in erros)


def test_defeito_sem_prova_ou_categoria_invalida_e_recusado():
    ruim = _defeito("a")
    ruim["categoria"] = "esquisito"
    ruim["evidencia"] = ""
    erros = q.validar_parecer(_parecer([ruim]), _plano(), [], [])
    assert any("categoria" in e for e in erros) and any("evidencia" in e for e in erros)


def test_aprovacao_encerra_o_loop_e_trava_gasto(projeto, tmp_path):
    _take(projeto, "a")
    _take(projeto, "b")
    assert _julgar(projeto, _parecer(), tmp_path)["aprovado"] is True
    estado = q.ler_estado(projeto)
    assert estado["encerrado"] == "aprovado"
    assert "já terminou" in q.pode_gerar(estado, "a")
    with pytest.raises(SystemExit, match="já terminou"):
        q.abrir_rodada(projeto, {"a": "prompt"}, "x")


# --- Limite de rodadas -------------------------------------------------------------------------------------------------------------

def test_loop_para_em_tres_rodadas_e_nao_abre_a_quarta(projeto, tmp_path):
    _take(projeto, "a")
    _take(projeto, "b")
    _julgar(projeto, _parecer([_defeito("a"), _defeito("a", onde="mão"), _defeito("a", onde="dedo")]), tmp_path)
    for n, estrategia in enumerate(("prompt", "quadro", "redesenho"), 1):
        assert q.abrir_rodada(projeto, {"a": estrategia}, "corrigir") == n
        _take(projeto, "a", n + 1, rodada=n)
        restantes = [_defeito("a", onde=f"lugar {i}") for i in range(3 - n)] or [_defeito("a", "grave")]  # melhora a cada rodada, sem aprovar
        _julgar(projeto, _parecer(restantes), tmp_path)
    estado = q.ler_estado(projeto)
    assert estado["encerrado"] == "limite_de_rodadas"
    assert len(estado["rodadas"]) == q.MAX_RODADAS == 3
    with pytest.raises(SystemExit, match="já terminou"):
        q.abrir_rodada(projeto, {"a": "montagem"}, "quarta")


def test_rodada_so_em_plano_reprovado_e_um_take_por_rodada(projeto, tmp_path):
    _take(projeto, "a")
    _take(projeto, "b")
    _julgar(projeto, _parecer([_defeito("a")]), tmp_path)
    with pytest.raises(SystemExit, match="travado"):
        q.abrir_rodada(projeto, {"b": "prompt"}, "x")
    assert "abra uma rodada" in q.pode_gerar(q.ler_estado(projeto), "a")
    q.abrir_rodada(projeto, {"a": "prompt"}, "x")
    estado = q.ler_estado(projeto)
    assert q.pode_gerar(estado, "a") is None
    assert "travado" in q.pode_gerar(estado, "b")
    _take(projeto, "a", 2, rodada=1)
    assert "um por rodada" in q.pode_gerar(q.ler_estado(projeto), "a")


def test_defeito_que_persiste_exige_trocar_de_estrategia(projeto, tmp_path):
    _take(projeto, "a")
    _take(projeto, "b")
    _julgar(projeto, _parecer([_defeito("a")]), tmp_path)
    q.abrir_rodada(projeto, {"a": "prompt"}, "x")
    _take(projeto, "a", 2, rodada=1)
    _julgar(projeto, _parecer([_defeito("a")]), tmp_path)
    with pytest.raises(SystemExit, match="troque de estratégia"):
        q.abrir_rodada(projeto, {"a": "prompt"}, "y")
    assert q.abrir_rodada(projeto, {"a": "redesenho"}, "y") == 2


def test_duas_rodadas_sem_melhora_encerram_antes_do_limite(projeto, tmp_path):
    _take(projeto, "a")
    _take(projeto, "b")
    _julgar(projeto, _parecer([_defeito("a")]), tmp_path)
    for n, estrategia in ((1, "prompt"), (2, "redesenho")):
        q.abrir_rodada(projeto, {"a": estrategia}, "x")
        _take(projeto, "a", n + 1, rodada=n)
        _julgar(projeto, _parecer([_defeito("a")]), tmp_path)
    assert q.ler_estado(projeto)["encerrado"] == "sem_progresso"


def test_take_pior_nao_volta_para_a_montagem(projeto, tmp_path):
    bom = _take(projeto, "a")
    _take(projeto, "b")
    _julgar(projeto, _parecer([_defeito("a", "grave")]), tmp_path)
    q.abrir_rodada(projeto, {"a": "prompt"}, "x")
    pior = _take(projeto, "a", 2, rodada=1)
    assert q.melhor_take(q.ler_estado(projeto), "a")["arquivo"] == pior  # novo: ainda precisa ser julgado
    _julgar(projeto, _parecer([_defeito("a")]), tmp_path)
    assert q.melhor_take(q.ler_estado(projeto), "a")["arquivo"] == bom


def test_orcamento_estourado_recusa(projeto):
    estado = q.ler_estado(projeto)
    estado["gasto_usd"] = 1.8
    with pytest.raises(SystemExit, match="orçamento"):
        q.conferir_orcamento(_plano(), estado, 0.51)
    q.conferir_orcamento(_plano(), estado, 0.1)


def test_inspetor_nao_recebe_o_diagnostico_no_brief(projeto, tmp_path):
    _take(projeto, "a")
    _take(projeto, "b")
    _julgar(projeto, _parecer([_defeito("a", onde="braço direito")]), tmp_path)
    pontos = q.pontos_a_reconferir(q.ler_estado(projeto), projeto)
    assert pontos == ["a: braço direito"]
    assert not any("atravessa" in p for p in pontos)


def test_avaliacao_do_inspetor_mede_defeitos_conhecidos():
    casos = {"defeitos": [{"id": "braco", "plano": "a", "categorias": ["interpenetracao", "anatomia"], "severidades": ["bloqueante"], "inicio": 0.5, "fim": 1.5},
                          {"id": "manga", "plano": "b", "categorias": ["continuidade_entre_planos"], "severidades": ["grave", "bloqueante"], "inicio": 0, "fim": 5}]}
    nota = q.avaliar_inspetor({"defeitos": [_defeito("a")]}, casos)
    assert nota == {"achados": ["braco"], "perdidos": ["manga"], "cobertura": 0.5}


# --- Revisão do plano antes de pagar -----------------------------------------------------------------------------------------------

def _textos(achados: list[tuple[str, str]]) -> str:
    return " | ".join(t for _, t in achados)


def test_conferir_plano_acha_os_erros_que_ja_custaram_dinheiro():
    plano = _plano()
    plano["pessoas_reais"] = ["Joana Exemplo"]
    plano["planos"][0]["prompt"] = "Joana Exemplo racing at full speed, shot on a Sony VENICE, no logos, [0-3s] x [3-5s] y"
    plano["planos"][1]["movimento"] = "rapido"
    plano["planos"][1]["prompt"] = "In a single continuous shot, the driver reaches out and grabs the flag"
    achados = video_ia.conferir_plano(plano)
    texto = _textos(achados)
    for esperado in ("nome de câmera", "lista de proibição", "várias ações", "pessoa real", "derrapar", "mão em contato", "single continuous shot"):
        assert esperado in texto, esperado
    assert any(n == "erro" and "câmera" in t for n, t in achados)


def test_conferir_plano_avisa_camera_acompanhando_sujeito_lento():
    plano = _plano()
    plano["planos"][1]["movimento"] = "lento"
    plano["planos"][1]["prompt"] = "In a single continuous shot, the camera tracks alongside the car at the same speed"
    assert "andar de ré" in _textos(video_ia.conferir_plano(plano))


def test_edicao_passa_pelo_mesmo_portao_que_a_geracao(projeto, monkeypatch):
    def nao_chame(*a, **k):
        raise AssertionError("não devia chamar a API")

    monkeypatch.setattr(video_ia.requests, "post", nao_chame)
    _take(projeto, "a")
    with pytest.raises(SystemExit, match="já tem o primeiro take"):
        video_ia.editar_take(projeto, "a", "troque a cor")


@precisa_ffmpeg
def test_importar_tira_da_frente_o_take_nao_julgado_de_onde_veio(projeto, tmp_path):
    bruto = _take(projeto, "a")
    video = _video(tmp_path / "cortado.mp4")
    destino = video_ia.importar(projeto, "a", video, None, None)
    estado = q.ler_estado(projeto)
    assert estado["takes"]["a"][0]["arquivo"] == bruto and estado["takes"]["a"][0]["substituido"] is True
    assert q.melhor_take(estado, "a")["arquivo"] == destino.relative_to(projeto).as_posix()


def test_conferir_plano_sem_orcamento_e_erro():
    plano = _plano()
    del plano["orcamento_usd"]
    assert ("erro", "falta orcamento_usd: o responsável pelo projeto aprova um teto antes de gastar") in video_ia.conferir_plano(plano)


def test_conferir_plano_limpo_nao_tem_erro():
    assert not [t for n, t in video_ia.conferir_plano(_plano()) if n == "erro"]


def test_custo_de_soma_os_tokens():
    uso = {"output_tokens_by_modality": [{"modality": "video", "tokens": 1_000_000}], "total_input_tokens": 0, "total_thought_tokens": 0}
    assert video_ia.custo_de(uso) == pytest.approx(17.5)


def test_gerar_take_recusa_gastar_sem_passar_pelo_portao(projeto, monkeypatch):
    def nao_chame(*a, **k):
        raise AssertionError("não devia chamar a API")

    monkeypatch.setattr(video_ia.requests, "post", nao_chame)
    _take(projeto, "a")
    with pytest.raises(SystemExit, match="já tem o primeiro take"):
        video_ia.gerar_take(projeto, "a")


# --- Medições e evidências (ffmpeg) ------------------------------------------------------------------------------------------------

@precisa_ffmpeg
def test_medicao_acha_corte_nao_pedido(tmp_path):
    a = _video(tmp_path / "a.mp4", "testsrc2=size=320x180:rate=24", audio=False)
    b = _video(tmp_path / "b.mp4", "color=c=red:size=320x180:rate=24", audio=False)
    lista = tmp_path / "l.txt"
    lista.write_text(f"file '{a.as_posix()}'\nfile '{b.as_posix()}'\n", encoding="utf-8")
    junto = tmp_path / "junto.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(junto)], check=True, capture_output=True)
    alertas = q.alertas_de_plano("x", q.medir_video(junto))
    assert any(a["tipo"] == "corte" and abs(a["t"] - 2.0) < 0.2 for a in alertas)


@precisa_ffmpeg
def test_medicao_acha_imagem_congelada(tmp_path):
    v = _video(tmp_path / "parado.mp4", "color=c=gray:size=320x180:rate=24", audio=False)
    tipos = {a["tipo"] for a in q.alertas_de_plano("x", q.medir_video(v))}
    assert {"congelado", "estatico"} <= tipos


@precisa_ffmpeg
def test_arranque_parado_e_medido_so_em_plano_veloz(tmp_path):
    parado = _video(tmp_path / "p.mp4", "color=c=gray:size=320x180:rate=24", segundos=1.0, audio=False)
    andando = _video(tmp_path / "m.mp4", "testsrc2=size=320x180:rate=24", segundos=3.0, audio=False)
    lista = tmp_path / "l.txt"
    lista.write_text(f"file '{parado.as_posix()}'\nfile '{andando.as_posix()}'\n", encoding="utf-8")
    junto = tmp_path / "j.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lista), "-c", "copy", str(junto)], check=True, capture_output=True)
    medidas = q.medir_video(junto)
    assert any(a["tipo"] == "arranque_parado" for a in q.alertas_de_plano("x", medidas, "rapido"))
    assert not any(a["tipo"] == "arranque_parado" for a in q.alertas_de_plano("x", medidas, "lento"))


@precisa_ffmpeg
def test_final_avisa_cortes_a_mais_buraco_e_falta_de_audio():
    medidas = {"duracao": 6.0, "congelados": [], "pretos": [], "quadros": [{"t": t / 4, "YDIF": 5.0, "YAVG": 80.0, "scene_score": 0.5 if t in (4, 8, 12) else 0.0} for t in range(24)]}
    audio = {"rms_por_segundo": [-20.0, -80.0, -20.0, -20.0, -20.0, -90.0]}
    tipos = [a["tipo"] for a in q.alertas_do_final(medidas, audio, 3)]
    assert "cortes" in tipos and tipos.count("buraco_de_som") == 1  # o último segundo pode escurecer em silêncio
    assert "sem_audio" in [a["tipo"] for a in q.alertas_do_final(medidas, None, 3)]


@precisa_ffmpeg
def test_evidencias_gera_brief_quadros_grade_e_recorte(projeto):
    for plano_id in ("a", "b"):
        _video(projeto / f"assets/ia/takes/{plano_id}_t1.mp4")
        estado = q.ler_estado(projeto)
        estado["takes"][plano_id] = [{"arquivo": f"assets/ia/takes/{plano_id}_t1.mp4", "rodada": 0, "usd": 0.5, "pontos": None}]
        q.gravar_estado(projeto, estado)
    _video(projeto / "renders" / "x.mp4", segundos=4.0)
    brief = q.gerar_evidencias(projeto, Path("renders/x.mp4"))
    ev = projeto / "qualidade" / "v0" / "evidencias"
    for nome in ("continuidade.jpg", "final.jpg", "grade_a.jpg", "grade_b.jpg"):
        assert (ev / nome).stat().st_size > 0, nome
    assert len(list((ev / "quadros" / "a").glob("*.jpg"))) >= 7
    texto = brief.read_text(encoding="utf-8")
    assert "carro passa" in texto and "**carro**: prata" in texto
    assert "RMS por segundo" in texto and "LUFS" in texto  # o 1º teste do inspetor reclamou que o som não vinha no brief
    assert "single continuous shot" not in texto  # o prompt não vai para o inspetor
    recorte = q.recorte(projeto / "assets/ia/takes/a_t1.mp4", 0.5, 1.5, (0, 0, 160, 90), ev / "recortes" / "z.jpg")
    assert recorte.stat().st_size > 0
    with pytest.raises(SystemExit, match="ainda não tem parecer"):
        q.gerar_evidencias(projeto, Path("renders/x.mp4"))
