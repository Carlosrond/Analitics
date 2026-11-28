"""Confere as evidências da PR contra os arquivos de produto alterados."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess


VISUAIS_DO_PROJETO = ["app.py"]
EXTENSOES_VISUAIS = {".tsx", ".jsx", ".css", ".scss", ".less", ".vue", ".svelte",
                     ".html", ".liquid", ".svg", ".png", ".webp", ".jpg", ".jpeg",
                     ".gif", ".ico", ".avif", ".woff", ".woff2", ".ttf"}
PASTAS_DE_PROCESSO = {".github", ".claude", ".agents", "docs", "tests", "test",
                      "__tests__", "__mocks__", "fixtures", "e2e"}
ARQUIVOS_GERADOS = {"package-lock.json", "bun.lock", "bun.lockb", "yarn.lock",
                     "pnpm-lock.yaml", "routeTree.gen.ts"}


def git(*args):
    return subprocess.check_output(["git", *args])


def item_de_produto(nome):
    p = PurePosixPath(nome)
    return not (set(p.parts) & PASTAS_DE_PROCESSO or p.suffix.lower() in {".md", ".mdx", ".rst"}
                or p.name in ARQUIVOS_GERADOS
                or re.search(r"(?:^|[._-])(?:test|teste|tests|spec)(?:[._-]|$)", p.name, re.I))


def alteracoes(base, head):
    saida = git("diff", "--raw", "-z", "--no-abbrev", "--no-renames", base + "..." + head)
    campos = saida.split(b"\0")[:-1]
    return [(os.fsdecode(nome), meta) for meta, nome in zip(campos[::2], campos[1::2])]


def assinatura(itens):
    h = hashlib.sha256()
    for nome, meta in sorted(itens):
        h.update(os.fsencode(nome) + b"\0" + meta + b"\0")
    return h.hexdigest()[:16]


def linhas_visiveis(corpo):
    texto = re.sub(r"<!--.*?(?:-->|$)", "", corpo, flags=re.S)
    cerca = None
    for linha in texto.splitlines():
        marca = re.match(r"^\s*(`{3,}|~{3,})", linha)
        if marca:
            delimitador = marca.group(1)
            if cerca is None:
                cerca = delimitador
            elif delimitador.startswith(cerca):
                cerca = None
        elif cerca is None:
            yield linha.strip()


def comprovado(linhas, titulo, chave, numero_campos):
    for linha in linhas:
        prefixo = titulo + ": "
        if not linha.startswith(prefixo):
            continue
        campos = [p.strip() for p in linha[len(prefixo):].split("|")]
        if len(campos) != numero_campos + 1 or campos[0] != chave:
            continue
        if all(len(p) >= 3 and not re.search(r"[<>]|^\.{2,}$", p) and p.casefold()
               not in {"todo", "pendente", "n/a", "teste", "resultado", "revisor", "evidência"}
               for p in campos[1:]):
            return True
    return False


def avaliar(itens, corpo):
    linhas = list(linhas_visiveis(corpo))
    indireto = any(l.casefold() == "impacto visual: sim" for l in linhas)
    produto = [(n, m) for n, m in itens if item_de_produto(n)]
    if not produto and not indireto:
        return None, []
    chave = assinatura(produto or itens)
    visual = indireto or any(PurePosixPath(n).suffix.lower() in EXTENSOES_VISUAIS or
                             any(PurePosixPath(n).match(p) for p in VISUAIS_DO_PROJETO)
                             for n, _ in produto)
    faltas = []
    if not comprovado(linhas, "Funcional verificado", chave, 2):
        faltas.append(f"Funcional verificado: {chave} | <teste ou cenário> | <resultado observado>")
    if visual and not comprovado(linhas, "UX conferida", chave, 3):
        faltas.append(f"UX conferida: {chave} | <quem revisou> | <tela, perfil e tamanho> | <evidência observada>")
    return chave, faltas


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base")
    p.add_argument("--head", default="HEAD")
    p.add_argument("--corpo", type=Path, help="Arquivo com a descrição da PR para conferência local")
    args = p.parse_args()
    if args.base:
        base, head = args.base, args.head
        corpo = args.corpo.read_text() if args.corpo else ""
    else:
        evento = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        pr = evento["pull_request"]
        base, head, corpo = pr["base"]["sha"], pr["head"]["sha"], pr.get("body") or ""
    chave, faltas = avaliar(alteracoes(base, head), corpo)
    print("Versão dos arquivos de produto: " + chave if chave else "Sem alteração de produto para conferir.")
    if faltas:
        print("Após a conferência, preencha as linhas na descrição da PR:")
        print("\n".join(faltas))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
