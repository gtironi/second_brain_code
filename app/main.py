"""Segundo cerebro: audio no Slack -> nota estruturada no vault do Obsidian/GitHub.

Roda como Cloud Run Job, disparado pelo Cloud Scheduler. Sem servidor, sem endpoint
publico, sem banco. Se nao tem audio novo, gasta ~5 segundos de CPU e morre.

Fluxo:
    1. clona o vault
    2. lista audios sem ✅ nos canais do Slack em que o bot esta
    3. por audio: baixa -> transcreve -> estrutura -> escreve o .md
    4. um commit com o lote inteiro -> push
    5. reage ✅ so no que sobreviveu ao push
"""

import argparse
import logging
import sys
import tempfile
from pathlib import Path

import llm
import slack
import vault
from config import Config

log = logging.getLogger("segundo-cerebro")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s | %(message)s"
    )
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true",
                    help="processa e mostra, mas nao commita nem reage no Slack")
    args = ap.parse_args()

    cfg = Config.do_ambiente()
    sl = slack.Slack(cfg.slack_token)

    pendentes = sl.pendentes(cfg.janela_dias)
    if not pendentes:
        log.info("nada novo, ate a proxima")
        return 0

    tmp = Path(tempfile.mkdtemp(prefix="vault-"))
    v = vault.Vault(cfg.github_repo, cfg.github_pat, tmp)
    v.clonar()

    cerebro = llm.LLM(cfg.gcp_project, cfg.gcp_location, cfg.modelo)
    indice = v.indice()

    processados, falhas, projetos_tocados = [], 0, set()

    for audio in pendentes:
        log.info("--- #%s %s (%s)", audio.canal, audio.nome, audio.ts)
        try:
            # canal == projeto, exceto o canal de inbox, onde o modelo decide
            if audio.canal == cfg.canal_inbox:
                projeto = None
            else:
                projeto = audio.canal
                v.garantir_projeto(projeto)

            bruto = sl.baixar(audio)
            log.info("%.1f MB, transcrevendo...", len(bruto) / 1e6)
            transcricao = cerebro.transcrever(bruto, audio.mimes_gemini)
            log.info("transcricao: %d caracteres", len(transcricao))

            dados = cerebro.estruturar(transcricao, audio.canal, projeto, indice)
            log.info("-> %s (%s): %s", dados["projeto"], dados["confianca"], dados["titulo"])

            if args.dry_run:
                print(f"\n{'=' * 70}\n{vault._markdown(dados, transcricao, _meta(audio))}")
                continue

            v.escrever_nota(dados, transcricao, _meta(audio))
            processados.append(audio)
            projetos_tocados.add(dados["projeto"])

        except Exception:
            log.exception("falhou em %s", audio.nome)
            falhas += 1
            if not args.dry_run:
                sl.reagir(audio, slack.ERRO)

    if args.dry_run:
        log.info("dry-run: nada foi commitado nem marcado")
        return 0

    if processados:
        alvos = ", ".join(sorted(projetos_tocados))
        v.publicar(f"notas: {len(processados)} nova(s) ({alvos})")
        # so marca ✅ depois do push: se o push falhar, nada se perde
        for audio in processados:
            sl.reagir(audio, slack.OK)

    log.info("fim: %d ok, %d falha(s)", len(processados), falhas)
    return 1 if falhas else 0


def _meta(audio: slack.Audio) -> dict:
    return {
        "ts": audio.ts,
        "canal": audio.canal,
        "arquivo": audio.nome,
        "permalink": audio.permalink,
    }


if __name__ == "__main__":
    sys.exit(main())
