"""Gemini via Vertex AI (cobra no seu projeto GCP, autentica por IAM, sem API key).

Duas chamadas de proposito:
  1. transcrever()  -> transcricao verbatim, que vai crua pro .md
  2. estruturar()   -> limpeza, resumo, acoes, pontos obscuros e (se preciso) roteamento

Separado porque quando der ruim voce precisa saber ONDE deu ruim.
"""

import json
import logging
from pathlib import Path

from google import genai
from google.genai import types

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).parent / "prompts"

ESQUEMA = {
    "type": "object",
    "properties": {
        "projeto": {"type": "string"},
        "confianca": {"type": "string", "enum": ["alta", "media", "baixa"]},
        "justificativa": {"type": "string"},
        "titulo": {"type": "string"},
        "slug_arquivo": {"type": "string"},
        "tipo": {
            "type": "string",
            "enum": ["ideia", "tarefa", "decisao", "contexto", "duvida"],
        },
        "tags": {"type": "array", "items": {"type": "string"}},
        "resumo": {"type": "string"},
        "texto_limpo": {"type": "string"},
        "acoes": {"type": "array", "items": {"type": "string"}},
        "pontos_obscuros": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "projeto", "confianca", "justificativa", "titulo", "slug_arquivo",
        "tipo", "tags", "resumo", "texto_limpo", "acoes", "pontos_obscuros",
    ],
}


class LLM:
    def __init__(self, projeto: str, location: str, modelo: str):
        self.cliente = genai.Client(vertexai=True, project=projeto, location=location)
        self.modelo = modelo

    def transcrever(self, audio: bytes, mimetypes: list[str]) -> str:
        """O clip do Slack e um container MP4 com AAC dentro, e o Gemini nem sempre
        concorda sobre como chamar isso. Tentamos os rotulos plausiveis antes de
        desistir — se todos falharem, a saida e converter com ffmpeg."""
        erro = None
        for mime in mimetypes:
            try:
                r = self.cliente.models.generate_content(
                    model=self.modelo,
                    contents=[
                        types.Part.from_bytes(data=audio, mime_type=mime),
                        _prompt("transcrever"),
                    ],
                    config=types.GenerateContentConfig(temperature=0.0),
                )
            except Exception as e:
                log.warning("Gemini recusou %s: %s", mime, e)
                erro = e
                continue
            texto = (r.text or "").strip()
            if texto:
                return texto
            erro = RuntimeError(f"transcricao vazia com {mime}")
        raise RuntimeError(f"nenhum mimetype funcionou ({mimetypes})") from erro

    def gerar_texto(self, prompt: str, temperature: float = 0.3) -> str:
        """Uma chamada crua, texto livre: tarefa/correcao/revisao do TOEFL e o diario."""
        r = self.cliente.models.generate_content(
            model=self.modelo,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=temperature),
        )
        return (r.text or "").strip()

    def estruturar(self, transcricao: str, canal: str, projeto: str | None,
                   indice: str) -> dict:
        """projeto=None significa 'decida voce' (audio caiu no canal de inbox)."""
        if projeto:
            roteamento = (
                f'Este audio veio do canal #{canal}, que corresponde ao projeto '
                f'"{projeto}". O campo "projeto" DEVE ser exatamente "{projeto}" e '
                f'"confianca" DEVE ser "alta". Nao reavalie isso.'
            )
        else:
            roteamento = (
                f"Este audio caiu no canal de inbox (#{canal}), entao voce decide o "
                "destino. Escolha UM projeto da lista abaixo. Se o audio disser "
                "explicitamente a que projeto pertence, obedeca. Se nenhum projeto "
                'encaixar bem, use "inbox" com confianca "baixa".\n\n'
                f"PROJETOS DISPONIVEIS:\n{indice}"
            )

        prompt = (
            _prompt("estruturar")
            .replace("{{ROTEAMENTO}}", roteamento)
            .replace("{{TRANSCRICAO}}", transcricao)
        )
        r = self.cliente.models.generate_content(
            model=self.modelo,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                response_mime_type="application/json",
                response_schema=ESQUEMA,
            ),
        )
        return json.loads(r.text)


def _prompt(nome: str) -> str:
    return (PROMPTS / f"{nome}.md").read_text(encoding="utf-8")
