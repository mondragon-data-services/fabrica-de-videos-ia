"""Key Vault opcional: desligado por padrão, nunca derruba o programa, nunca sobrescreve o que já está no ambiente."""
from __future__ import annotations

from types import SimpleNamespace

from kids_story_factory.cofre import CHAVES_NO_COFRE, NOME_DO_COFRE, carregar_do_cofre, nome_no_cofre


class _CofreFalso:
    def __init__(self, segredos: dict[str, str]):
        self.segredos = segredos
        self.pedidos: list[str] = []

    def get_secret(self, nome: str):
        self.pedidos.append(nome)
        if nome not in self.segredos:
            raise LookupError(nome)
        return SimpleNamespace(value=self.segredos[nome])


def test_sem_nome_do_cofre_nao_faz_nada_e_nem_cria_cliente():
    def nao_deveria_ser_chamado(_nome):
        raise AssertionError("não devia abrir o cofre")

    env: dict[str, str] = {}
    assert carregar_do_cofre(ambiente=env, criar_cliente=nao_deveria_ser_chamado) == []
    assert env == {}


def test_preenche_so_o_que_falta_e_converte_o_nome():
    cofre = _CofreFalso({"OPENAI-API-KEY": "do-cofre", "ELEVENLABS-API-KEY": "outra"})
    env = {NOME_DO_COFRE: "meu-cofre", "ELEVENLABS_API_KEY": "do-env"}
    feitas = carregar_do_cofre(("OPENAI_API_KEY", "ELEVENLABS_API_KEY"), ambiente=env, criar_cliente=lambda _n: cofre)
    assert feitas == ["OPENAI_API_KEY"]
    assert env["OPENAI_API_KEY"] == "do-cofre"
    assert env["ELEVENLABS_API_KEY"] == "do-env"  # o ambiente manda
    assert cofre.pedidos == ["OPENAI-API-KEY"]  # nem pergunta o que já tem


def test_cofre_indisponivel_vira_aviso_e_nao_excecao():
    def sem_login(_nome):
        raise RuntimeError("sem az login")

    env = {NOME_DO_COFRE: "meu-cofre"}
    assert carregar_do_cofre(ambiente=env, criar_cliente=sem_login) == []


def test_segredo_ausente_nao_derruba_os_outros():
    cofre = _CofreFalso({"ELEVENLABS-API-KEY": "ok"})
    env = {NOME_DO_COFRE: "meu-cofre"}
    feitas = carregar_do_cofre(("OPENAI_API_KEY", "ELEVENLABS_API_KEY"), ambiente=env, criar_cliente=lambda _n: cofre)
    assert feitas == ["ELEVENLABS_API_KEY"]
    assert "OPENAI_API_KEY" not in env


def test_nomes_do_cofre_nao_tem_sublinhado():
    assert nome_no_cofre("AZURE_STAGING_CONNECTION_STRING") == "AZURE-STAGING-CONNECTION-STRING"
    assert all("_" not in nome_no_cofre(c) for c in CHAVES_NO_COFRE)
