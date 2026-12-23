"""Registro diario: audio no #diario -> transcricao em atividades/YYYY-MM.md."""

import logging
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)


def processar(sl, v, llm, audio) -> Path:
    transcricao = llm.transcrever(sl.baixar(audio), audio.mimes_gemini)
    quando = datetime.fromtimestamp(float(audio.ts))
    linha = " ".join(transcricao.split())
    destino = v.anexar_diario(quando.strftime("%Y-%m"), quando.strftime("%Y-%m-%d"), [linha])
    log.info("diario %s: %d chars", quando.date(), len(linha))
    return destino