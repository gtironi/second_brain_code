"""Registro diario: audio no #diario -> bullets em atividades/YYYY-MM.md.

Uma unica chamada de LLM: manda o audio direto com o prompt do diario e recebe
os bullets prontos (sem transcrever antes).
"""

import logging
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)


def processar(sl, v, llm, audio) -> Path:
    texto = llm.formatar_diario(sl.baixar(audio), audio.mimes_gemini)
    bullets = [
        linha.lstrip("-•* ").strip()
        for linha in texto.splitlines()
        if linha.strip()
    ]
    if not bullets:
        raise RuntimeError("diario veio sem bullets")
    quando = datetime.fromtimestamp(float(audio.ts))
    destino = v.anexar_diario(quando.strftime("%Y-%m"), quando.strftime("%Y-%m-%d"), bullets)
    log.info("diario %s: %d bullets", quando.date(), len(bullets))
    return destino
