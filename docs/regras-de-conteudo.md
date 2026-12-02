# Regras de conteúdo

As ferramentas fazem o vídeo; quem publica responde por ele. Estas são as regras que o projeto segue por padrão.
Os agentes e skills do Claude Code já as aplicam, e `CLAUDE.md` as resume para a IA.

## 1. Convite para curtir e se inscrever (padrão do projeto)

Todo vídeo convida o público, de forma amigável e sem insistência, **no começo e no fim**:

| Tipo | Como |
|---|---|
| Documentário | botão animado depois do gancho + botões no fim + convite narrado no fechamento |
| História infantil | só uma frase **visual, dirigida aos pais**, no começo e no fim; nunca narrada, nunca pedindo às crianças |
| Aula técnica | card de abertura + tela final + rodapé da descrição |
| Vídeo avulso | rodapé da descrição |
| Reels/Shorts | "curte e segue" (Instagram) / "se inscreve" (YouTube); arquivo único cita as duas plataformas |

Os textos ficam na configuração (`fabrica/config/settings.yaml`, `aulas-tecnicas/brand/marca.json`). Ver [personalizar.md](personalizar.md).

## 2. Chamada do seu serviço (opcional, desligada por padrão)

Se você quer que o vídeo termine oferecendo um serviço seu ("quer vídeos assim? fala comigo no direct"), preencha os
textos de chamada na configuração. Vazio = desligado. Mesmo ligada, **nunca** entra em conteúdo infantil, vídeo de
família nem conteúdo eleitoral.

## 3. Conteúdo infantil

- No YouTube, marque o vídeo como **"feito para crianças"** (exigência da COPPA/FTC e das regras do YouTube); a fábrica
  já faz isso nas histórias infantis.
- Sem oferta comercial, sem pedir ação às crianças, sem dados pessoais de crianças reais.
- Personagens baseados em crianças reais: só com autorização dos responsáveis, e nunca publique fotos originais.

## 4. Inteligência artificial e transparência

- **Declaração da plataforma**: marque "conteúdo alterado ou sintético" no YouTube/Instagram sempre que o vídeo
  mostrar algo realista que não aconteceu. A fábrica já marca nas histórias e documentários
  (`youtube.contains_synthetic_media: true`); no vídeo avulso e no Reels, marque a opção ao enviar.
- **Aviso na tela** de que foi feito com IA: opcional no geral, mas **obrigatório em conteúdo eleitoral no Brasil**
  (Res. TSE nº 23.610/2019, alterada pela Res. 23.732/2024: rótulo explícito, e deepfake proibido). Outros países e
  plataformas podem exigir também; confira antes de publicar.
- Sem rosto nem nome de pessoa real em prompt de imagem ou vídeo gerado.

## 5. Fatos e fontes

- Só número com fonte lida. Cada clipe registra as fontes em `fontes/VERIFICACAO.md`.
- Saúde: só fonte primária (ministério, OMS, bula), tom neutro, reconferir antes de postar.
- Política/eleição: equilíbrio entre os lados e revisão humana antes de publicar.
- O agente `revisor-de-roteiro` confere fatos antes de gastar voz e imagem.

## 6. Direitos autorais

- **Música**: só trilha própria (gerada pela ElevenLabs Music ou pelas trilhas procedurais da fábrica) ou com licença
  que permita uso comercial. Música de terceiros gera reivindicação e pode **bloquear** o vídeo no mundo todo.
- **Imagens e vídeos de terceiros**: só com licença livre (crédito como a licença pede) ou **autorização escrita** do
  dono. Guarde a autorização em `docs/autorizacoes/` do seu projeto. Transmissão de TV/esporte: não.
- Marca registrada de terceiros (logo, estampa): só com decisão consciente do responsável.

## 7. Dados pessoais (LGPD)

Não mostre nome, telefone, documento, e-mail ou endereço de clientes, alunos ou terceiros em vídeo, legenda,
descrição ou nome de arquivo. Em gravação de tela, recorte ou cubra.

## 8. Publicação

Nenhum agente publica sozinho. Publicar é sempre decisão humana, pelo app, e primeiro como **privado** ou
**não listado** para conferir.
