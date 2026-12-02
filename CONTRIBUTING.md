# Como contribuir

Obrigado por querer melhorar a fábrica! Sugestões, correções e novas ideias são bem-vindas.

## Antes de começar

- Abra uma **issue** explicando o problema ou a ideia antes de um pull request grande.
- Falha de segurança: não abra issue pública; veja [SECURITY.md](SECURITY.md).

## Ambiente

```powershell
powershell -ExecutionPolicy Bypass -File .\instalar.ps1   # responda "S" às ferramentas de desenvolvimento
```

Ou, à mão, dentro de `fabrica/`:

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.lock -r requirements-dev.txt
.venv\Scripts\python.exe -m pip install -e . --no-deps
.venv\Scripts\python.exe -m pip install pre-commit; .venv\Scripts\pre-commit.exe install
```

## Testes (nenhum gasta dinheiro)

| O quê | Comando (na raiz, com o Python do `fabrica\.venv`) |
|---|---|
| Fábrica, rápido (~15 s) | `cd fabrica; python -m pytest -m "not slow and not paid"` |
| Fábrica, completo (~8 min, sobe o app) | `cd fabrica; python -m pytest -m "not paid"` |
| Aulas técnicas | `python -m pytest aulas-tecnicas/tests` |
| Código comum dos clipes | `python -m pytest clipes/_comum` |
| Lint | `python -m ruff check fabrica/src fabrica/tests clipes/_comum` |

O CI (`.github/workflows/ci.yml`) roda lint e testes rápidos a cada push e o completo na `main`.

## Regras do projeto

- **Toda função nova que a pessoa que opera o app precisa usar ganha botão no app** (skill `novo-botao-no-app`).
- Mudança de estilo "para sempre" muda o toolkit e o guia de estilo (ex.: `aulas-tecnicas/STYLE.md`),
  nunca só um vídeo.
- Nada de segredo, vídeo, áudio, foto de pessoa real ou material de terceiros sem licença no Git (o `pre-commit` ajuda).
- Textos para o usuário em português do Brasil, simples. Código e nomes internos podem ficar em inglês.
- Commits pequenos, mensagem dizendo o porquê.
