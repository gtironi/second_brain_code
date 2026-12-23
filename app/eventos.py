"""Cloud Run Service: eventos do Slack -> correcao do TOEFL na thread em tempo real.

So isso: verifica a assinatura, responde 200 na hora (o Slack exige <3s) e corrige numa
thread de background. Precisa de cpu_idle=false pra CPU nao ser cortada depois do 200.
"""

import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from slack_sdk.signature import SignatureVerifier

import llm as llm_mod
import slack as slack_mod
import toefl

log = logging.getLogger("eventos")

VERIFICADOR = SignatureVerifier(os.environ["SLACK_SIGNING_SECRET"])
CANAL_TOEFL = os.getenv("CANAL_TOEFL", "toefl")

_sl = slack_mod.Slack(os.environ["SLACK_BOT_TOKEN"])
_llm = llm_mod.LLM(
    os.environ["DEEPSEEK_API_KEY"],
    os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
    os.getenv("DEEPSEEK_REASONING_EFFORT", "low"),
)
_canal_toefl: str | None = None


def _canal() -> str | None:
    """Resolve o id do #toefl uma vez por instancia (fica em cache)."""
    global _canal_toefl
    if _canal_toefl is None:
        _canal_toefl = _sl.canal_id(CANAL_TOEFL)
    return _canal_toefl


def _corrigir(evento: dict) -> None:
    try:
        toefl.corrigir(_sl, _llm, _canal(), evento)
    except Exception:
        log.exception("falhou corrigindo %s", evento.get("ts"))


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        corpo = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        timestamp = self.headers.get("X-Slack-Request-Timestamp", "")
        signature = self.headers.get("X-Slack-Signature", "")
        try:
            valido = bool(timestamp and signature) and VERIFICADOR.is_valid(
                body=corpo.decode("utf-8"), timestamp=timestamp, signature=signature
            )
        except Exception:
            valido = False
        if not valido:
            self.send_response(401)
            self.end_headers()
            return

        dados = json.loads(corpo)
        if dados.get("type") == "url_verification":
            self._json({"challenge": dados["challenge"]})
            return

        # o Slack reenvia o evento se nao recebe 200 em 3s (cold start faz isso). A
        # primeira entrega ainda processa; ignorar o retry evita corrigir duas vezes.
        if self.headers.get("X-Slack-Retry-Num"):
            self._json({"ok": True})
            return

        evento = dados.get("event") or {}
        if (evento.get("type") == "message"
                and evento.get("subtype") in (None, "file_share")
                and not evento.get("bot_id")
                and evento.get("thread_ts")
                and evento["thread_ts"] != evento.get("ts")
                and evento.get("channel") == _canal()):
            threading.Thread(target=_corrigir, args=(evento,), daemon=True).start()
        self._json({"ok": True})

    def _json(self, obj: dict) -> None:
        corpo = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s | %(message)s")
    _canal()  # aquece o cache antes de comecar a receber requisicoes
    porta = int(os.getenv("PORT", "8080"))
    log.info("eventos ouvindo na porta %d (toefl=%s)", porta, _canal_toefl)
    ThreadingHTTPServer(("0.0.0.0", porta), Handler).serve_forever()