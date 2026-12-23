# Second Brain

> Turn a five-second voice note into an organized, transcribed entry in your personal
> knowledge base — no app to learn, no typing, no deciding where it goes beyond
> picking a Slack channel.

## The problem

Good ideas rarely show up at your desk. They show up in bed, in the shower, on a walk
between meetings — moments when sitting down to type is the last thing you want to do.
If you're juggling several projects at once, it gets worse: an idea about one project
competes with the one you just had about another, and by the time you finally sit down
to write, half of it is gone.

## The idea

What if capturing a thought took the same five seconds as sending a voice message to
a friend?

That's the whole system: a private Slack workspace, one channel per project. When an
idea shows up, you open the channel and record a voice note — no typing, no app to
learn, no deciding where it goes beyond picking the channel. That's the entire
interaction on your end.

## What happens next

Once an hour, a small background job checks for new voice notes. Each one gets:

1. **Transcribed** verbatim, in your own words.
2. **Cleaned up** into a proper note — a summary, the reasoning, any action items you
   mentioned, and a list of anything that stayed unclear and might be worth a
   follow-up recording.
3. **Routed** to the right project. If you didn't say which one out loud, it figures
   that out from context.
4. **Saved** into a personal knowledge vault on GitHub, organized by project, ready to
   sync straight into Obsidian on your phone or desktop.

A ✅ reaction on the original voice message tells you it's done. No dashboard, no app,
no database — the vault itself (Git) is the ledger of what was processed.

## The result

A running, organized, searchable record of what you were thinking about each project —
built entirely out of the time you already spend having ideas, with zero extra time
spent writing them down.

---

## How it works (technical)

```
  Slack (one channel per project)
        │
        │  files.list — new audio, no ✅ yet
        ▼
  Cloud Run Job  ◀── Cloud Scheduler (hourly)
        │
        │  0) estado/processados.json no vault já tem o file ID? pula (0 LLM)
        │  1) audio  → DeepSeek ASR (ffmpeg → WAV 16k) → verbatim transcript
        │  2) text   → DeepSeek Flash → structured JSON (cleanup, routing, actions)
        ▼
  GitHub (vault) ──► Obsidian Git ──► phone & desktop
        │
        └─ back to Slack: react ✅ (indicador visual, não é a fonte de verdade)
```

No webhook, no database, no queue. Polling instead of push because nothing here needs
real-time — the job runs hourly, costs a few seconds of CPU when there's nothing new.

### Idempotência

O estado de verdade mora no próprio vault: `estado/processados.json`, commitado junto
com as notas, mapeando o **file ID do Slack** (estável, não o slug gerado pelo modelo)
para o destino. O job consulta esse arquivo (e, como fallback, o `slack:` das notas já
existentes) **antes de baixar ou chamar o LLM**. A reação ✅ é só feedback visual: o
Slack gratuito esconde mensagens e reações depois de ~90 dias, então depender dela fazia
áudio antigo ser reprocessado para sempre. Por isso a janela é limitada a 85 dias e o
lookup é agnóstico de reação/estado efêmero do container.

### Canais especiais

Além de um canal por projeto, dois canais têm comportamento próprio:

- **`#toefl`** — o job manda uma tarefa por dia (fala/e-mail/redação); a resposta vem na
  thread e é corrigida **na hora** por um Cloud Run Service que recebe eventos do Slack
  (escala a zero, só acorda quando chega mensagem). Quarta é a revisão da semana.
- **`#diario`** — um áudio por dia vira bullets em `atividades/YYYY-MM.md`.

Nenhum dos dois vira pasta de projeto: `#toefl` não ingere áudio no GitHub e `#diario`
não gera nota por áudio.

## Setup

Step-by-step: [SETUP.md](SETUP.md).

## Stack

- **Slack** — capture surface. One channel = one project.
- **DeepSeek Flash** — transcrição via ASR (`/v1/tools/asr`, áudio convertido com ffmpeg) e estruturação via `deepseek-flash` (reasoning baixo).
- **Cloud Run Jobs + Cloud Scheduler** — the only compute, scale-to-zero, hourly.
- **GitHub + Obsidian Git** — the vault: versioned, synced to every device, plain
  Markdown.
- **Terraform** — the entire cloud footprint, five resources.

~560 lines of Python, no framework, no ORM, no test suite — this is a personal tool
sized to match the problem, not a product.
