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

# weekday() do Python: seg=0 ... dom=6. Sex..Ter = tarefas; qua = revisao; qui = nada.
# Regra: segunda-feira sempre manda. Nos outros dias de tarefa, so manda se a
# ultima tarefa enviada foi respondida; se nao foi, pula ate a proxima segunda.
ACOES = {4: "speaking", 5: "email", 6: "speaking", 0: "essay", 1: "speaking", 2: "revisao"}

# prompt de correcao por tipo de tarefa; o generico e so fallback
CORRIGIR = {
    "speaking": "toefl_corrigir_speaking",
    "email": "toefl_corrigir_email",
    "essay": "toefl_corrigir_essay",
}

# marcadores fortes do formato oficial de cada tarefa (a correcao nao sabe o tipo de
# antemao: o servico de eventos so recebe o texto da thread)
MARCADORES = {
    "email": ("write an email", "write your email", "an email to"),
    "essay": ("academic discussion", "write a post", "your post should",
              "professor has posted", "student 1:"),
    "speaking": ("preparation time", "response time", "45 seconds"),
}


def acao_do_dia(quando: datetime) -> str | None:
    return ACOES.get(quando.weekday())


def tipo_da_tarefa(texto: str) -> str | None:
    t = (texto or "").lower()
    for tipo, marcas in MARCADORES.items():
        if any(m in t for m in marcas):
            return tipo
    return None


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

    # Segunda sempre manda; nos outros dias, so continua se a ultima tarefa
    # enviada tiver resposta do usuario na thread.
    if agora.weekday() != 0 and estado["dias"]:
        ultima = estado["dias"][-1]
        if not _respondida(sl, canal, ultima):
            log.info(
                "ultima tarefa (%s, %s) sem resposta; pulando %s ate a proxima segunda",
                ultima.get("data"), ultima.get("tipo"), hoje,
            )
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
    if sl.ja_marcado(canal, ts):  # ja corrigido antes
        return
    if not sl.reivindicar(canal, ts):  # retry/entrega duplicada do Slack
        return
    try:
        thread = evento.get("thread_ts") or ts
        tarefa = sl.mensagem(canal, thread) or {}

        arquivos = [f for f in (evento.get("files") or [])
                    if (f.get("mimetype") or "").startswith("audio/")]
        prompt = (
            _prompt(CORRIGIR.get(tipo_da_tarefa(tarefa.get("text", "")), "toefl_corrigir"))
            .replace("{{TAREFA}}", tarefa.get("text", ""))
        )
        if arquivos:
            arquivo = arquivos[0]
            url = arquivo.get("url_private_download") or arquivo["url_private"]
            mime = arquivo["mimetype"]
            prompt = prompt.replace(
                "{{RESPOSTA}}",
                "A resposta do aluno está no áudio anexado. Ouça o áudio com atenção e corrija.",
            )
            correcao = llm.corrigir_audio(
                prompt, sl.baixar_url(url), MIME_GEMINI.get(mime, [mime])
            )
        else:
            prompt = prompt.replace("{{RESPOSTA}}", evento.get("text", ""))
            correcao = llm.gerar_texto(prompt, temperature=0.2)
        sl.postar(canal, correcao, thread_ts=thread)
    finally:
        sl.remover_reacao(canal, ts, "eyes")
    sl.reagir_msg(canal, ts, "white_check_mark")


def _respondida(sl, canal: str, dia: dict) -> bool:
    """True se existe pelo menos uma mensagem do usuario na thread da tarefa."""
    try:
        mensagens = sl.respostas(canal, dia["ts"])
    except Exception as erro:
        log.warning("nao consegui checar respostas de %s: %s", dia.get("data"), erro)
        return False
    return any(
        m.get("ts") != dia["ts"] and not m.get("bot_id")
        for m in mensagens
    )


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