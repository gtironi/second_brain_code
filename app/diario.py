"""Registro diario: audio no #diario -> bullets em atividades/YYYY-MM.md."""

import logging
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

PROMPT = Path(__file__).parent / "prompts" / "diario.md"


def processar(sl, v, llm, audio) -> Path:
    transcricao = llm.transcrever(sl.baixar(audio), audio.mimes_gemini)
    prompt = PROMPT.read_text(encoding="utf-8").replace("{{TRANSCRICAO}}", transcricao)
    bullets = [l.lstrip("-•* ").strip() for l in llm.gerar_texto(prompt).splitlines() if l.strip()]
    quando = datetime.fromtimestamp(float(audio.ts))
    destino = v.anexar_diario(quando.strftime("%Y-%m"), quando.strftime("%Y-%m-%d"), bullets)
    log.info("diario %s: %d bullets", quando.date(), len(bullets))
    return destino