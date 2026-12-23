"""Gemini Flash-Lite via Vertex AI (sem API key: IAM da service account do Cloud Run).

So transcricao: manda o audio inline e pede o texto literal, sem analise/resumo.
Usa thinkingBudget=0 no 2.5 Flash-Lite (ou thinkingLevel=MINIMAL no 3.5) para nao
gastar tokens de saida com raciocinio.

Tambem acumula tokens/estimativa de custo em `self.usado` para o teto mensal
em reais (configurado em config.py / envs).
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path

import google.auth
from google.auth.transport.requests import AuthorizedSession

log = logging.getLogger(__name__)

PROMPTS = Path(__file__).parent / "prompts"

# Precos de lista por 1M de tokens (USD), usados so para a estimativa de custo.
PRECOS_USD_POR_1M = {
    "gemini-2.5-flash-lite": {"audio_in": 0.30, "text_in": 0.10, "out": 0.40},
    "gemini-3.1-flash-lite": {"audio_in": 0.50, "text_in": 0.50, "out": 1.50},
    "gemini-3.5-flash-lite": {"audio_in": 0.30, "text_in": 0.30, "out": 2.50},
}

PROMPT_TRANSCRICAO = (
    "Transcreva o audio a seguir em portugues do Brasil, literalmente, com pontuacao "
    "normal. Nao resuma, nao corrija, nao analise e nao comente. "
    "Responda somente com a transcricao."
)


class TetoExcedido(RuntimeError):
    """Teto mensal de custo em reais atingido: nao faz mais chamadas."""


class LLM:
    def __init__(self, projeto: str, localizacao: str, modelo: str,
                 usd_brl: float = 5.5, teto_restante_brl: float | None = None):
        self._projeto = projeto
        self._localizacao = (localizacao or "global").strip()
        self.modelo = modelo
        self._usd_brl = float(usd_brl)
        self._teto_restante_brl = teto_restante_brl
        if self.modelo not in PRECOS_USD_POR_1M:
            raise RuntimeError(f"modelo sem preco/estimativa cadastrado: {self.modelo}")
        credenciais, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        self._sessao = AuthorizedSession(credenciais)
        host = (
            "aiplatform.googleapis.com"
            if self._localizacao == "global"
            else f"{self._localizacao}-aiplatform.googleapis.com"
        )
        self._url = (
            f"https://{host}/v1/projects/{self._projeto}/locations/"
            f"{self._localizacao}/publishers/google/models/{self.modelo}:generateContent"
        )
        self.usado = {
            "audio_tokens": 0,
            "text_input_tokens": 0,
            "output_tokens": 0,
            "chamadas": 0,
            "audios": 0,
            "custo_usd": 0.0,
            "custo_brl": 0.0,
        }

    def _custo(self, audio_tokens: int, text_input: int, output_tokens: int) -> tuple[float, float]:
        p = PRECOS_USD_POR_1M[self.modelo]
        usd = (
            audio_tokens * p["audio_in"]
            + text_input * p["text_in"]
            + output_tokens * p["out"]
        ) / 1_000_000
        return usd, usd * self._usd_brl

    def _checar_teto(self) -> None:
        if self._teto_restante_brl is not None and self.usado["custo_brl"] >= self._teto_restante_brl:
            raise TetoExcedido(
                f"limite mensal de custo atingido (ja usado nesta execucao: "
                f"R$ {self.usado['custo_brl']:.2f}; restante R$ {self._teto_restante_brl:.2f})"
            )

    def _gerar(self, parts: list[dict], *, temperature: float = 0.0,
               max_output_tokens: int = 8192, json_mode: bool = False) -> str:
        self._checar_teto()
        config: dict = {
            "temperature": temperature,
            "maxOutputTokens": max_output_tokens,
        }
        if self.modelo.startswith("gemini-3.5"):
            config["thinkingConfig"] = {"thinkingLevel": "MINIMAL"}
        else:
            config["thinkingConfig"] = {"thinkingBudget": 0}
        if json_mode:
            config["responseMimeType"] = "application/json"
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": config,
        }
        r = self._sessao.post(self._url, json=payload, timeout=180)
        if r.status_code != 200:
            raise RuntimeError(f"Gemini HTTP {r.status_code}: {r.text[:500]}")
        dados = r.json()
        candidato = (dados.get("candidates") or [{}])[0]
        texto = "".join(
            p.get("text", "") for p in (candidato.get("content") or {}).get("parts", [])
        ).strip()
        um = dados.get("usageMetadata") or {}
        prompt_tokens = int(um.get("promptTokenCount") or 0)
        audio_tokens, text_input = 0, 0
        for det in um.get("promptTokensDetails") or []:
            n = int(det.get("tokenCount") or 0)
            if str(det.get("modality") or "").upper() == "AUDIO":
                audio_tokens += n
            else:
                text_input += n
        if audio_tokens + text_input < prompt_tokens:
            text_input += prompt_tokens - audio_tokens - text_input
        output_tokens = int(um.get("candidatesTokenCount") or 0)
        thoughts = int(um.get("thoughtsTokenCount") or 0)
        if thoughts:
            output_tokens += thoughts
        if output_tokens == 0 and prompt_tokens:
            output_tokens = max(0, int(um.get("totalTokenCount") or 0) - prompt_tokens)
        usd, brl = self._custo(audio_tokens, text_input, output_tokens)
        self.usado["audio_tokens"] += audio_tokens
        self.usado["text_input_tokens"] += text_input
        self.usado["output_tokens"] += output_tokens
        self.usado["chamadas"] += 1
        self.usado["custo_usd"] += usd
        self.usado["custo_brl"] += brl
        return texto

    def _audio_parts(self, audio: bytes, mimetypes: list[str] | None, prompt: str) -> list[dict]:
        mime = (mimetypes or ["audio/mp4"])[0]
        return [
            {"inline_data": {
                "mime_type": mime,
                "data": base64.b64encode(audio).decode(),
            }},
            {"text": prompt},
        ]

    def transcrever(self, audio: bytes, mimetypes: list[str] | None = None) -> str:
        """Transcreve o audio literalmente. Exatamente 1 chamada por audio."""
        texto = self._gerar(
            self._audio_parts(audio, mimetypes, PROMPT_TRANSCRICAO),
            temperature=0.0, max_output_tokens=8192,
        )
        if not texto:
            raise RuntimeError("Gemini devolveu transcricao vazia")
        self.usado["audios"] += 1
        return texto

    def formatar_diario(self, audio: bytes, mimetypes: list[str] | None = None) -> str:
        """#diario: audio -> bullets do diario em UMA unica chamada (sem transcrever antes)."""
        prompt = (PROMPTS / "diario.md").read_text(encoding="utf-8")
        texto = self._gerar(
            self._audio_parts(audio, mimetypes, prompt),
            temperature=0.3, max_output_tokens=2048,
        )
        if not texto:
            raise RuntimeError("Gemini devolveu diario vazio")
        self.usado["audios"] += 1
        return texto

    def corrigir_audio(self, prompt: str, audio: bytes, mimetypes: list[str] | None = None) -> str:
        """TOEFL: audio de resposta -> correcao em UMA unica chamada."""
        texto = self._gerar(
            self._audio_parts(audio, mimetypes, prompt),
            temperature=0.2, max_output_tokens=4096,
        )
        if not texto:
            raise RuntimeError("Gemini devolveu correcao vazia")
        self.usado["audios"] += 1
        return texto

    def gerar_texto(self, prompt: str, temperature: float = 0.3) -> str:
        """Chamada de texto (TOEFL: tarefa/revisao/resposta escrita). Sem thinking."""
        return self._gerar([{"text": prompt}], temperature=temperature,
                           max_output_tokens=4000)
