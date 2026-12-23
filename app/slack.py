"""Slack: achar audios nao processados, baixar, e marcar com reacao.

Estado do sistema = reacoes na propria mensagem. Sem banco, sem arquivo de estado:
  (nada)  -> pendente
  ✅      -> processado (reagir na mao tambem funciona como "ignora esse")
  ❌      -> deu erro, olhe o log

IMPORTANTE: listamos audios via files.list (1 chamada, workspace inteiro), NAO via
conversations.history por canal. Testamos as duas: chamar conversations.history em
loop, uma vez por canal, e apps que nao sao listados no Slack Marketplace tomam
throttling silencioso — a resposta volta com ok=true e "messages": [] em vez de erro,
de forma intermitente. files.list nao sofre disso e ainda escala melhor (1 chamada
independente do numero de canais, em vez de N).
"""

import logging
import time
from dataclasses import dataclass

import requests
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

log = logging.getLogger(__name__)

OK = "white_check_mark"
ERRO = "x"

# Rotulos a tentar no Gemini, em ordem. O clip de voz do Slack chega como
# audio/mp4 (AAC dentro de container MP4) e a lista documentada do Gemini fala
# em audio/aac — entao tentamos os dois antes de desistir.
MIME_GEMINI = {
    "audio/mp4": ["audio/mp4", "audio/aac"],
    "audio/x-m4a": ["audio/m4a", "audio/mp4", "audio/aac"],
    "audio/m4a": ["audio/m4a", "audio/mp4", "audio/aac"],
    "audio/aac": ["audio/aac"],
    "audio/mpeg": ["audio/mp3"],
    "audio/mp3": ["audio/mp3"],
    "audio/wav": ["audio/wav"],
    "audio/x-wav": ["audio/wav"],
    "audio/ogg": ["audio/ogg"],
    "audio/opus": ["audio/ogg"],
    "audio/flac": ["audio/flac"],
    "audio/x-flac": ["audio/flac"],
}


@dataclass
class Audio:
    file_id: str
    canal_id: str
    canal: str
    ts: str
    nome: str
    mimetype: str
    url: str
    permalink: str

    @property
    def mimes_gemini(self) -> list[str]:
        m = MIME_GEMINI.get(self.mimetype.lower())
        if not m:
            log.warning("mimetype %s nao mapeado, mandando cru pro Gemini", self.mimetype)
            return [self.mimetype]
        return m


class Slack:
    def __init__(self, token: str):
        self._token = token
        self.api = WebClient(token=token)

    def canais(self) -> dict[str, str]:
        """id -> nome dos canais em que o bot foi convidado. Ele so enxerga esses."""
        saida, cursor = {}, None
        while True:
            r = self.api.users_conversations(
                types="public_channel,private_channel", limit=200, cursor=cursor
            )
            saida |= {c["id"]: c["name"] for c in r["channels"]}
            cursor = r.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                return saida

    def pendentes(self, janela_dias: int) -> list[Audio]:
        """Audios sem reacao ✅, dentro da janela, nos canais em que o bot esta."""
        nomes = self.canais()
        oldest = time.time() - janela_dias * 86400
        arquivos = self._arquivos_de_audio(oldest)

        saida = []
        for f in arquivos:
            canal_id = next(iter(f.get("channels") or []), None)
            canal = nomes.get(canal_id)
            if not canal:
                continue  # arquivo em canal onde o bot nao esta (ou DM/grupo)

            ts = self._ts_da_mensagem(f["id"])
            if not ts:
                log.warning("audio %s sem mensagem associada, pulando", f["id"])
                continue
            # O ts_from do files.list nao e garantido (e as vezes volta arquivo
            # antigo). Filtra de novo pela data da MENSAGEM: tambem e o que
            # garante que nunca olhamos para mensagens que o Slack gratuito ja
            # escondeu (mais de 90 dias), onde reacao nao e mais legivel.
            if float(ts) < oldest:
                continue
            if self.ja_marcado(canal_id, ts):
                continue

            saida.append(
                Audio(
                    file_id=f["id"],
                    canal_id=canal_id,
                    canal=canal,
                    ts=ts,
                    nome=f.get("name") or f["id"],
                    mimetype=f["mimetype"],
                    url=f.get("url_private_download") or f["url_private"],
                    permalink=f.get("permalink", ""),
                )
            )
        saida.sort(key=lambda a: float(a.ts))
        log.info("%d audio(s) pendente(s)", len(saida))
        return saida

    def _arquivos_de_audio(self, oldest: float) -> list[dict]:
        saida, pagina = [], 1
        while True:
            r = self.api.files_list(types="audio", ts_from=str(oldest), count=200, page=pagina)
            saida += [f for f in r["files"] if (f.get("mimetype") or "").startswith("audio/")]
            paginacao = r.get("paging", {})
            if pagina >= paginacao.get("pages", 1):
                return saida
            pagina += 1

    def _ts_da_mensagem(self, file_id: str) -> str | None:
        try:
            shares = self.api.files_info(file=file_id)["file"].get("shares") or {}
        except SlackApiError as e:
            log.warning("files.info falhou para %s: %s", file_id, e)
            return None
        for canais in shares.values():  # "public" e/ou "private"
            for compartilhamentos in canais.values():
                if compartilhamentos:
                    return compartilhamentos[0]["ts"]
        return None

    def ja_marcado(self, canal_id: str, ts: str) -> bool:
        try:
            r = self.api.reactions_get(channel=canal_id, timestamp=ts)
        except SlackApiError as e:
            log.warning("reactions.get falhou para %s/%s: %s", canal_id, ts, e)
            return False
        reacoes = r.get("message", {}).get("reactions", []) or []
        return any(x["name"] == OK for x in reacoes)

    def baixar(self, audio: Audio) -> bytes:
        return self.baixar_url(audio.url)

    def baixar_url(self, url: str) -> bytes:
        r = requests.get(
            url, headers={"Authorization": f"Bearer {self._token}"}, timeout=120
        )
        r.raise_for_status()
        if r.content[:15].lstrip().startswith(b"<!DOCTYPE html"):
            raise RuntimeError("Slack devolveu HTML: token sem escopo files:read?")
        return r.content

    def reagir(self, audio: Audio, emoji: str) -> None:
        self.reagir_msg(audio.canal_id, audio.ts, emoji)

    def reagir_msg(self, canal_id: str, ts: str, emoji: str) -> bool:
        """True se a reacao foi adicionada agora; False se ja existia."""
        try:
            self.api.reactions_add(channel=canal_id, timestamp=ts, name=emoji)
            return True
        except SlackApiError as e:
            if e.response.get("error") != "already_reacted":
                log.warning("nao consegui reagir %s: %s", emoji, e)
            return False

    def remover_reacao(self, canal_id: str, ts: str, emoji: str) -> None:
        try:
            self.api.reactions_remove(channel=canal_id, timestamp=ts, name=emoji)
        except SlackApiError:
            pass

    def reivindicar(self, canal_id: str, ts: str) -> bool:
        """Trava distribuida: o Slack so aceita cada (msg, emoji) uma vez, entao um
        reactions_add serve de 'lock' atomico entre instancias concorrentes. True =
        esta instancia conseguiu o direito de processar; False = outra ja pegou."""
        try:
            self.api.reactions_add(channel=canal_id, timestamp=ts, name="eyes")
            return True
        except SlackApiError as e:
            if e.response.get("error") == "already_reacted":
                return False
            log.warning("nao consegui reivindicar %s: %s", ts, e)
            return True  # erro de API: nao bloqueia a correcao

    # --- TOEFL / diario --------------------------------------------------

    def canal_id(self, nome: str) -> str | None:
        return next((i for i, n in self.canais().items() if n == nome), None)

    def postar(self, canal_id: str, texto: str, thread_ts: str | None = None) -> str:
        r = self.api.chat_postMessage(channel=canal_id, text=texto, thread_ts=thread_ts)
        return r["ts"]

    def mensagem(self, canal_id: str, ts: str) -> dict | None:
        r = self.api.conversations_replies(channel=canal_id, ts=ts, limit=1)
        return next(iter(r.get("messages") or []), None)

    def respostas(self, canal_id: str, ts: str) -> list[dict]:
        return self.api.conversations_replies(channel=canal_id, ts=ts, limit=200)["messages"]
