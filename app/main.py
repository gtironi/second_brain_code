"""Segundo cerebro: audio no Slack -> nota estruturada no vault do Obsidian/GitHub.

Roda como Cloud Run Job, disparado pelo Cloud Scheduler. Se nao tem nada pra fazer,
gasta ~5 segundos de CPU e morre.

Fluxo:
    1. (TOEFL) envia a tarefa do dia ou a revisao de quarta, se for a hora
    2. clona o vault
    3. lista audios sem ✅ nos canais em que o bot esta
       - #toefl: ignorado (corrigido em tempo real pelo servico de eventos)
       - #diario: transcreve e anexa em atividades/YYYY-MM.md
       - outros: baixa -> transcreve -> estrutura -> escreve o .md
    4. um commit com o lote inteiro -> push
    5. reage ✅ so no que sobreviveu ao push
"""

import argparse
import logging
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import diario
import llm
import slack
import toefl
import vault
from config import Config, JANELA_MAX_DIAS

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

    agora = datetime.now()
    janela = min(cfg.janela_dias, JANELA_MAX_DIAS)
    if cfg.janela_dias > JANELA_MAX_DIAS:
        log.warning(
            "JANELA_DIAS=%d limitada a %d: o Slack gratuito esconde mensagens/reacoes "
            "depois de ~90 dias",
            cfg.janela_dias, JANELA_MAX_DIAS,
        )
    pendentes_slack = sl.pendentes(janela)
    toefl_devido = (agora.hour >= cfg.hora_toefl and toefl.acao_do_dia(agora) is not None)
    if not pendentes_slack and not toefl_devido:
        log.info("nada novo, ate a proxima")
        return 0

    tmp = Path(tempfile.mkdtemp(prefix="vault-"))
    v = vault.Vault(cfg.github_repo, cfg.github_pat, tmp)
    v.clonar()

    # Idempotencia de verdade fica no vault (Git), nao na reacao do Slack
    # (some depois de 90 dias) nem em memoria do job (some quando o container morre).
    ja_processados = v.ids_processados()
    pendentes = [a for a in pendentes_slack if a.file_id not in ja_processados]
    if pendentes_slack and len(pendentes) < len(pendentes_slack):
        log.info(
            "%d audio(s) ja processado(s) no vault, ignorando sem chamar LLM",
            len(pendentes_slack) - len(pendentes),
        )
    if not pendentes and not toefl_devido:
        log.info("nada novo de verdade, ate a proxima")
        return 0

    cerebro = llm.LLM(cfg.gcp_project, cfg.gcp_location, cfg.modelo)
    indice = v.indice()

    mudou = False
    if not args.dry_run:
        mudou = toefl.executar(sl, v, cerebro, cfg, agora)

    processados, falhas, projetos_tocados = [], 0, set()

    for audio in pendentes:
        log.info("--- #%s %s (%s)", audio.canal, audio.nome, audio.ts)
        # o #toefl e corrigido em tempo real pelo servico de eventos, nunca vira nota
        if audio.canal == cfg.canal_toefl:
            continue
        if audio.file_id in ja_processados:
            continue
        try:
            if audio.canal == cfg.canal_diario:
                if args.dry_run:
                    log.info("dry-run: diario %s ignorado", audio.nome)
                    continue
                destino = diario.processar(sl, v, cerebro, audio)
                v.registrar_processado(
                    audio.file_id, audio, str(destino.relative_to(v.raiz))
                )
                ja_processados.add(audio.file_id)
                processados.append(audio)
                mudou = True
                continue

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

            caminho = v.escrever_nota(dados, transcricao, _meta(audio))
            v.registrar_processado(
                audio.file_id, audio, str(caminho.relative_to(v.raiz))
            )
            ja_processados.add(audio.file_id)
            processados.append(audio)
            projetos_tocados.add(dados["projeto"])
            mudou = True

        except Exception:
            log.exception("falhou em %s", audio.nome)
            falhas += 1
            if not args.dry_run:
                sl.reagir(audio, slack.ERRO)

    if args.dry_run:
        log.info("dry-run: nada foi commitado nem marcado")
        return 0

    if mudou:
        alvos = ", ".join(sorted(projetos_tocados)) or "toefl/diario"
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
