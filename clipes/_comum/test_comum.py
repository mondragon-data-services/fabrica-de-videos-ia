"""Testes do código comum dos clipes. Rodam sem rede e sem gastar crédito (a ElevenLabs é trocada por uma resposta falsa).

    pytest clipes/_comum
Precisam de ffmpeg e numpy; sem eles os testes de áudio são pulados.
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _comum import chaves, linha, mixar, narrar  # noqa: E402

precisa_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg não está no PATH")


def _tom(destino: Path, segundos: float, hz: int = 440) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration={segundos}",
                    "-ar", "44100", "-b:a", "128k", str(destino)], check=True)


def _alinhamento(texto: str) -> dict:
    return {"character_start_times_seconds": [i * 0.05 for i in range(len(texto))],
            "character_end_times_seconds": [(i + 1) * 0.05 for i in range(len(texto))]}


@pytest.fixture
def clipe(tmp_path: Path) -> Path:
    """Um clipe de mentira com dois segmentos já narrados."""
    (tmp_path / "producao").mkdir()
    (tmp_path / "assets" / "voz").mkdir(parents=True)
    segs = [{"id": "abertura", "texto": "Olá | mundo"}, {"id": "fecho", "texto": "Até | logo"}]
    (tmp_path / "producao" / "roteiro.json").write_text(
        json.dumps({"titulo": "t", "voz": {"voice_id": "v", "modelo": "m", "tempo": 1.0}, "segmentos": segs}), encoding="utf-8")
    tempos = {}
    for s in segs:
        partes = [p.strip() for p in s["texto"].split("|")]
        texto = " ".join(partes)
        tempos[s["id"]] = {"texto": texto, "duracao": 1.0, "fala_fim": 0.9,
                           "chunks": [{"texto": partes[0], "ini": 0.0, "fim": 0.4}, {"texto": partes[1], "ini": 0.45, "fim": 0.9}],
                           "palavras": [{"w": w, "ini": i * 0.4, "fim": i * 0.4 + 0.35} for i, w in enumerate(texto.split())],
                           "chars": len(texto), "tempo": 1.0}
    (tmp_path / "producao" / "voz_tempos.json").write_text(json.dumps(tempos), encoding="utf-8")
    return tmp_path


@precisa_ffmpeg
def test_linha_e_mixar_geram_a_mixagem_no_alvo(clipe: Path):
    pytest.importorskip("numpy")
    for s in ("abertura", "fecho"):
        _tom(clipe / "assets" / "voz" / f"{s}.mp3", 1.0)
    _tom(clipe / "assets" / "bgm.mp3", 6.0, hz=220)

    linha.main(clipe)
    dados = json.loads((clipe / "producao" / "linha.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in dados["segmentos"]] == ["abertura", "fecho"]
    assert dados["segmentos"][1]["ini"] > dados["segmentos"][0]["fim"]  # o 2º começa depois do 1º
    # padrões: início 0,3 + (fala 0,9 + pausa 0,16) por segmento − a última pausa + cauda 1,6
    assert dados["total"] == pytest.approx(0.3 + 2 * (0.9 + 0.16) - 0.16 + 1.6, abs=0.01)
    assert (clipe / "assets" / "voz_total.wav").stat().st_size > 10_000

    mixar.main(clipe)
    medida = subprocess.run(["ffmpeg", "-v", "info", "-i", str(clipe / "assets" / "audio_mix.wav"), "-af", "ebur128=peak=true",
                             "-f", "null", "-"], capture_output=True, text=True).stderr
    resumo = medida[medida.rfind("Summary:"):]
    integrado = float(resumo.split("I:")[1].split("LUFS")[0])
    assert -16.5 < integrado < -12.0, resumo  # alvo -14 LUFS


def test_opcoes_do_roteiro_mudam_os_respiros_e_o_pico(clipe: Path):
    roteiro = json.loads((clipe / "producao" / "roteiro.json").read_text(encoding="utf-8"))
    roteiro["linha"] = {"inicio": 0.35, "pausa": 0.28, "cauda": 1.5}
    roteiro["mix"] = {"tp": -1.5}
    (clipe / "producao" / "roteiro.json").write_text(json.dumps(roteiro), encoding="utf-8")
    assert mixar.opcoes(clipe) == {"tp": -1.5, "alvo_trilha": -23.0, "duck": 7.0}
    assert {**linha.PADRAO, **roteiro["linha"]} == {"inicio": 0.35, "pausa": 0.28, "cauda": 1.5}


@precisa_ffmpeg
def test_narrar_nao_gasta_credito_do_que_ja_existe(clipe: Path, monkeypatch, capsys):
    for s in ("abertura", "fecho"):
        _tom(clipe / "assets" / "voz" / f"{s}.mp3", 1.0)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "chave-falsa")

    def proibido(*_a, **_k):
        raise AssertionError("não devia chamar a API: tudo já estava narrado")

    monkeypatch.setattr(narrar.requests, "post", proibido)
    narrar.main(clipe, [])
    assert capsys.readouterr().out.count("já existe") == 2


@precisa_ffmpeg
def test_narrar_regera_so_o_segmento_que_mudou(clipe: Path, monkeypatch, tmp_path_factory):
    for s in ("abertura", "fecho"):
        _tom(clipe / "assets" / "voz" / f"{s}.mp3", 1.0)
    amostra = tmp_path_factory.mktemp("amostra") / "a.mp3"
    _tom(amostra, 2.0)
    monkeypatch.setenv("ELEVENLABS_API_KEY", "chave-falsa")
    roteiro = json.loads((clipe / "producao" / "roteiro.json").read_text(encoding="utf-8"))
    roteiro["segmentos"][0]["texto"] = "Texto | novo"
    (clipe / "producao" / "roteiro.json").write_text(json.dumps(roteiro), encoding="utf-8")
    pedidos: list[dict] = []

    class Resposta:
        status_code = 200
        text = ""

        def __init__(self, texto):
            self._j = {"audio_base64": base64.b64encode(amostra.read_bytes()).decode(), "alignment": _alinhamento(texto)}

        def json(self):
            return self._j

    def falso(url, **kw):
        pedidos.append(kw["json"])
        return Resposta(kw["json"]["text"])

    monkeypatch.setattr(narrar.requests, "post", falso)
    narrar.main(clipe, [])
    assert len(pedidos) == 1 and pedidos[0]["text"] == "Texto novo"  # o '|' não vai para a voz
    tempos = json.loads((clipe / "producao" / "voz_tempos.json").read_text(encoding="utf-8"))
    assert tempos["abertura"]["texto"] == "Texto novo" and tempos["fecho"]["texto"] == "Até logo"
    assert (clipe / "assets" / "voz" / "_original" / "abertura.mp3").exists()  # o áudio pago original fica guardado


def test_clipe_novo_nasce_no_padrao_e_o_verificador_cobra_o_preenchimento(tmp_path: Path):
    from _comum import novo_clipe, verificar

    destino = novo_clipe.criar("meu-clipe-2026", base=tmp_path)
    assert (destino / "README.md").exists() and (destino / "fontes" / "VERIFICACAO.md").exists()
    assert (destino / "assets").is_dir() and (destino / "renders").is_dir()
    estado = verificar.analisar(destino)
    assert estado["fontes"] and estado["preencher"] and not estado["readme"]  # existe, mas ainda tem PREENCHER
    assert set(estado["scripts"].values()) == {"atalho"}
    json.loads((destino / "producao" / "roteiro.json").read_text(encoding="utf-8"))  # o esqueleto é JSON válido
    with pytest.raises(SystemExit, match="já existe"):
        novo_clipe.criar("meu-clipe-2026", base=tmp_path)
    with pytest.raises(SystemExit, match="nome inválido"):
        novo_clipe.criar("Nome Ruim", base=tmp_path)


def test_chaves_ambiente_manda_e_falta_vira_erro_claro(monkeypatch):
    monkeypatch.setenv("CHAVE_QUE_NAO_EXISTE_NO_ENV", "do-ambiente")
    assert chaves.obter("CHAVE_QUE_NAO_EXISTE_NO_ENV") == "do-ambiente"
    monkeypatch.delenv("OUTRA_CHAVE_INEXISTENTE", raising=False)
    monkeypatch.delenv("KSF_KEYVAULT_NAME", raising=False)
    with pytest.raises(SystemExit, match="OUTRA_CHAVE_INEXISTENTE"):
        chaves.obter("OUTRA_CHAVE_INEXISTENTE")
