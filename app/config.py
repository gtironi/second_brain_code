"""Configuracao — tudo por variavel de ambiente, nada hardcoded."""

import os
from dataclasses import dataclass

# O Slack gratuito esconde mensagens (e as reacoes delas) depois de ~90 dias.
# Passar disso faz o job tratar audio antigo como "sem ✅" para sempre.
JANELA_MAX_DIAS = 85
TETO_CUSTO_BRL_PADRAO = 20.0
USD_BRL_PADRAO = 5.5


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
    gcp_project: str
    gcp_location: str
    modelo: str
    canal_inbox: str  # canal onde o LLM decide o projeto, ex.: "notas_gerais"
    canal_toefl: str  # canal de estudo; nao vira nota, tem correcao em tempo real
    canal_diario: str  # canal de registro diario; vira append em atividades/YYYY-MM.md
    canal_alerta: str  # canal do Slack que recebe o aviso de teto atingido
    hora_toefl: int  # hora a partir da qual a tarefa do dia pode ser enviada
    janela_dias: int  # ate quantos dias pra tras varrer o historico
    teto_custo_brl: float  # teto mensal estimado em reais
    usd_brl: float  # cambio usado na estimativa de custo
    max_audios_dia: int  # limite diario para o disjuntor de reprocessamento
    max_audios_run: int  # limite de audios novos numa unica execucao

    @staticmethod
    def do_ambiente() -> "Config":
        return Config(
            slack_token=_req("SLACK_BOT_TOKEN"),
            github_repo=_req("GITHUB_REPO"),
            github_pat=_req("GITHUB_PAT"),
            gcp_project=_req("GCP_PROJECT"),
            gcp_location=os.getenv("GCP_LOCATION", "global"),
            modelo=os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite"),
            canal_inbox=os.getenv("CANAL_INBOX", "notas_gerais"),
            canal_toefl=os.getenv("CANAL_TOEFL", "toefl"),
            canal_diario=os.getenv("CANAL_DIARIO", "diario"),
            canal_alerta=os.getenv("CANAL_ALERTA", os.getenv("CANAL_INBOX", "notas_gerais")),
            hora_toefl=int(os.getenv("HORA_TOEFL", "9")),
            janela_dias=int(os.getenv("JANELA_DIAS", "7")),
            teto_custo_brl=float(os.getenv("TETO_CUSTO_BRL", str(TETO_CUSTO_BRL_PADRAO))),
            usd_brl=float(os.getenv("USD_BRL", str(USD_BRL_PADRAO))),
            max_audios_dia=int(os.getenv("MAX_AUDIOS_DIA", "10")),
            max_audios_run=int(os.getenv("MAX_AUDIOS_RUN", "25")),
        )
