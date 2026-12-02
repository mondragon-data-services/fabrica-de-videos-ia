"""Backup do estado do app: o que entra, o que nunca entra, consistência com o banco em uso, nuvem que falha e retenção."""
from __future__ import annotations

import argparse
import json
import sqlite3
import zipfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from kids_story_factory import backup
from kids_story_factory.cloud import CloudError, MockCloudStore
from kids_story_factory.main import cmd_backup_state

AGORA = datetime(2026, 10, 20, 3, 0, 0, tzinfo=UTC)


@pytest.fixture
def estado(settings):
    """Um 'app' com banco em modo WAL, fila, índice da nuvem, entrada, e coisas que NÃO devem entrar no backup."""
    banco = settings.path(settings.paths.database)
    dados = banco.parent
    dados.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(banco)) as c:
        c.execute("pragma journal_mode=wal")
        c.execute("create table stories (id text primary key, titulo text)")
        c.executemany("insert into stories values (?, ?)", [("S1", "Davi"), ("S2", "Equipe")])
        c.commit()
    (dados / "cloud_archive.json").write_text('{"AV001": {"files": 2}}', encoding="utf-8")
    (dados / "standalone").mkdir()
    (dados / "standalone" / "AV001.json").write_text('{"id": "AV001"}', encoding="utf-8")
    (dados / "app_jobs").mkdir()
    (dados / "app_jobs" / "job1.json").write_text('{"status": "done"}', encoding="utf-8")
    # nada disso pode entrar:
    (dados / "backups" / "before_x").mkdir(parents=True)
    (dados / "backups" / "before_x" / "velho.sqlite").write_text("antigo", encoding="utf-8")
    (dados / "database.sqlite-wal").write_bytes(b"wal")
    (dados / "database.sqlite-shm").write_bytes(b"shm")
    (dados / "foto.baixando").write_bytes(b"parcial")
    segredos = settings.path(settings.paths.secrets)
    segredos.mkdir(parents=True, exist_ok=True)
    (segredos / "youtube_token.json").write_text('{"refresh_token": "NAO-ENTRA"}', encoding="utf-8")
    entrada = settings.path("input")  # paths.input pode ser o link da planilha do Google; a pasta input/ é fixa
    (entrada / "roteiros").mkdir(parents=True, exist_ok=True)
    (entrada / "roteiros" / "estado.json").write_text('{"DOC001": "publicado"}', encoding="utf-8")
    (entrada / "stories.xlsx").write_bytes(b"planilha")
    return settings


def _nomes(zip_path: Path) -> set[str]:
    with zipfile.ZipFile(zip_path) as zf:
        return set(zf.namelist())


def test_o_zip_leva_banco_fila_indice_e_entrada(estado, tmp_path):
    zip_path = backup.montar_zip(estado, tmp_path / "saida", AGORA)
    assert zip_path.name == "estado-20261020-030000.zip"
    nomes = _nomes(zip_path)
    assert {"database.sqlite", "backup.json", "data/cloud_archive.json", "data/standalone/AV001.json",
            "data/app_jobs/job1.json", "input/stories.xlsx", "input/roteiros/estado.json"} <= nomes
    with zipfile.ZipFile(zip_path) as zf:
        extraido = tmp_path / "extraido"
        zf.extract("database.sqlite", extraido)
    with closing(sqlite3.connect(extraido / "database.sqlite")) as c:
        assert c.execute("select count(*) from stories").fetchone()[0] == 2


def test_nunca_entra_segredo_backup_antigo_nem_arquivo_de_apoio(estado, tmp_path):
    nomes = _nomes(backup.montar_zip(estado, tmp_path / "saida", AGORA))
    assert not [n for n in nomes if "secrets" in n or "token" in n]
    assert not [n for n in nomes if n.startswith("data/backups")]
    assert not [n for n in nomes if n.endswith(("-wal", "-shm", ".baixando"))]
    assert "data/database.sqlite" not in nomes  # o banco entra só pela cópia consistente


def test_copia_consistente_mesmo_com_o_app_escrevendo(estado, tmp_path):
    banco = estado.path(estado.paths.database)
    app = sqlite3.connect(banco)  # o app continua com a conexão aberta e uma transação pendente
    try:
        app.execute("pragma journal_mode=wal")
        app.execute("insert into stories values ('S3', 'Ainda sem commit')")
        zip_path = backup.montar_zip(estado, tmp_path / "saida", AGORA)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extract("database.sqlite", tmp_path / "x")
        with closing(sqlite3.connect(tmp_path / "x" / "database.sqlite")) as c:
            ids = {r[0] for r in c.execute("select id from stories")}
        assert ids == {"S1", "S2"}  # só o que estava confirmado; sem linha pela metade
    finally:
        app.rollback()
        app.close()


def test_executar_envia_confere_e_guarda_o_nome_na_nuvem(estado):
    r = backup.executar(estado, agora=AGORA)
    assert r.na_nuvem and r.nuvem_erro is None
    assert r.blob == "_backups/estado/2026/10/estado-20261020-030000.zip"
    store = MockCloudStore(estado.path(estado.paths.cache) / "mock_cloud")
    assert store.list("_backups/estado") == [r.blob]
    assert store.head(r.blob)["size"] == r.arquivo.stat().st_size


def test_nuvem_fora_do_ar_mantem_o_backup_local_e_nao_apaga_os_antigos(estado, monkeypatch):
    pasta = estado.path(estado.paths.database).parent / backup.PASTA_LOCAL
    pasta.mkdir(parents=True)
    for i in range(3):
        (pasta / f"estado-2026100{i + 1}-030000.zip").write_bytes(b"x")

    class Quebrada(MockCloudStore):
        def put(self, path, blob, sha256):
            raise CloudError("sem conexão com o Azure (verifique a internet)")

    r = backup.executar(estado, agora=AGORA, manter_local=1, store=Quebrada(Path(estado.paths.cache)))
    assert not r.na_nuvem and "sem conexão" in (r.nuvem_erro or "")
    assert r.arquivo.exists()
    assert r.apagados == []                      # sem cópia na nuvem, não joga fora nenhuma cópia local
    assert len(list(pasta.glob(backup.PADRAO_ARQUIVO))) == 4


def test_hash_diferente_na_nuvem_reprova_o_envio(estado):
    class Adulterada(MockCloudStore):
        def digest(self, blob):
            return "0" * 64

    r = backup.executar(estado, agora=AGORA, store=Adulterada(Path(estado.paths.cache) / "m"))
    assert not r.na_nuvem and "não confere" in r.nuvem_erro


def test_retencao_mantem_so_os_n_mais_novos(estado):
    pasta = estado.path(estado.paths.database).parent / backup.PASTA_LOCAL
    pasta.mkdir(parents=True)
    for dia in range(1, 6):
        (pasta / f"estado-202610{dia:02d}-030000.zip").write_bytes(b"x")
    (pasta / "outra-coisa.zip").write_bytes(b"y")  # não é desta rotina: nunca é apagado
    apagados = backup.apagar_antigos(pasta, manter=2)
    assert [p.name for p in apagados] == ["estado-20261001-030000.zip", "estado-20261002-030000.zip", "estado-20261003-030000.zip"]
    assert sorted(p.name for p in pasta.iterdir()) == ["estado-20261004-030000.zip", "estado-20261005-030000.zip", "outra-coisa.zip"]


def test_retencao_roda_depois_de_enviar(estado):
    for i in range(4):
        backup.executar(estado, agora=AGORA + timedelta(days=i), manter_local=2)
    pasta = estado.path(estado.paths.database).parent / backup.PASTA_LOCAL
    assert len(list(pasta.glob(backup.PADRAO_ARQUIVO))) == 2


def test_zip_corrompido_e_banco_ausente_viram_erro_claro(estado, tmp_path):
    ruim = tmp_path / "ruim.zip"
    ruim.write_bytes(b"isto nao e um zip")
    with pytest.raises(backup.BackupError, match="não passou na conferência"):
        backup.verificar_zip(ruim)
    estado.path(estado.paths.database).unlink()
    with pytest.raises(backup.BackupError, match="não existe"):
        backup.montar_zip(estado, tmp_path / "saida", AGORA)


def test_comando_devolve_0_ok_e_2_quando_so_a_nuvem_falhou(estado, monkeypatch, capsys):
    assert cmd_backup_state(estado, argparse.Namespace(no_cloud=False, keep=14)) == 0
    assert "copied and verified" in capsys.readouterr().out

    monkeypatch.setattr(backup, "build_cloud_store", lambda _s: None)
    assert cmd_backup_state(estado, argparse.Namespace(no_cloud=False, keep=14)) == 2
    assert "NOT saved" in capsys.readouterr().out

    assert cmd_backup_state(estado, argparse.Namespace(no_cloud=True, keep=14)) == 0


def test_backup_json_registra_quando_e_de_onde(estado, tmp_path):
    with zipfile.ZipFile(backup.montar_zip(estado, tmp_path / "saida", AGORA)) as zf:
        info = json.loads(zf.read("backup.json"))
    assert info["criado_em"].startswith("2026-10-20T03:00:00")
    assert info["arquivos"] >= 6


def test_sem_nuvem_configurada_o_backup_fica_so_no_computador(estado):
    from kids_story_factory.config import load_settings

    # a configuração que vem no repositório tem a nuvem desligada: o backup local continua funcionando
    settings = load_settings(root=estado.root, use_mocks=True, load_env_file=False)
    assert settings.cloud.provider == "none"
    r = backup.executar(settings, agora=AGORA)
    assert r.arquivo.exists() and not r.na_nuvem and "desligado" in (r.nuvem_erro or "")
