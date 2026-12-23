"""Segundo cerebro: audio no Slack -> transcricao literal no vault do Obsidian/GitHub.

Roda como Cloud Run Job, disparado pelo Cloud Scheduler. Se nao tem nada pra fazer,
gasta ~5 segundos de CPU e morre.

Fluxo:
    1. lista audios sem ✅ nos canais em que o bot esta, na janela segura
    2. clona o vault e confere bloqueio, disjuntores de volume e teto de custo (R$)
    3. para cada audio novo (pelo file ID, nunca pelo nome gerado):
       - #toefl: ignorado (corrigido em tempo real pelo servico de eventos)
       - #diario: transcreve e anexa em atividades/YYYY-MM.md
       - outros: baixa -> transcreve -> escreve nota SO com a transcricao
    4. um commit com o lote (notas + livro-caixa + uso estimado) -> push
    5. reage ✅ so no que sobreviveu ao push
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
                    help="transcreve e mostra, mas nao commita nem reage no Slack")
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

    # Idempotencia fica no vault (Git), nao na reacao do Slack (some depois de 90 dias).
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

    # Disjuntor 3: teto mensal estimado em reais.
    uso = v.ler_uso()
    mes = agora.strftime("%Y-%m")
    reg = (uso.get("meses") or {}).get(mes) or {}
    custo_mes = float(reg.get("custo_brl") or 0.0)
    if custo_mes >= cfg.teto_custo_brl:
        motivo = (
            f"teto mensal de custo atingido: R$ {custo_mes:.2f} >= "
            f"R$ {cfg.teto_custo_brl:.2f} ({mes})"
        )
        log.error("%s", motivo)
        v.bloquear(motivo)
        v.publicar(f"bloqueio: {motivo}")
        _avisar_slack(sl, cfg, motivo, custo_mes)
        return 1
    restante = cfg.teto_custo_brl - custo_mes

    cerebro = llm.LLM(
        cfg.gcp_project, cfg.gcp_location, cfg.modelo, cfg.usd_brl,
        teto_restante_brl=restante,
    )

    mudou = False
    toefl_mudou = False
    custo_atingido = False
    motivo_teto = ""
    if not args.dry_run:
        try:
            toefl_mudou = toefl.executar(sl, v, cerebro, cfg, agora)
            mudou = mudou or toefl_mudou
        except llm.TetoExcedido as erro:
            log.error("teto de custo atingido no TOEFL: %s", erro)
            custo_atingido = True
            motivo_teto = str(erro)

    processados, falhas, projetos_tocados = [], 0, set()

    if not custo_atingido:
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
                    projetos_tocados.add("diario")
                    mudou = True
                else:
                    # canal = projeto; inbox cai em inbox/ porque nao ha mais LLM de roteamento
                    projeto = None if audio.canal == cfg.canal_inbox else audio.canal
                    if projeto:
                        v.garantir_projeto(projeto)

                    bruto = sl.baixar(audio)
                    log.info("%.1f MB, transcrevendo...", len(bruto) / 1e6)
                    transcricao = cerebro.transcrever(bruto, audio.mimes_gemini)
                    log.info("transcricao: %d caracteres", len(transcricao))

                    if args.dry_run:
                        print(f"\n{'=' * 70}\n# {audio.nome} ({audio.canal})\n\n{transcricao}")
                        continue

                    caminho = v.escrever_transcricao(projeto, transcricao, _meta(audio))
                    v.registrar_processado(
                        audio.file_id, audio, str(caminho.relative_to(v.raiz))
                    )
                    ja_processados.add(audio.file_id)
                    processados.append(audio)
                    projetos_tocados.add(projeto or "inbox")
                    mudou = True

            except llm.TetoExcedido as erro:
                log.error("teto de custo atingido, parando: %s", erro)
                custo_atingido = True
                motivo_teto = str(erro)
                break
            except Exception:
                log.exception("falhou em %s", audio.nome)
                falhas += 1
                if not args.dry_run:
                    sl.reagir(audio, slack.ERRO)

            if not args.dry_run and (custo_mes + cerebro.usado["custo_brl"]) >= cfg.teto_custo_brl:
                custo_atingido = True
                motivo_teto = (
                    f"teto mensal de custo atingido: R$ "
                    f"{custo_mes + cerebro.usado['custo_brl']:.2f} >= "
                    f"R$ {cfg.teto_custo_brl:.2f} ({mes})"
                )
                log.error("%s", motivo_teto)
                break

    if args.dry_run:
        log.info("dry-run: nada foi commitado nem marcado")
        return 0

    custo_total_mes = custo_mes
    if any(float(v_) > 0 for v_ in cerebro.usado.values()):
        meses = uso.setdefault("meses", {})
        reg = meses.setdefault(mes, {
            "audio_tokens": 0, "text_input_tokens": 0, "output_tokens": 0,
            "chamadas": 0, "audios": 0, "custo_usd": 0.0, "custo_brl": 0.0,
        })
        for chave in ("audio_tokens", "text_input_tokens", "output_tokens", "chamadas", "audios"):
            reg[chave] = int(reg.get(chave) or 0) + int(cerebro.usado.get(chave) or 0)
        for chave in ("custo_usd", "custo_brl"):
            reg[chave] = round(float(reg.get(chave) or 0.0) + float(cerebro.usado.get(chave) or 0.0), 6)
        v.salvar_uso(uso)
        mudou = True
        custo_total_mes = float(reg["custo_brl"])
        log.info(
            "uso Gemini: %d audio(s), %d audio_tokens, %d text_in, %d out; "
            "execucao R$ %.4f; mes %s: R$ %.2f / R$ %.2f",
            cerebro.usado["audios"], cerebro.usado["audio_tokens"],
            cerebro.usado["text_input_tokens"], cerebro.usado["output_tokens"],
            cerebro.usado["custo_brl"], mes, custo_total_mes, cfg.teto_custo_brl,
        )

    if not custo_atingido and custo_total_mes >= cfg.teto_custo_brl:
        custo_atingido = True
        motivo_teto = (
            f"teto mensal de custo atingido: R$ {custo_total_mes:.2f} >= "
            f"R$ {cfg.teto_custo_brl:.2f} ({mes})"
        )
    if custo_atingido:
        v.bloquear(motivo_teto)
        mudou = True

    if mudou:
        if processados:
            alvos = ", ".join(sorted(projetos_tocados)) or "inbox"
            msg = f"transcricoes: {len(processados)} nova(s) ({alvos}); uso {mes}: R$ {custo_total_mes:.2f}"
        elif toefl_mudou:
            msg = f"notas: 0 nova(s) (toefl/diario); uso {mes}: R$ {custo_total_mes:.2f}"
        elif custo_atingido:
            msg = f"bloqueio: {motivo_teto}"
        else:
            msg = f"uso: {mes} R$ {custo_total_mes:.2f}"
        v.publicar(msg)
        for audio in processados:
            sl.reagir(audio, slack.OK)

    if custo_atingido:
        _avisar_slack(sl, cfg, motivo_teto, custo_total_mes)

    log.info(
        "fim: %d ok, %d falha(s)%s",
        len(processados), falhas, " [TETO DE CUSTO ATINGIDO]" if custo_atingido else "",
    )
    return 1 if (falhas or custo_atingido) else 0


def _avisar_slack(sl: slack.Slack, cfg: Config, motivo: str, custo: float) -> None:
    texto = (
        f"🚨 Segundo Cérebro: {motivo}. Estimativa do mês: R$ {custo:.2f} "
        f"(teto configurado R$ {cfg.teto_custo_brl:.2f}). Fiquei TRAVADO e não vou "
        f"processar mais nada. Para autorizar de novo, apague `estado/bloqueio.json` no "
        f"vault (ou aumente o teto no código/config)."
    )
    try:
        canal_id = sl.canal_id(cfg.canal_alerta)
        if canal_id:
            sl.postar(canal_id, texto)
        else:
            log.warning("canal de alerta #%s nao encontrado no Slack", cfg.canal_alerta)
    except Exception:
        log.exception("nao consegui avisar no Slack sobre o bloqueio")


def _meta(audio: slack.Audio) -> dict:
    return {
        "ts": audio.ts,
        "canal": audio.canal,
        "arquivo": audio.nome,
        "permalink": audio.permalink,
        "file_id": audio.file_id,
    }


if __name__ == "__main__":
    sys.exit(main())
