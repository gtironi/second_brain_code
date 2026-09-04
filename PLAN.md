# Segundo Cérebro por Áudio — Decisões e Plano

> **v2** — 2026-09-03. Trocou Google Drive por Slack, e o repositório de notas virou vault
> do Obsidian. Código escrito, falta você conectar as contas e dar o deploy.
> O passo a passo operacional está no [README.md](README.md); aqui ficam as **decisões**.

---

## 1. A ideia

Gravo um áudio no canal do Slack do projeto → o texto estruturado aparece no meu vault do
Obsidian, versionado no GitHub, na pasta certa.

É um **inbox de voz com roteamento**. Não é assistente, não é chat, não é tempo real.

---

## 2. O que o Slack resolveu (e por que valeu a troca)

O ponto mais frágil da v1 (Drive) era o roteamento: eu jogava tudo numa pasta e o modelo
tinha que **adivinhar** de qual projeto era. Isso erra, e erra de um jeito chato — a nota
vai pro lugar errado e você só descobre semanas depois.

**Canal = projeto.** A decisão passa a ser sua, no momento em que você grava, custando um
toque a mais. O modelo só decide quando você joga em `#notas_gerais` — e aí ele usa os
`README.md` dos projetos como índice, que era o desenho da v1.

De brinde: o Slack tem app bom no celular, mic nativo, e o áudio fica visível e pesquisável.

---

## 3. As quatro decisões de arquitetura

### 3.1a. `files.list`, não `conversations.history` por canal 🐛 achado em teste real

Descoberto rodando contra o Slack de verdade, não em teoria: chamar
`conversations.history` uma vez por canal, em sequência rápida (9 canais = 9 chamadas),
faz o Slack devolver `ok:true` com `messages: []` de forma **intermitente e silenciosa**
para apps não listados no Marketplace — sem erro, sem 429, só a lista vazia. Reproduzi
isso três vezes seguidas antes de identificar o padrão.

**Troca: `files.list`.** Uma chamada só, retorna todos os áudios do workspace inteiro
(com o canal de cada um já incluído), independente de quantos canais existem. Pra saber
o `ts` da mensagem (necessário pra reagir) e se já tem ✅, mais duas chamadas — mas só
por **áudio candidato**, não por canal. Testado 3x seguidas sem falha depois da troca, e
validado com um run real (3 áudios → 3 notas commitadas → 3 reações aplicadas →
reprocessamento correto: 0 pendentes na rodada seguinte).

### 3.1b. Polling, não webhook ⚠️ discordei de você aqui

Você propôs Events API + webhook. O que isso custa:

- endpoint HTTPS **público** (adeus "só roda quando eu preciso")
- verificação de assinatura HMAC do Slack em toda request
- **ack em menos de 3 segundos** — que briga com cold start de Cloud Run escalado a zero;
  a saída seria receber → despachar pra outro lugar → responder, ou pagar CPU sempre ligada
- tratar retry e duplicata (o Slack reenvia quando o ack demora)

E o que isso te dá: ver a nota **1 hora antes**. Você disse duas vezes que não precisa de
tempo real.

**Escolha: `conversations.history` de hora em hora, das 8h às 23h.** Zero superfície pública,
zero assinatura, zero retry. O Scheduler é grátis e o job custa segundos de CPU quando não
tem nada.

Se a espera te incomodar, o webhook é um Cloud Run Service de ~40 linhas na frente do mesmo
job. Fica no backlog, não no MVP.

### 3.2. Estado = reação na mensagem ⭐

Polling precisa saber o que já foi processado. Em vez de banco ou arquivo de cursor:

| Reação | Estado |
|---|---|
| nenhuma | pendente |
| ✅ | processado |
| ❌ | falhou |

Auditável dentro do próprio Slack, sem nada pra manter. E reagir ✅ na mão vira
**"ignora esse áudio"** de graça.

Detalhe que importa: o ✅ só é aplicado **depois do push dar certo**. Se o push falhar, nada
foi marcado e o próximo ciclo repete — o pior modo de falha aqui seria marcar como feito
uma nota que se perdeu.

### 3.3. Gemini transcreve **e** estrutura, via Vertex AI

Some o Speech-to-Text: ele exigiria bucket GCS + upload + operação assíncrona, que seria a
parte mais chata do sistema. O Gemini Flash come o áudio direto — um SDK só no código todo.

**Duas chamadas, não uma** (foi sua dúvida): a chamada 1 pede transcrição **verbatim** e
devolve texto puro, que vai cru pro `<details>` da nota; a chamada 2 limpa e estrutura. Se
uma coisa der errado você sabe qual das duas foi, e a fonte da verdade nunca se perde.

Ressalva honesta: é um LLM transcrevendo, não um ASR. Ele tende a *arrumar* um pouco mesmo
mandado transcrever verbatim, e não tem timestamp nem confiança por palavra. Se na prática a
transcrição vier limpa demais pro seu gosto, aí o Speech-to-Text volta à mesa.

E **Vertex AI, não API key do AI Studio**: cobra no seu projeto GCP (queima o crédito que
você já tem) e autentica por IAM da service account. Uma chave a menos pra guardar — sobram
dois segredos no sistema inteiro: token do Slack e PAT do GitHub.

### 3.4. O áudio **não** é commitado

Você falou em "gerar o texto ao lado do áudio". Não faça isso: 5 min de voz são alguns MB, o
histórico do git nunca esquece, e o Obsidian Git sincroniza tudo isso pro seu celular. Em um
ano você tem um vault de gigabytes que demora a clonar.

O áudio fica no Slack, e o frontmatter guarda o **permalink**. Um clique e você ouve o
original.

> Ponto cego: no plano grátis o Slack apaga arquivos depois de 90 dias. Se você quiser o
> áudio pra sempre, o caminho é um bucket GCS (centavos) — mas eu só faria isso depois de
> descobrir que sente falta.

---

## 4. Arquitetura

```
  Slack (canal = projeto)
        │
        │  conversations.history — audios sem ✅, ultimos 7 dias
        ▼
  Cloud Run Job  ◀── Cloud Scheduler  (0 8-23 * * *, America/Sao_Paulo)
        │
        │  1) audio  → Gemini Flash → transcricao verbatim
        │  2) texto  → Gemini Flash → JSON (limpeza, acoes, obscuros, rota)
        ▼
  GitHub (vault) ──► Obsidian Git ──► celular e desktop
        │
        └─ de volta ao Slack: reage ✅
```

Cinco serviços GCP: Cloud Run Job, Cloud Scheduler, Artifact Registry, Secret Manager,
Vertex AI. Nenhum com custo fixo mensal.

**Anti-escopo** (escrito pra ninguém — nem um agente de IA — inventar moda depois): sem
webhook, sem banco, sem Pub/Sub, sem interface web, sem embeddings/RAG, sem Speech-to-Text,
sem bucket, sem testes automatizados, sem CI/CD, sem áudio no git.

---

## 5. Formato da nota

```markdown
---
data: 2026-09-03T21:40:00-03:00
projeto: noma
tipo: ideia
titulo: "Ideia de precificacao por trecho"
tags: [pricing, arquitetura]
canal: noma
confianca_roteamento: alta
roteamento: "veio do canal #noma"
audio: "audio_clip.m4a"
slack: https://xxx.slack.com/archives/...
---

# Ideia de precificação por trecho

## Resumo          ← o que você lê em 3 meses pra lembrar do que se trata
## Nota            ← o texto limpo: gramática, ordem, bullets. Sem inventar nada.
## Ações           ← checkbox, só o que você disse que precisa ser feito
## Pontos que ficaram obscuros   ← o que o modelo não entendeu e você precisa clarificar

<details><summary>Transcrição original</summary> … verbatim … </details>
```

Três escolhas de propósito: **frontmatter YAML** porque Obsidian, agentes de IA e `grep`
leem sem esforço; **transcrição crua junto**, porque se a limpeza estragar algo a fonte
continua ali; e **"pontos obscuros" dentro do arquivo**, que é o que você pediu — o modelo
te devolve o que *ele* não entendeu, e você clarifica com outro áudio.

---

## 6. Estado atual — o que já está escrito

```
app/main.py     orquestracao ..................... 111 linhas
app/slack.py    pendentes, download, reacoes ..... 136
app/vault.py    git + geracao do markdown ........ 177
app/llm.py      transcrever + estruturar ......... 101
app/config.py   env vars .......................... 36
app/prompts/    transcrever.md, estruturar.md
infra/          terraform (valida, `fmt` limpo) .. 250
deploy.ps1      build + apply .................... 55
```

561 linhas de Python, dentro da meta. Tudo o que dá pra escrever sem as suas contas está
escrito, incluindo o `--dry-run` pra você iterar prompt localmente sem gastar deploy.

---

## 7. O que falta — só o que exige você

1. **Repositório privado do vault** + `projetos/<slug>/README.md` de cada projeto vivo.
   *É o trabalho mais importante e o mais chato.* Roteamento ruim quase sempre é README ruim.
2. **Obsidian** apontado pro vault, plugin Obsidian Git com auto-pull (desktop e Android).
3. **Slack app** pelo manifesto que está no README, canais criados com nome = slug, bot
   convidado em cada um.
4. **PAT** fine-grained do GitHub (`Contents: read/write`, só nesse repo).
5. **Projeto GCP** com billing, `infra/terraform.tfvars` preenchido.
6. `.\deploy.ps1 -Bootstrap`.

Depois: **grave 3 áudios de teste diferentes** — uma ideia clara, um despejo confuso, e um
que menciona o projeto explicitamente — rode `python app\main.py --dry-run` e leia a saída.
É aqui que você ajusta `app/prompts/estruturar.md` até a nota sair do jeito que te agrada.
Não pule esse passo: o resto é infra previsível, isso aqui é o produto.

---

## 7b. Validado com dados reais em 2026-09-03

Rodei o pipeline inteiro contra o workspace e o vault reais, não só localmente com
`--dry-run`:

- vault criado em [github.com/gtironi/segundo-cerebro](https://github.com/gtironi/segundo-cerebro), com os 8 READMEs de projeto preenchidos de verdade (não mais `TODO`)
- 3 áudios gravados nos canais `#noma`, `#llm_scheduler` e `#notas_gerais`
- pipeline completo rodado sem `--dry-run`: transcreveu, estruturou, **commitou e deu
  push** no vault, e **marcou ✅** nos 3 áudios no Slack
- roteamento correto nos 3 casos, incluindo o `#notas_gerais` → `licitacao` decidido
  **só pelo conteúdo**, sem o canal dizer o projeto — validou a peça mais arriscada do
  desenho
- reprocessamento confirmado idempotente: rodar de novo achou 0 pendentes
- `audio/aac` funcionou de primeira contra o Gemini, sem precisar do fallback pra
  `audio/mp4`

O que ainda não foi testado: o Cloud Run Job em si (rodou tudo local até aqui) e o
`#notas_gerais` como inbox de verdade ao longo de vários dias de uso.

## 8. Riscos

| Risco | Gravidade | Quando descobre | Saída |
|---|---|---|---|
| Gemini recusa o container `.mp4` do clip do Slack | **Alta** | primeiro áudio | mapa `MIME_GEMINI` já traduz pra `audio/aac`; se falhar, `ffmpeg` no Dockerfile |
| Clip de voz nativo indisponível no plano grátis | Média | ao criar o workspace | gravar no app nativo do celular e anexar o arquivo — funciona igual |
| Transcrição "limpa demais", perde o jeito da sua fala | Média | teste dos 3 áudios | endurecer o prompt; em último caso, Speech-to-Text |
| Modelo inventa conteúdo que você não falou | Média | teste dos 3 áudios | regra 1 do prompt + transcrição crua salva |
| Conflito no git (você editou no Obsidian offline) | Baixa | quando acontecer | o job já faz `pull --rebase --autostash` |
| Slack apaga o áudio em 90 dias (plano grátis) | Baixa | daqui a 3 meses | bucket GCS, se sentir falta |
| PAT expira e o push falha calado | Baixa | quando acontecer | job sai com exit ≠ 0, execução aparece como falha |

---

## 9. Custo

Ordem de grandeza: Cloud Run Job com ~16 execuções/dia de poucos segundos fica dentro ou
muito perto do free tier; Scheduler dá 3 jobs grátis e você usa 1; Artifact Registry são
centavos de storage; Gemini Flash cobra poucos tokens por segundo de áudio, o que dá frações
de centavo por nota. Slack, GitHub e Obsidian: R$ 0.

**O crédito Google não sente.** Custo não é restrição de design aqui — a restrição real é o
sistema ser simples o bastante pra você não abandonar em três semanas.

---

## 10. Backlog (não implementar agora)

- Webhook (Events API) se a espera de 1h incomodar — Cloud Run Service de ~40 linhas
- Nota que fala de N projetos → dividir em N arquivos
- `INDEX.md` por projeto, regerado a cada commit
- Reprocessar: tirar o ✅ da mensagem e deixar rodar de novo
- Aceitar mensagem de texto, não só áudio
- Bot responder na thread com o link da nota que gerou
- Digest semanal; busca semântica sobre o vault

---

## 11. Próximo passo

Criar o workspace do Slack e testar **uma coisa só**: gravar um clip de voz num canal e ver
se o `mimetype` que chega é digerível pelo Gemini. É o único ponto capaz de forçar mudança
(`ffmpeg` no container). Tudo o mais é execução previsível.
