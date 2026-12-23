"""Configuracao — tudo por variavel de ambiente, nada hardcoded."""

import os
from dataclasses import dataclass

# O Slack gratuito esconde mensagens (e as reacoes delas) depois de ~90 dias.
# Passar disso faz o job tratar audio antigo como "sem ✅" para sempre.
JANELA_MAX_DIAS = 85
TETO_TOKENS_MES_PADRAO = 50_000_000


def _req(nome: str) -> str:
    v = os.getenv(nome)
    if not v:
        raise RuntimeError(f"variavel de ambiente obrigatoria nao definida: {nome}")
    return v


@dataclass(frozen=True)
class Config:
    slack_token: str
    github_repo: str  # "owner/repo"
    github_pat: str
    deepseek_api_key: str
    deepseek_base_url: str
    modelo: str
    reasoning_effort: str
    canal_inbox: str  # canal onde o LLM decide o projeto, ex.: "ideias-soltas"
    canal_toefl: str  # canal de estudo; nao vira nota, tem correcao em tempo real
    canal_diario: str  # canal de registro diario; vira append em atividades/YYYY-MM.md
    hora_toefl: int  # hora a partir da qual a tarefa do dia pode ser enviada
    janela_dias: int  # ate quantos dias pra tras varrer o historico
    teto_tokens_mes: int  # teto de tokens do DeepSeek por mes
    max_audios_dia: int  # limite diario para o disjuntor de reprocessamento
    max_audios_run: int  # limite de audios novos numa unica execucao

    @staticmethod
    def do_ambiente() -> "Config":
        return Config(
            slack_token=_req("SLACK_BOT_TOKEN"),
            github_repo=_req("GITHUB_REPO"),
            github_pat=_req("GITHUB_PAT"),
            deepseek_api_key=_req("DEEPSEEK_API_KEY"),
            deepseek_base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
            modelo=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
            reasoning_effort=os.getenv("DEEPSEEK_REASONING_EFFORT", "low"),
            canal_inbox=os.getenv("CANAL_INBOX", "notas_gerais"),
            canal_toefl=os.getenv("CANAL_TOEFL", "toefl"),
            canal_diario=os.getenv("CANAL_DIARIO", "diario"),
            hora_toefl=int(os.getenv("HORA_TOEFL", "9")),
            janela_dias=int(os.getenv("JANELA_DIAS", "7")),
            teto_tokens_mes=int(os.getenv("TETO_TOKENS_MES", str(TETO_TOKENS_MES_PADRAO))),
            max_audios_dia=int(os.getenv("MAX_AUDIOS_DIA", "10")),
            max_audios_run=int(os.getenv("MAX_AUDIOS_RUN", "25")),
        )
