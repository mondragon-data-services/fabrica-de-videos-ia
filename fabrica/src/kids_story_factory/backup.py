"""Backup do estado do app: banco, fila de tarefas e controle da nuvem, para uma pasta local e para o acervo no Azure.

O que entra: o banco SQLite (cópia consistente pela API de backup do próprio SQLite — o arquivo está em modo WAL e o app pode
estar escrevendo), tudo de ``data/`` (fila, manifestos, vídeos avulsos, auditorias, índice da nuvem) e a pasta ``input/``.
O que NÃO entra, de propósito: ``secrets/`` (tokens e chaves; refazem-se com os comandos de login), vídeos e imagens
(os vídeos já moram no Azure; ``output/`` e ``cache/`` são regeneráveis) e a própria pasta ``data/backups/``.

O envio ao Azure usa o mesmo ``CloudStore`` dos vídeos (mesmo login, sem chave) e só dá certo depois de reler o arquivo da
nuvem e conferir o hash. Fica em ``_backups/estado/AAAA/MM/`` no contêiner do acervo.

Comando: ``kids-story-factory backup-state`` (ver ``docs/backup.md`` para agendar e restaurar).
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from kids_story_factory.cloud import CloudError, CloudStore, build_cloud_store, sha256_of
from kids_story_factory.config import Settings

PREFIXO_NUVEM = "_backups/estado"
PASTA_LOCAL = "backups/auto"          # dentro de data/
PADRAO_ARQUIVO = "estado-*.zip"
PASTAS_FORA = {"backups"}              # relativas a data/: os próprios backups (e os feitos à mão antes de mudanças grandes)
SUFIXOS_FORA = (".sqlite-wal", ".sqlite-shm", ".baixando", ".tmp")


class BackupError(RuntimeError):
    """O backup não pôde ser feito ou não passou na conferência (motivo em português simples)."""


@dataclass
class Relatorio:
    arquivo: Path
    bytes: int
    arquivos: int
    blob: str | None = None            # nome no acervo quando o envio deu certo
    nuvem_erro: str | None = None      # motivo quando o envio falhou (o backup local continua valendo)
    apagados: list[Path] = field(default_factory=list)

    @property
    def na_nuvem(self) -> bool:
        return self.blob is not None


def copia_consistente_do_banco(banco: Path, destino: Path) -> None:
    """Copia o SQLite sem pegar o arquivo no meio de uma escrita (API de backup, não cópia de arquivo)."""
    with closing(sqlite3.connect(banco)) as origem, closing(sqlite3.connect(destino)) as copia:
        origem.backup(copia)


def _entra(relativo: Path) -> bool:
    if relativo.parts and relativo.parts[0] in PASTAS_FORA:
        return False
    if relativo.name.startswith("database.sqlite"):  # o banco entra pela cópia consistente, não pelo arquivo
        return False
    return not relativo.name.endswith(SUFIXOS_FORA)


def _arquivos(pasta: Path, prefixo: str, filtro) -> list[tuple[Path, str]]:
    if not pasta.is_dir():
        return []
    achados = []
    for caminho in sorted(p for p in pasta.rglob("*") if p.is_file()):
        relativo = caminho.relative_to(pasta)
        if filtro(relativo):
            achados.append((caminho, f"{prefixo}/{relativo.as_posix()}"))
    return achados


def montar_zip(settings: Settings, destino: Path, agora: datetime) -> Path:
    """Cria ``estado-AAAAMMDD-HHMMSS.zip`` em ``destino`` e confere que o banco de dentro está íntegro."""
    banco = settings.path(settings.paths.database)
    if not banco.exists():
        raise BackupError(f"o banco {banco} não existe; nada para guardar")
    dados = banco.parent
    entrada = settings.path("input")  # fixa: paths.input pode ser o link da planilha do Google, não um arquivo
    destino.mkdir(parents=True, exist_ok=True)
    zip_path = destino / f"estado-{agora:%Y%m%d-%H%M%S}.zip"
    parcial = zip_path.with_name(zip_path.name + ".tmp")
    arquivos = _arquivos(dados, "data", _entra) + _arquivos(entrada, "input", lambda r: not r.name.endswith(SUFIXOS_FORA))
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "database.sqlite"
        copia_consistente_do_banco(banco, copia)
        with zipfile.ZipFile(parcial, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(copia, "database.sqlite")
            for caminho, nome in arquivos:
                zf.write(caminho, nome)
            zf.writestr("backup.json", json.dumps({
                "criado_em": agora.isoformat(), "arquivos": len(arquivos) + 1,
                "banco_original": str(banco), "versao": settings.project.version}, ensure_ascii=False, indent=1))
    parcial.replace(zip_path)
    verificar_zip(zip_path)
    return zip_path


def verificar_zip(zip_path: Path) -> None:
    """O zip abre, não tem arquivo corrompido e o banco de dentro passa no integrity_check."""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            ruim = zf.testzip()
            if ruim:
                raise BackupError(f"arquivo corrompido dentro do backup: {ruim}")
            with tempfile.TemporaryDirectory() as tmp:
                zf.extract("database.sqlite", tmp)
                with closing(sqlite3.connect(Path(tmp) / "database.sqlite")) as banco:
                    resultado = banco.execute("pragma integrity_check").fetchone()[0]
    except (zipfile.BadZipFile, KeyError, sqlite3.DatabaseError) as exc:
        raise BackupError(f"o backup {zip_path.name} não passou na conferência ({type(exc).__name__})") from exc
    if resultado != "ok":
        raise BackupError(f"o banco dentro do backup falhou no integrity_check: {resultado}")


def nome_na_nuvem(zip_path: Path, agora: datetime) -> str:
    return f"{PREFIXO_NUVEM}/{agora:%Y}/{agora:%m}/{zip_path.name}"


def enviar(store: CloudStore, zip_path: Path, blob: str) -> None:
    """Envia e só aceita depois de reler da nuvem: mesmo tamanho e mesmo hash."""
    digest = sha256_of(zip_path)
    store.put(zip_path, blob, digest)
    guardado = store.head(blob)
    if not guardado or guardado.get("size") != zip_path.stat().st_size:
        raise CloudError("o arquivo enviado não aparece com o mesmo tamanho no acervo")
    if store.digest(blob) != digest:
        raise CloudError("o arquivo no acervo não confere com o original (hash diferente)")


def apagar_antigos(pasta: Path, manter: int) -> list[Path]:
    """Mantém os ``manter`` backups locais mais novos desta rotina (só ``estado-*.zip``) e devolve o que apagou."""
    zips = sorted(pasta.glob(PADRAO_ARQUIVO))
    sobra = zips[:-manter] if manter > 0 else []
    for velho in sobra:
        velho.unlink()
    return sobra


def executar(settings: Settings, *, nuvem: bool = True, manter_local: int = 14, agora: datetime | None = None,
             store: CloudStore | None = None) -> Relatorio:
    agora = agora or datetime.now(UTC)
    pasta = settings.path(settings.paths.database).parent / PASTA_LOCAL
    zip_path = montar_zip(settings, pasta, agora)
    with zipfile.ZipFile(zip_path) as zf:
        arquivos = len(zf.namelist())
    relatorio = Relatorio(arquivo=zip_path, bytes=zip_path.stat().st_size, arquivos=arquivos)
    if nuvem:
        try:
            destino = store or build_cloud_store(settings)
            if destino is None:
                raise CloudError("o acervo na nuvem está desligado (cloud.provider)")
            blob = nome_na_nuvem(zip_path, agora)
            enviar(destino, zip_path, blob)
            relatorio.blob = blob
        except CloudError as exc:
            relatorio.nuvem_erro = str(exc)
    # só apaga cópias antigas se este backup ficou guardado em algum lugar além do disco local
    if relatorio.na_nuvem or not nuvem:
        relatorio.apagados = apagar_antigos(pasta, manter_local)
    return relatorio
