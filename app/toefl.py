"""TOEFL: tarefa diaria, correcao na thread e revisao semanal.

A correcao em tempo real roda no servico (eventos.py); o envio da tarefa e a
revisao de quarta rodam no job (main.py). O historico fica em toefl/diario.json.
"""

import logging
from datetime import datetime
from pathlib import Path

from slack import MIME_GEMINI

log = logging.getLogger(__name__)

ESTADO = "toefl/diario.json"
PROMPTS = Path(__file__).parent / "prompts"

# weekday() do Python: seg=0 ... dom=6. Sex..Ter = 5 tarefas; qua = revisao; qui = nada.
ACOES = {4: "speaking", 5: "email", 6: "speaking", 0: "essay", 1: "speaking", 2: "revisao"}


def acao_do_dia(quando: datetime) -> str | None:
    return ACOES.get(quando.weekday())


def executar(sl, v, llm, cfg, agora: datetime) -> bool:
    """Envia a tarefa do dia (>= hora_toefl) ou a revisao de quarta. Idempotente."""
    acao = acao_do_dia(agora)
    if not acao or agora.hour < cfg.hora_toefl:
        return False
    canal = sl.canal_id(cfg.canal_toefl)
    if not canal:
        log.warning("canal #%s nao encontrado (convide o bot)", cfg.canal_toefl)
        return False

    hoje = agora.strftime("%Y-%m-%d")
    estado = v.ler_json(ESTADO, {"dias": [], "revisoes": []})

    if acao == "revisao":
        if any(r["data"] == hoje for r in estado["revisoes"]):
            return False
        historico = _historico(sl, canal, estado["dias"][-5:])
        if not historico.strip():
            log.info("sem respostas ainda, revisao adiada")
            return False
        texto = llm.gerar_texto(_prompt("toefl_revisao").replace("{{HISTORICO}}", historico))
        sl.postar(canal, texto)
        estado["revisoes"].append({"data": hoje})
        v.escrever_json(ESTADO, estado)
        log.info("revisao TOEFL enviada")
        return True

    if any(d["data"] == hoje for d in estado["dias"]):
        return False
    pergunta = llm.gerar_texto(_prompt("toefl_tarefa").replace("{{TIPO}}", acao))
    ts = sl.postar(canal, pergunta)
    estado["dias"].append({"data": hoje, "tipo": acao, "pergunta": pergunta, "ts": ts})
    v.escrever_json(ESTADO, estado)
    log.info("tarefa TOEFL (%s) enviada", acao)
    return True


def corrigir(sl, llm, canal: str, evento: dict) -> None:
    """Corrige uma resposta do usuario (texto ou audio) e responde na thread."""
    ts = evento["ts"]
    if sl.ja_marcado(canal, ts):  # retry do Slack apos a correcao ja feita
        return
    thread = evento.get("thread_ts") or ts
    tarefa = sl.mensagem(canal, thread) or {}

    arquivos = [f for f in (evento.get("files") or [])
                if (f.get("mimetype") or "").startswith("audio/")]
    if arquivos:
        url = arquivos[0].get("url_private_download") or arquivos[0]["url_private"]
        mime = arquivos[0]["mimetype"]
        resposta = llm.transcrever(sl.baixar_url(url), MIME_GEMINI.get(mime, [mime]))
    else:
        resposta = evento.get("text", "")

    prompt = (_prompt("toefl_corrigir")
              .replace("{{TAREFA}}", tarefa.get("text", ""))
              .replace("{{RESPOSTA}}", resposta))
    sl.postar(canal, llm.gerar_texto(prompt, temperature=0.2), thread_ts=thread)
    sl.reagir_msg(canal, ts, "white_check_mark")


def _historico(sl, canal: str, dias: list[dict]) -> str:
    partes = []
    for d in dias:
        falas = []
        for m in sl.respostas(canal, d["ts"]):
            if m.get("ts") == d["ts"]:
                continue
            falas.append(f"{'correcao' if m.get('bot_id') else 'resposta'}: {m.get('text', '')}")
        partes.append(f"### {d['data']} ({d['tipo']})\nTarefa: {d['pergunta']}\n" + "\n".join(falas))
    return "\n\n".join(partes)


def _prompt(nome: str) -> str:
    return (PROMPTS / f"{nome}.md").read_text(encoding="utf-8")