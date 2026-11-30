"""Admins do painel /admin. Só pela linha de comando da VPS: a web nunca cria admin.

    docker compose exec nota-aberta /venv/bin/python admin.py criar pablo
    docker compose exec nota-aberta /venv/bin/python admin.py senha pablo      # troca a senha
    docker compose exec nota-aberta /venv/bin/python admin.py listar
    docker compose exec nota-aberta /venv/bin/python admin.py remover pablo

A senha é pedida no terminal (não aparece nem fica no histórico do shell). Usa o mesmo banco do servidor (NOTA_DB).
"""
from __future__ import annotations

import getpass
import os
import sys

from contas import Contas, Erro


def abrir() -> Contas:
    caminho, segredo = os.environ.get("NOTA_DB", ""), os.environ.get("NOTA_SEGREDO_SESSAO", "")
    if not caminho or len(segredo) < 32:
        sys.exit("NOTA_DB e NOTA_SEGREDO_SESSAO precisam estar no ambiente (rode dentro do contêiner)")
    return Contas(caminho, segredo.encode())


def pedir_senha() -> str:
    senha = getpass.getpass("Senha (10+ caracteres): ")
    if senha != getpass.getpass("Repita a senha: "):
        sys.exit("as senhas não conferem")
    return senha


def main(args: list[str]) -> int:
    if not args or args[0] not in ("criar", "senha", "listar", "remover") or (args[0] != "listar" and len(args) != 2):
        print(__doc__)
        return 2
    c = abrir()
    try:
        if args[0] == "listar":
            for a in c.admins():
                print(f"{a['usuario']:<24} criado {a['criado']}  último acesso {a['ultimo_acesso'] or '-'}")
            return 0
        if args[0] == "remover":
            print("removido" if c.remover_admin(args[1]) else "não existe")
            return 0
        existe = any(a["usuario"] == args[1].lower() for a in c.admins())
        if args[0] == "criar" and existe:
            sys.exit("já existe; para trocar a senha use: admin.py senha " + args[1])
        if args[0] == "senha" and not existe:
            sys.exit("não existe; para criar use: admin.py criar " + args[1])
        c.salvar_admin(args[1], pedir_senha())
        print(("admin criado: " if args[0] == "criar" else "senha trocada: ") + args[1].lower())
        return 0
    except Erro as e:
        sys.exit(e.mensagem)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
