# Segundo Cérebro

Falo um áudio num canal do Slack → uma hora depois a nota estruturada aparece no meu
vault do Obsidian, versionada no GitHub, na pasta do projeto certo.

**Canal do Slack = projeto = pasta do vault.** O roteamento é resolvido pela interface,
não por adivinhação do modelo.

```
#noma  ──┐
#pet     ├──► Cloud Run Job (de hora em hora) ──► Gemini ──► GitHub ──► Obsidian
#inbox ──┘         │                                                      (celular
                   └─ reage ✅ na mensagem                                 e desktop)
```

O desenho, as decisões e o que ficou de fora estão no [PLAN.md](PLAN.md).

---

## Setup

Cinco etapas. Uma hora, no total.

### 1. Vault (GitHub + Obsidian)

Crie um repositório **privado** — ele é ao mesmo tempo o vault do Obsidian e o destino
das notas. Estrutura mínima:

```
projetos/
  noma/
    README.md      <- descrição do projeto (o modelo lê isso pra rotear o inbox)
    notas/
inbox/
```

O `README.md` de cada projeto é a peça mais importante do sistema. 5–10 linhas:

```markdown
# Noma

**Slug:** noma
**Status:** em construção
**O que é:** plataforma de viagens com [X], para [público].
**Assuntos que caem aqui:** arquitetura, produto, pricing, integração com fornecedor.
```

No Obsidian (desktop e Android): abra o repositório como vault e instale o plugin
**Obsidian Git**, com auto-pull ligado. É o que traz as notas pro celular.

Depois, crie um **PAT fine-grained** no GitHub, com acesso só a esse repositório e
permissão `Contents: Read and write`.

### 2. Slack

Crie um workspace grátis só seu. Em <https://api.slack.com/apps> → *Create New App* →
**From an app manifest**, e cole:

```yaml
display_information:
  name: Segundo Cerebro
features:
  bot_user:
    display_name: segundo-cerebro
    always_online: false
oauth_config:
  scopes:
    bot:
      - channels:history
      - channels:read
      - groups:history
      - groups:read
      - files:read
      - reactions:read
      - reactions:write
      - chat:write
settings:
  org_deploy_enabled: false
  socket_mode_enabled: false
  token_rotation_enabled: false
```

Instale no workspace e guarde o **Bot User OAuth Token** (`xoxb-...`).

Crie um canal por projeto, **com o nome igual ao slug da pasta** (`#noma` → `projetos/noma/`),
mais um `#notas_gerais`. Em cada canal: `/invite @segundo-cerebro`.

> O bot só enxerga canal em que foi convidado. Canal sem convite é invisível pra ele — o
> que é uma forma barata de ter canal privado que o sistema ignora.

**Canais especiais** (não viram pasta de projeto):

- `#toefl` — estudo. Todo dia útil chega uma tarefa (fala/e-mail/redação); você responde
  **na thread da própria mensagem** e a correção volta na hora. Quarta é revisão, quinta
  é folga.
- `#diario` — você manda um áudio por dia contando o que fez; vira bullets em
  `atividades/YYYY-MM.md` (um arquivo por mês).

Crie os dois e faça `/invite @segundo-cerebro` em cada um.

### Event Subscriptions (correção do TOEFL em tempo real)

Depois do primeiro deploy, pegue a URL do serviço (output `url_eventos`) e em
<https://api.slack.com/apps> → *Event Subscriptions*:

1. Ligue **Enable Events**.
2. **Request URL**: `https://<url_eventos>/slack/eventos` (o Slack valida na hora).
3. Em **Subscribe to bot events**, adicione `message.channels` (e `message.groups` se o
   `#toefl` for privado).
4. Em *Basic Information* → **App Credentials**, copie o **Signing Secret** e coloque em
   `slack_signing_secret` no `terraform.tfvars`; rode `.\deploy.ps1` de novo.

### 3. GCP

```powershell
gcloud auth login
gcloud config set project SEU_PROJETO
```

Projeto com billing ativo (é onde o crédito Google é queimado). O Terraform habilita as
APIs sozinho.

### 4. Configuração

```powershell
Copy-Item infra\terraform.tfvars.example infra\terraform.tfvars
notepad infra\terraform.tfvars
```

Confirme o `gemini_model` (padrão `gemini-2.5-flash-lite`) e `gcp_location` (padrão
`global`). A transcrição roda via Vertex AI com a service account do job (IAM), sem
API key do Gemini. O teto mensal estimado é `teto_custo_brl` (padrão R$ 20).

### 5. Deploy

Windows (PowerShell) e Linux/macOS (bash) têm o script equivalente — use o da sua máquina:

```powershell
.\deploy.ps1 -Bootstrap     # Windows
```

```bash
./deploy.sh --bootstrap     # Linux/macOS
```

O bootstrap existe porque há um ovo-e-galinha: o Cloud Run Job/Service não sobe sem imagem,
e a imagem não sobe sem o Artifact Registry. Ele cria o registry, builda, e só então aplica
o resto. Nos deploys seguintes, rode sem flag (`.\deploy.ps1` / `./deploy.sh`).

Pré-requisitos no Linux/macOS, se ainda não tiver:

```bash
brew install --cask google-cloud-sdk
gcloud auth login
gcloud auth application-default login   # o Terraform usa essas credenciais
gcloud config set project SEU_PROJETO
```

---

## Uso

Grave o áudio no canal do projeto. Pronto, acabou o seu trabalho.

De hora em hora (8h–23h) o job acorda. Se não tem áudio novo, gasta ~5 segundos e morre.

**As reações são o painel de controle visual** (a fonte de verdade de idempotência é
`estado/processados.json` no vault):

| Reação | Significado |
|---|---|
| nenhuma | pendente, vai ser processado no próximo ciclo |
| ✅ | processado, a nota está no vault |
| ❌ | deu erro — veja o log |

Reagir ✅ **na mão** em um áudio novo (não presente no livro-caixa) faz o job ignorá-lo.

```powershell
# não quero esperar o cron
gcloud run jobs execute segundo-cerebro --region us-central1

# o que aconteceu na última execução
gcloud beta run jobs logs tail segundo-cerebro --region us-central1
```

---

## Rodar local (pra mexer nos prompts)

Iterar prompt em produção é lento e caro. Local, o ciclo é de segundos:

```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r app\requirements.txt

gcloud auth application-default login
gcloud auth application-default set-quota-project SEU_PROJETO

$env:SLACK_BOT_TOKEN = "xoxb-..."
$env:GITHUB_REPO     = "gtironi/segundo-cerebro"
$env:GITHUB_PAT      = "github_pat_..."
$env:GCP_PROJECT     = "SEU_PROJETO"
$env:GCP_LOCATION    = "global"
$env:GEMINI_MODEL    = "gemini-2.5-flash-lite"

python app\main.py --dry-run
```

`--dry-run` processa de verdade (baixa e transcreve) e **imprime o texto na tela**, sem
commitar nada e sem marcar nada no Slack.

Variáveis relevantes no deploy:

- `GCP_PROJECT`, `GCP_LOCATION` (padrão `global`)
- `GEMINI_MODEL` (padrão `gemini-2.5-flash-lite`)
- `TETO_CUSTO_BRL` (padrão `20.0`) — teto mensal estimado em reais; ao atingir, o job
  grava `estado/bloqueio.json` no vault, avisa uma vez no Slack em `CANAL_ALERTA` e para
  até você apagar o bloqueio/mexer no teto
- `USD_BRL` (padrão `5.5`) — câmbio usado só na estimativa; tokens e custo ficam em
  `estado/uso.json` e `estado/uso.md` no vault
- `CANAL_ALERTA` (padrão `notas_gerais`)
- `MAX_AUDIOS_DIA` (padrão `10`) e `MAX_AUDIOS_RUN` (padrão `25`) — disjuntores de
  volume; se dispararem, o job grava `estado/bloqueio.json` no vault e para até você
  apagar esse arquivo

Os prompts são arquivos `.md` soltos de propósito: você mexe neles sem rebuildar imagem, e
o `git diff` te mostra o que mudou quando o roteamento piorar.

---

## Estrutura

```
app/
  main.py      orquestração: clona, itera, comita, reage
  slack.py     achar áudio pendente, baixar, reagir, postar/ler thread
  llm.py       transcrever() e gerar_texto() via Gemini Flash-Lite/Vertex (REST)
  vault.py     git + geração do markdown + atividades/YYYY-MM.md
  config.py    env vars
  toefl.py     tarefa do dia, revisão e correção na thread
  diario.py    áudio do #diario -> atividades/YYYY-MM.md
  eventos.py   Cloud Run Service: webhook do Slack (correção em tempo real)
  prompts/     os prompts, editáveis
infra/         terraform: job, serviço de eventos, scheduler, secrets, registry, IAM
deploy.ps1     build + apply
```

---

## Quando der errado

| Sintoma | Causa provável |
|---|---|
| `Slack devolveu HTML` ao baixar | falta o escopo `files:read`, ou o app não foi reinstalado depois de adicionar escopo |
| bot não vê nenhum canal | faltou `/invite @segundo-cerebro` |
| `mimetype nao mapeado` no log | formato de áudio novo — veja `MIME_GEMINI` em `app/slack.py` |
| Gemini recusa o áudio | veja o log; o `llm.py` tenta os mimetypes em `MIME_GEMINI` |
| job falha com `teto mensal` | R$ 20 (ou `TETO_CUSTO_BRL`) atingido: apague `estado/bloqueio.json` depois de autorizar |
| `git push` falha | PAT expirou, ou não tem `Contents: write` |
| áudio grande falha | ~20MB é o teto do request inline (uns 20–40 min de voz) |

O job sai com **exit code ≠ 0** quando alguma nota falha, então a execução aparece como
falha no Cloud Run em vez de errar em silêncio.
