"""O vault: repositorio GitHub que tambem e o vault do Obsidian.

    projetos/<slug>/README.md   <- descricao do projeto (indice de roteamento)
    projetos/<slug>/notas/*.md  <- as notas
    inbox/*.md                  <- nao soube rotear

O audio NAO e commitado: 5 min de voz sao alguns MB, e o historico do git nunca
esquece. Fica so o permalink do Slack no frontmatter.
"""

import json
import logging
import re
import subprocess
import unicodedata
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

INBOX = "inbox"
ESTADO_PROCESSADOS = "estado/processados.json"
ESTADO_USO = "estado/uso.json"
ESTADO_BLOQUEIO = "estado/bloqueio.json"
SLACK_FILE_RE = re.compile(r"/files/[^/]+/([A-Z0-9]+)(?:/|$)")


class Vault:
    def __init__(self, repo: str, pat: str, destino: Path):
        self._url = f"https://x-access-token:{pat}@github.com/{repo}.git"
        self._repo = repo
        self.raiz = destino

    # --- git -------------------------------------------------------------

    def clonar(self) -> None:
        log.info("clonando %s", self._repo)
        self._git("clone", "--depth", "1", self._url, str(self.raiz), cwd=None)
        self._git("config", "user.name", "segundo-cerebro[bot]")
        self._git("config", "user.email", "segundo-cerebro@users.noreply.github.com")

    def publicar(self, mensagem: str) -> None:
        self._git("add", "-A")
        if not self._git("status", "--porcelain", capturar=True).strip():
            log.info("nada mudou no vault")
            return
        self._git("commit", "-m", mensagem)
        # voce pode ter editado o vault pelo Obsidian enquanto o job rodava
        self._git("pull", "--rebase", "--autostash")
        self._git("push")
        log.info("push ok: %s", mensagem)

    def _git(self, *args: str, cwd: Path | None = ..., capturar: bool = False) -> str:
        r = subprocess.run(
            ["git", *args],
            cwd=str(self.raiz) if cwd is ... else cwd,
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            # nunca vaze o PAT (ele esta na URL do remote) no log de erro
            erro = _censurar(r.stderr.strip())
            raise RuntimeError(f"git {args[0]} falhou: {erro}")
        return r.stdout if capturar else ""

    # --- conteudo --------------------------------------------------------

    def projetos(self) -> list[str]:
        base = self.raiz / "projetos"
        return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []

    def indice(self) -> str:
        """Concatena os README.md dos projetos. E o unico contexto de roteamento."""
        partes = []
        for slug in self.projetos():
            readme = self.raiz / "projetos" / slug / "README.md"
            desc = readme.read_text(encoding="utf-8").strip() if readme.is_file() else ""
            partes.append(f"### {slug}\n{desc or '(sem descricao)'}")
        return "\n\n".join(partes) or "(nenhum projeto cadastrado ainda)"

    def garantir_projeto(self, slug: str) -> None:
        """Canal novo no Slack vira pasta nova no vault, com README de rascunho."""
        pasta = self.raiz / "projetos" / slug
        if pasta.is_dir():
            return
        (pasta / "notas").mkdir(parents=True, exist_ok=True)
        (pasta / "README.md").write_text(
            f"# {slug}\n\n"
            f"**Slug:** {slug}\n"
            f"**Status:** rascunho\n"
            f"**O que e:** TODO — escreva 5 linhas aqui. Este texto e o unico contexto "
            f"que o modelo usa pra rotear notas do canal de inbox.\n"
            f"**Assuntos que caem aqui:** TODO\n",
            encoding="utf-8",
        )
        log.info("projeto novo criado no vault: %s", slug)

    def escrever_nota(self, dados: dict, transcricao: str, meta: dict) -> Path:
        projeto = dados["projeto"]
        if projeto == INBOX or projeto not in self.projetos():
            pasta = self.raiz / INBOX
        else:
            pasta = self.raiz / "projetos" / projeto / "notas"
        pasta.mkdir(parents=True, exist_ok=True)

        dia = datetime.fromtimestamp(float(meta["ts"])).strftime("%Y-%m-%d")
        caminho = _sem_colisao(pasta, f"{dia}-{_slug(dados['slug_arquivo'])}")
        caminho.write_text(_markdown(dados, transcricao, meta), encoding="utf-8")
        log.info("nota escrita: %s", caminho.relative_to(self.raiz))
        return caminho

    def escrever_transcricao(self, projeto: str | None, transcricao: str, meta: dict) -> Path:
        """Escreve a nota com SO a transcricao (sem analise/resumo de LLM)."""
        if projeto and projeto != INBOX and projeto in self.projetos():
            pasta = self.raiz / "projetos" / projeto / "notas"
            rotulo = projeto
        else:
            pasta = self.raiz / INBOX
            rotulo = INBOX
        pasta.mkdir(parents=True, exist_ok=True)
        dia = datetime.fromtimestamp(float(meta["ts"])).strftime("%Y-%m-%d")
        fid = meta.get("file_id") or _slug(meta.get("arquivo") or "audio")
        caminho = pasta / f"{dia}-{_slug(fid)}.md"
        quando = datetime.fromtimestamp(float(meta["ts"])).astimezone().isoformat(timespec="seconds")
        fm = [
            "---",
            f"data: {quando}",
            f"projeto: {rotulo}",
            f"canal: {meta['canal']}",
            f"audio: {_yaml(meta['arquivo'])}",
            f"slack: {meta['permalink']}",
            "---",
            "",
        ]
        caminho.write_text("\n".join(fm) + transcricao.strip() + "\n", encoding="utf-8")
        log.info("transcricao escrita: %s", caminho.relative_to(self.raiz))
        return caminho

    def ler_json(self, rel: str, padrao: dict) -> dict:
        p = self.raiz / rel
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else padrao

    def escrever_json(self, rel: str, dados: dict) -> Path:
        p = self.raiz / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    # --- idempotencia ----------------------------------------------------

    def _notas(self):
        for base in (self.raiz / INBOX, self.raiz / "projetos"):
            if base.is_dir():
                yield from base.rglob("*.md")

    def ids_processados(self) -> set[str]:
        """IDs de arquivos do Slack que ja viraram nota/diario.

        Fonte de verdade: estado/processados.json commitado no proprio vault.
        Fallback: frontmatter `slack: .../files/<user>/<ID>/...` das notas ja
        existentes, entao mesmo um vault antigo (sem o JSON) nunca reprocessa.
        """
        estado = self.ler_json(ESTADO_PROCESSADOS, {})
        ids = set((estado.get("audio") or {}).keys())
        for p in self._notas():
            try:
                m = SLACK_FILE_RE.search(p.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if m:
                ids.add(m.group(1))
        return ids

    def registrar_processado(self, file_id: str, audio, destino: str) -> None:
        """Grava o ID do arquivo do Slack no livro-caixa do vault.

        Vai no mesmo commit da nota; se o push falhar nada e marcado. Se o
        codigo/prompt mudar amanha, o ID continua igual e a nota nao repete.
        """
        estado = self.ler_json(ESTADO_PROCESSADOS, {"versao": 1, "audio": {}})
        estado.setdefault("versao", 1)
        estado.setdefault("audio", {})[file_id] = {
            "ts": audio.ts,
            "canal": audio.canal,
            "arquivo": audio.nome,
            "destino": destino,
            "processado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self.escrever_json(ESTADO_PROCESSADOS, estado)

    # --- teto de uso e disjuntor -----------------------------------------

    def ler_uso(self) -> dict:
        return self.ler_json(ESTADO_USO, {"meses": {}})

    def salvar_uso(self, uso: dict) -> Path:
        p = self.escrever_json(ESTADO_USO, uso)
        linhas = [
            "# Uso e custo estimado — Segundo Cérebro",
            "",
            "Estimativa pelos precos de lista do Gemini, multiplicados pelo cambio configurado.",
            "",
            "| Mês | Áudios | Tokens áudio | Tokens texto in | Tokens out | USD | BRL |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for mes in sorted((uso.get("meses") or {})):
            r = uso["meses"][mes] or {}
            linhas.append(
                f"| {mes} | {int(r.get('audios') or 0)} | {int(r.get('audio_tokens') or 0)} | "
                f"{int(r.get('text_input_tokens') or 0)} | {int(r.get('output_tokens') or 0)} | "
                f"{float(r.get('custo_usd') or 0):.4f} | {float(r.get('custo_brl') or 0):.2f} |"
            )
        (self.raiz / "estado" / "uso.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")
        return p

    def bloqueio(self) -> dict | None:
        return self.ler_json(ESTADO_BLOQUEIO, {}) or None

    def bloquear(self, motivo: str) -> Path:
        return self.escrever_json(ESTADO_BLOQUEIO, {
            "motivo": motivo,
            "em": datetime.now().astimezone().isoformat(timespec="seconds"),
        })

    def contagem_por_dia(self) -> dict[str, int]:
        estado = self.ler_json(ESTADO_PROCESSADOS, {})
        saida: dict[str, int] = {}
        for info in (estado.get("audio") or {}).values():
            dia = str((info or {}).get("processado_em") or "")[:10]
            if dia:
                saida[dia] = saida.get(dia, 0) + 1
        return saida

    def anexar_diario(self, mes: str, dia: str, bullets: list[str]) -> Path:
        """Um arquivo por mes (atividades/YYYY-MM.md), com uma secao por dia."""
        p = self.raiz / "atividades" / f"{mes}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        linhas = (p.read_text(encoding="utf-8").splitlines()
                  if p.is_file() else [f"# Atividades — {mes}", ""])
        cabecalho = f"## {dia}"
        itens = [f"- {b}" for b in bullets]
        if cabecalho in linhas:
            i = linhas.index(cabecalho) + 1
            while i < len(linhas) and not linhas[i].startswith("## "):
                i += 1
            linhas[i:i] = itens
        else:
            linhas += [cabecalho, ""] + itens + [""]
        p.write_text("\n".join(linhas).rstrip() + "\n", encoding="utf-8")
        log.info("diario escrito: %s (%d bullets)", p.relative_to(self.raiz), len(bullets))
        return p


def _markdown(d: dict, transcricao: str, meta: dict) -> str:
    quando = datetime.fromtimestamp(float(meta["ts"])).astimezone().isoformat(timespec="seconds")
    tags = ", ".join(_slug(t) for t in d.get("tags", []))
    obscuros = d.get("pontos_obscuros") or []
    acoes = d.get("acoes") or []

    fm = [
        "---",
        f"data: {quando}",
        f"projeto: {d['projeto']}",
        f"tipo: {d['tipo']}",
        f"titulo: {_yaml(d['titulo'])}",
        f"tags: [{tags}]",
        f"canal: {meta['canal']}",
        f"confianca_roteamento: {d['confianca']}",
        f"roteamento: {_yaml(d['justificativa'])}",
        f"audio: {_yaml(meta['arquivo'])}",
        f"slack: {meta['permalink']}",
        "---",
    ]

    corpo = [
        "",
        f"# {d['titulo']}",
        "",
        "## Resumo",
        "",
        d["resumo"].strip(),
        "",
        "## Nota",
        "",
        d["texto_limpo"].strip(),
        "",
    ]
    if acoes:
        corpo += ["## Ações", ""] + [f"- [ ] {a}" for a in acoes] + [""]
    if obscuros:
        corpo += ["## Pontos que ficaram obscuros", ""] + [f"- {p}" for p in obscuros] + [""]
    corpo += [
        "---",
        "",
        "<details>",
        "<summary>Transcrição original</summary>",
        "",
        transcricao.strip(),
        "",
        "</details>",
        "",
    ]
    return "\n".join(fm + corpo)


def _slug(texto: str) -> str:
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", t.lower())).strip("-") or "nota"


def _yaml(v: str) -> str:
    return '"' + str(v).replace('"', "'").replace("\n", " ") + '"'


def _sem_colisao(pasta: Path, base: str) -> Path:
    caminho, n = pasta / f"{base}.md", 2
    while caminho.exists():
        caminho, n = pasta / f"{base}-{n}.md", n + 1
    return caminho


def _censurar(texto: str) -> str:
    return re.sub(r"x-access-token:[^@]+@", "x-access-token:***@", texto)
