"""Configuracao — tudo por variavel de ambiente, nada hardcoded."""

import os
from dataclasses import dataclass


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
    canal_inbox: str  # canal onde o LLM decide o projeto, ex.: "ideias-soltas"
    janela_dias: int  # ate quantos dias pra tras varrer o historico

    @staticmethod
    def do_ambiente() -> "Config":
        return Config(
            slack_token=_req("SLACK_BOT_TOKEN"),
            github_repo=_req("GITHUB_REPO"),
            github_pat=_req("GITHUB_PAT"),
            gcp_project=_req("GCP_PROJECT"),
            gcp_location=os.getenv("GCP_LOCATION", "us-central1"),
            modelo=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            canal_inbox=os.getenv("CANAL_INBOX", "notas_gerais"),
            janela_dias=int(os.getenv("JANELA_DIAS", "7")),
        )
