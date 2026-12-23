"""DeepSeek Flash: ASR + texto (sem Gemini/Vertex).

Duas chamadas de proposito:
  1. transcrever()  -> ffmpeg -> WAV 16-bit PCM mono 16k em blocos de 110s ->
     POST https://api.deepseek.com/v1/tools/asr (limite do provedor: 120s/8MiB)
  2. gerar_texto()/estruturar() -> POST /chat/completions no deepseek-flash,
     thinking habilitado com reasoning_effort baixo (configuravel), JSON mode.

`self.usado` acumula tokens/ms de audio para o teto mensal do job.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import tempfile
from pathlib import Path

import requests

log = logging.getLogger(__name__)

BASE_PADRAO = "https://api.deepseek.com"
MODELO_PADRAO = "deepseek-flash"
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


class TetoExcedido(RuntimeError):
    """Teto mensal de tokens atingido: nao faz mais chamadas."""


class LLM:
    def __init__(self, api_key: str, base_url: str = BASE_PADRAO,
                 modelo: str = MODELO_PADRAO, reasoning_effort: str = "low",
                 teto_restante_tokens: int | None = None):
        if not api_key:
            raise RuntimeError("DeepSeek API key vazia")
        self._base = (base_url or BASE_PADRAO).rstrip("/")
        self.modelo = modelo or MODELO_PADRAO
        self.reasoning_effort = reasoning_effort or "low"
        self._teto_restante = teto_restante_tokens
        self._sessao = requests.Session()
        self._sessao.headers.update({"Authorization": f"Bearer {api_key}"})
        self.usado = {"entrada": 0, "saida": 0, "total": 0, "asr_ms": 0}

    def _chat(self, payload: dict, timeout: int = 180) -> dict:
        if self._teto_restante is not None and self.usado["total"] >= self._teto_restante:
            raise TetoExcedido(
                f"teto mensal de tokens atingido (usados nesta execucao: "
                f"{self.usado['total']} / restante {self._teto_restante})"
            )
        r = self._sessao.post(f"{self._base}/chat/completions", json=payload, timeout=timeout)
        if r.status_code != 200:
            raise RuntimeError(f"DeepSeek chat HTTP {r.status_code}: {r.text[:300]}")
        dados = r.json()
        uso = dados.get("usage") or {}
        entrada = int(uso.get("prompt_tokens") or uso.get("input_tokens") or 0)
        saida = int(uso.get("completion_tokens") or uso.get("output_tokens") or 0)
        total = int(uso.get("total_tokens") or entrada + saida)
        self.usado["entrada"] += entrada
        self.usado["saida"] += saida
        self.usado["total"] += total
        return dados

    def _chat_payload(self, prompt: str, temperature: float, max_tokens: int) -> dict:
        return {
            "model": self.modelo,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "thinking": {"type": "enabled"},
            "reasoning_effort": self.reasoning_effort,
            "stream": False,
        }

    def transcrever(self, audio: bytes, mimetypes: list[str] | None = None) -> str:
        """Converte qualquer formato do Slack para WAV 16-bit PCM mono 16k e manda
        ao ASR do DeepSeek. O ASR aceita no maximo 120s por request, entao o
        ffmpeg ja quebra em blocos de 110s e a gente junta as transcricoes."""
        with tempfile.TemporaryDirectory(prefix="asr-") as tmp:
            tmpdir = Path(tmp)
            origem = tmpdir / "audio.bin"
            origem.write_bytes(audio)
            proc = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(origem), "-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", "-f", "segment", "-segment_time", "110",
                    "-reset_timestamps", "1", str(tmpdir / "chunk_%03d.wav"),
                ],
                capture_output=True, text=True, timeout=120,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"ffmpeg falhou: {proc.stderr[:300]}")
            partes = []
            for chunk in sorted(tmpdir.glob("chunk_*.wav")):
                with chunk.open("rb") as f:
                    r = self._sessao.post(
                        f"{self._base}/v1/tools/asr",
                        files={"file": ("audio.wav", f, "audio/wav")},
                        timeout=600,
                    )
                if r.status_code != 200:
                    raise RuntimeError(f"DeepSeek ASR HTTP {r.status_code}: {r.text[:300]}")
                dados = r.json()
                self.usado["asr_ms"] += int(dados.get("duration_ms") or 0)
                texto = (dados.get("text") or "").strip()
                if texto:
                    partes.append(texto)
            transcricao = "\n".join(partes).strip()
            if not transcricao:
                raise RuntimeError("DeepSeek ASR devolveu transcricao vazia")
            return transcricao

    def gerar_texto(self, prompt: str, temperature: float = 0.3) -> str:
        """Uma chamada crua, texto livre: tarefa/correcao/revisao do TOEFL e o diario."""
        dados = self._chat(self._chat_payload(prompt, temperature, max_tokens=4000))
        return (dados["choices"][0]["message"].get("content") or "").strip()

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
        prompt += (
            "\n\nResponda SOMENTE com um objeto JSON valido, sem markdown, "
            "contendo exatamente estes campos: " + ", ".join(ESQUEMA["required"]) + "."
        )
        payload = self._chat_payload(prompt, 0.2, max_tokens=4000)
        payload["response_format"] = {"type": "json_object"}
        dados = self._chat(payload)
        texto = dados["choices"][0]["message"].get("content") or ""
        obj = _json(texto)
        faltando = [k for k in ESQUEMA["required"] if k not in obj]
        if faltando:
            raise RuntimeError(f"resposta do DeepSeek sem campos: {faltando}")
        return obj


def _json(texto: str) -> dict:
    t = (texto or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    try:
        v = json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            raise
        v = json.loads(t[i:j + 1])
    if not isinstance(v, dict):
        raise RuntimeError("DeepSeek nao devolveu um objeto JSON")
    return v


def _prompt(nome: str) -> str:
    return (PROMPTS / f"{nome}.md").read_text(encoding="utf-8")
