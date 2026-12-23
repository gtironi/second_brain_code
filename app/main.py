"""Segundo cerebro: audio no Slack -> nota estruturada no vault do Obsidian/GitHub.

Roda como Cloud Run Job, disparado pelo Cloud Scheduler. Se nao tem nada pra fazer,
gasta ~5 segundos de CPU e morre.

Fluxo:
    1. (TOEFL) envia a tarefa do dia ou a revisao de quarta, se for a hora
    2. clona o vault
    3. confere bloqueio, teto mensal de tokens e disjuntor de volume
    4. lista audios sem ✅ nos canais em que o bot esta, tira os que ja estao
       no livro-caixa (estado/processados.json) e processa so o que sobrou:
       - #toefl: ignorado (corrigido em tempo real pelo servico de eventos)
       - #diario: transcreve e anexa em atividades/YYYY-MM.md
       - outros: baixa -> transcreve -> estrutura -> escreve o .md
    5. um commit com o lote inteiro (notas + livro-caixa + uso) -> push
    6. reage ✅ so no que sobreviveu ao push
"""

import argparse
import logging
import sys
import tempfile
from datetime import datetime, timedelta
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

    bloqueio = v.bloqueio()
    if bloqueio:
        log.error(
            "BLOQUEADO por seguranca desde %s: %s (apague estado/bloqueio.json no vault "
            "para desbloquear)", bloqueio.get("em"), bloqueio.get("motivo"),
        )
        return 1

    # Idempotencia de verdade fica no vault (Git), nao na reacao do Slack
    # (some depois de 90 dias) nem em memoria do job (some quando o container morre).
    ja_processados = v.ids_processados()
    pendentes = [
        a for a in pendentes_slack
        if a.file_id not in ja_processados and a.canal != cfg.canal_toefl
    ]
    if pendentes_slack and len(pendentes) < len(pendentes_slack):
        log.info(
            "%d audio(s) ja processado(s)/ignorado(s), sem chamar LLM",
            len(pendentes_slack) - len(pendentes),
        )
    if not pendentes and not toefl_devido:
        log.info("nada novo de verdade, ate a proxima")
        return 0

    # Disjuntor 1: lote grande demais numa execucao so.
    if len(pendentes) > cfg.max_audios_run:
        motivo = f"{len(pendentes)} audios novos de uma vez (limite {cfg.max_audios_run})"
        log.error("%s", motivo)
        v.bloquear(motivo)
        v.publicar(f"bloqueio: {motivo}")
        return 1

    # Disjuntor 2: volume alto por varios dias seguidos (ex.: bug de reprocessamento).
    contagem = v.contagem_por_dia()
    dias = [(agora - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(3)]
    if pendentes and all(contagem.get(d, 0) >= cfg.max_audios_dia for d in dias):
        motivo = (
            f">= {cfg.max_audios_dia} audios/dia por 3 dias seguidos "
            f"({[(d, contagem.get(d, 0)) for d in dias]})"
        )
        log.error("%s", motivo)
        v.bloquear(motivo)
        v.publicar(f"bloqueio: {motivo}")
        return 1

    # Disjuntor 3: teto mensal de tokens do DeepSeek.
    uso = v.ler_uso()
    mes = agora.strftime("%Y-%m")
    usado_mes = int((((uso.get("meses") or {}).get(mes) or {}).get("total")) or 0)
    if usado_mes >= cfg.teto_tokens_mes:
        log.error(
            "teto mensal de tokens atingido: %d/%d no mes %s; nada sera processado",
            usado_mes, cfg.teto_tokens_mes, mes,
        )
        return 1
    restante = cfg.teto_tokens_mes - usado_mes

    cerebro = llm.LLM(
        cfg.deepseek_api_key,
        cfg.deepseek_base_url,
        cfg.modelo,
        cfg.reasoning_effort,
        teto_restante_tokens=restante,
    )
    indice = v.indice()

    mudou = False
    toefl_mudou = False
    teto_atingido = False
    if not args.dry_run:
        try:
            toefl_mudou = toefl.executar(sl, v, cerebro, cfg, agora)
            mudou = mudou or toefl_mudou
        except llm.TetoExcedido as erro:
            log.error("teto mensal atingido no TOEFL: %s", erro)
            teto_atingido = True

    processados, falhas, projetos_tocados = [], 0, set()

    if not teto_atingido:
        for audio in pendentes:
            log.info("--- #%s %s (%s)", audio.canal, audio.nome, audio.ts)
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

            except llm.TetoExcedido as erro:
                log.error("teto mensal atingido, parando: %s", erro)
                teto_atingido = True
                break
            except Exception:
                log.exception("falhou em %s", audio.nome)
                falhas += 1
                if not args.dry_run:
                    sl.reagir(audio, slack.ERRO)

    if args.dry_run:
        log.info("dry-run: nada foi commitado nem marcado")
        return 0

    # Registra o uso mesmo se algo falhou depois de chamar o LLM.
    if any(cerebro.usado.values()):
        meses = uso.setdefault("meses", {})
        reg = meses.setdefault(mes, {"entrada": 0, "saida": 0, "total": 0, "asr_ms": 0})
        for chave in ("entrada", "saida", "total", "asr_ms"):
            reg[chave] = int(reg.get(chave) or 0) + int(cerebro.usado.get(chave) or 0)
        v.salvar_uso(uso)
        mudou = True
        log.info(
            "uso DeepSeek nesta execucao: %d tokens, %d ms de audio; mes %s: %d/%d tokens",
            cerebro.usado["total"], cerebro.usado["asr_ms"], mes, reg["total"],
            cfg.teto_tokens_mes,
        )

    if mudou:
        if processados:
            alvos = ", ".join(sorted(projetos_tocados)) or "toefl/diario"
            msg = f"notas: {len(processados)} nova(s) ({alvos})"
        elif toefl_mudou:
            msg = "notas: 0 nova(s) (toefl/diario)"
        else:
            total_mes = int((((uso.get("meses") or {}).get(mes) or {}).get("total")) or 0)
            msg = f"uso: {mes} {total_mes} tokens"
        v.publicar(msg)
        # so marca ✅ depois do push: se o push falhar, nada se perde
        for audio in processados:
            sl.reagir(audio, slack.OK)

    log.info(
        "fim: %d ok, %d falha(s)%s",
        len(processados), falhas, " [TETO MENSAL ATINGIDO]" if teto_atingido else "",
    )
    return 1 if (falhas or teto_atingido) else 0


def _meta(audio: slack.Audio) -> dict:
    return {
        "ts": audio.ts,
        "canal": audio.canal,
        "arquivo": audio.nome,
        "permalink": audio.permalink,
    }


if __name__ == "__main__":
    sys.exit(main())
