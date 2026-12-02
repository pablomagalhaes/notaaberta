"""Painel do admin da instância (/admin): quem usa a API, quanto, com que erros, e suspensão de conta.

Login próprio, separado das contas de cliente: usuário e senha criados na VPS com `admin.py` (nunca pela web).
Sessão em cookie `na_admin` (HttpOnly, Secure, SameSite=Strict, 12 h), assinada com o segredo do servidor num
contexto diferente do da sessão de cliente: um cookie de cliente nunca vale como admin. Toda escrita exige o
cabeçalho `X-Nota: 1` (CSRF).

Rotas:
  POST /admin/entrar {usuario, senha}     POST /admin/sair
  GET  /admin/api/eu                      GET  /admin/api/resumo
  GET  /admin/api/contas                  GET  /admin/api/contas/{usuario_id}
  GET  /admin/api/empresas                todas as empresas (lojas) de todas as contas, com certificado, uso e notas
  POST /admin/api/contas/{usuario_id}/suspender {bloqueado: true|false}
  POST /admin/api/contas {email, nome, empresa?: {cnpj, razao, municipio_ibge, regime, inscricao_municipal?}}
  POST /admin/api/contas/{usuario_id}/senha       nova senha temporária (cliente esqueceu)
"""
from __future__ import annotations

import datetime as dt
import json
import re
from zoneinfo import ZoneInfo

from conta_web import Limite, Resultado, relatorio_uso
from contas import Contas, Erro, mes_atual

COOKIE = "na_admin"
TZ = ZoneInfo("America/Sao_Paulo")


def _cookie(valor: str, idade: int) -> str:
    return f"{COOKIE}={valor}; Path=/; Max-Age={idade}; HttpOnly; Secure; SameSite=Strict"


def _dia(delta: int = 0) -> str:
    return (dt.datetime.now(TZ) - dt.timedelta(days=delta)).strftime("%Y-%m-%d")


class Admin:
    def __init__(self, contas: Contas, webhooks=None):
        self.c, self.webhooks = contas, webhooks
        self.limite = Limite(10, 60)

    def tratar(self, metodo: str, caminho: str, consulta: str, cab: dict, corpo: bytes) -> Resultado:
        try:
            return self._rotear(metodo, caminho, cab, corpo)
        except Erro as e:
            return Resultado(e.status, {"erro": {"codigo": e.codigo, "mensagem": e.mensagem}})

    @staticmethod
    def _json(corpo: bytes) -> dict:
        try:
            d = json.loads(corpo or b"{}")
        except ValueError:
            raise Erro(400, "json_invalido", "corpo não é JSON") from None
        if not isinstance(d, dict):
            raise Erro(400, "json_invalido", "corpo precisa ser um objeto")
        return d

    def _quem(self, cab: dict) -> str | None:
        from http.cookies import CookieError, SimpleCookie
        jar = SimpleCookie()
        try:
            jar.load(cab.get("cookie", ""))
        except CookieError:
            return None
        m = jar.get(COOKIE)
        return self.c.admin_da_sessao(m.value) if m else None

    def _rotear(self, m: str, caminho: str, cab: dict, corpo: bytes) -> Resultado:
        if m != "GET" and cab.get("x-nota") != "1":
            raise Erro(403, "csrf", "pedido sem o cabeçalho X-Nota")
        if caminho == "/admin/entrar" and m == "POST":
            if not self.limite.aceita(cab.get("x-ip-cliente", "?")):
                raise Erro(429, "muitas_tentativas", "muitas tentativas; espere um minuto")
            d = self._json(corpo)
            token = self.c.entrar_admin(str(d.get("usuario", "")), str(d.get("senha", "")))
            return Resultado(200, {"ok": True}, cookies=[_cookie(token, 12 * 3600)])
        if caminho == "/admin/sair" and m == "POST":
            return Resultado(200, {"ok": True}, cookies=[_cookie("", 0)])

        admin = self._quem(cab)
        if not admin:
            raise Erro(401, "sem_sessao_admin", "entre como admin")
        partes = [p for p in caminho.split("/") if p][2:]  # sem "admin", "api"
        if not caminho.startswith("/admin/api/"):
            raise Erro(404, "rota_inexistente", "rota do admin não existe")
        if partes == ["eu"] and m == "GET":
            return Resultado(200, {"admin": admin})
        if partes == ["resumo"] and m == "GET":
            return Resultado(200, self.resumo())
        if partes == ["contas"] and m == "GET":
            return Resultado(200, {"contas": self.contas()})
        if partes == ["empresas"] and m == "GET":
            return Resultado(200, {"empresas": self.empresas()})
        if partes == ["contas"] and m == "POST":
            return Resultado(201, self.cadastrar(admin, self._json(corpo)))
        if len(partes) == 3 and partes[0] == "contas" and partes[2] == "senha" and m == "POST":
            self._conta_existe(partes[1])
            temporaria = self.c.nova_senha_pelo_admin(partes[1])
            print(f"admin {admin}: nova senha temporária para a conta {partes[1]}", flush=True)
            return Resultado(200, {"senha_temporaria": temporaria,
                                   "aviso": "repasse ao cliente; ela não aparece de novo e precisa ser trocada no 1º acesso"})
        if len(partes) == 2 and partes[0] == "contas" and m == "GET":
            return Resultado(200, self.conta(partes[1]))
        if len(partes) == 3 and partes[0] == "contas" and partes[2] == "suspender" and m == "POST":
            bloq = self._json(corpo).get("bloqueado", True)
            print(f"admin {admin}: conta {partes[1]} bloqueado={bool(bloq)}", flush=True)
            return Resultado(200, {"usuario": self.c.suspender(partes[1], bool(bloq))})
        raise Erro(404, "rota_inexistente", "rota do admin não existe")

    # ---------------------------------------------------------------- consultas

    def _um(self, sql: str, args=()) -> int:
        v = self.c.bd.execute(sql, args).fetchone()[0]
        return int(v or 0)

    def _linhas(self, sql: str, args=()) -> list[dict]:
        return [dict(r) for r in self.c.bd.execute(sql, args)]

    def resumo(self) -> dict:
        mes, hoje, d7, d30 = mes_atual(), _dia(), _dia(6), _dia(29)
        vence = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).isoformat()
        tem_wh = self.c.bd.execute("select 1 from sqlite_master where name = 'webhook_entregas'").fetchone()
        return {
            "contas": self._um("select count(*) from usuarios"),
            "contas_suspensas": self._um("select count(*) from usuarios where bloqueado = 1"),
            "contas_ativas_7d": self._um("select count(distinct usuario_id) from uso_api where dia >= ?", (d7,)),
            "empresas": self._um("select count(*) from empresas"),
            "empresas_com_certificado": self._um("select count(*) from certificados"),
            "certificados_vencendo_30d": self._um("select count(*) from certificados where valido_ate <= ?", (vence,)),
            "chaves": self._um("select count(*) from chaves"),
            "chamadas_hoje": self._um("select sum(chamadas) from uso_api where dia = ?", (hoje,)),
            "chamadas_7d": self._um("select sum(chamadas) from uso_api where dia >= ?", (d7,)),
            "erros_7d": self._um("select sum(erros) from uso_api where dia >= ?", (d7,)),
            "notas_mes": {nome: self._um(f"select count(*) from notas where mes = ? and {cond}", (mes,))
                          for nome, cond in (("emitidas_producao", "status = 'emitida' and producao = 1"),
                                             ("emitidas_teste", "status = 'emitida' and producao = 0"),
                                             ("recusadas", "status = 'recusada'"),
                                             ("canceladas", "status = 'cancelada'"))},
            "webhooks_falhando_7d": self._um("select count(*) from webhook_entregas where ok = 0 and proxima is null and "
                                             "evento != 'teste' and criado >= ?", (d7,)) if tem_wh else 0,
            "por_dia": self._linhas("select dia, sum(chamadas) chamadas, sum(erros) erros, count(distinct usuario_id) contas "
                                    "from uso_api where dia >= ? group by dia order by dia", (d30,)),
            "top_rotas_7d": self._linhas("select rota, sum(chamadas) chamadas, sum(erros) erros from uso_api where dia >= ? "
                                         "group by rota order by chamadas desc limit 12", (d7,)),
        }

    def contas(self) -> list[dict]:
        mes, d7 = mes_atual(), _dia(6)
        return self._linhas(
            "select u.id, u.email, u.nome, u.criado, u.bloqueado, "
            "case when u.google_sub like 'senha:%' then 'senha' else 'google' end via, "
            "(select count(*) from empresas e where e.usuario_id = u.id) empresas, "
            "(select count(*) from chaves k where k.usuario_id = u.id) chaves, "
            "(select coalesce(sum(chamadas), 0) from uso_api a where a.usuario_id = u.id and a.dia >= ?) chamadas_7d, "
            "(select coalesce(sum(erros), 0) from uso_api a where a.usuario_id = u.id and a.dia >= ?) erros_7d, "
            "(select max(ultimo) from uso_api a where a.usuario_id = u.id) ultimo_uso, "
            "(select count(*) from notas n join empresas e on e.id = n.empresa_id where e.usuario_id = u.id and n.mes = ? "
            " and n.status = 'emitida' and n.producao = 1) notas_producao_mes, "
            "(select count(*) from notas n join empresas e on e.id = n.empresa_id where e.usuario_id = u.id and n.mes = ? "
            " and n.status = 'emitida' and n.producao = 0) notas_teste_mes, "
            "(select count(*) from notas n join empresas e on e.id = n.empresa_id where e.usuario_id = u.id and n.mes = ? "
            " and n.status = 'recusada') recusadas_mes "
            "from usuarios u order by coalesce((select max(ultimo) from uso_api a where a.usuario_id = u.id), u.criado) desc",
            (d7, d7, mes, mes, mes))

    def empresas(self) -> list[dict]:
        """Cada empresa (a loja de um SaaS como o SparkAuto, ou o CNPJ de um cliente direto) com a conta dona,
        certificado, chaves só dela, uso da API em 7 dias e notas do mês (NFS-e, e NF-e/NFC-e quando a tabela existe)."""
        mes, d7 = mes_atual(), _dia(6)
        tabelas = {r[0] for r in self.c.bd.execute("select name from sqlite_master where type = 'table'")}

        def notas(tabela: str, cond: str) -> str:
            if tabela not in tabelas:
                return "0"
            return f"(select count(*) from {tabela} x where x.empresa_id = e.id and x.mes = :mes and {cond})"

        emitida_prod, emitida_teste = "status = 'emitida' and producao = 1", "status = 'emitida' and producao = 0"
        sql = ("select e.id, e.razao, e.cnpj, e.municipio_ibge, e.regime, e.criado, u.id usuario_id, u.email conta_email, "
               "u.nome conta_nome, u.bloqueado conta_bloqueada, c.valido_ate certificado_ate, "
               "(select count(*) from chaves k where k.empresa_id = e.id) chaves, "
               "(select coalesce(sum(chamadas), 0) from uso_api a where a.empresa_id = e.id and a.dia >= :d7) chamadas_7d, "
               "(select coalesce(sum(erros), 0) from uso_api a where a.empresa_id = e.id and a.dia >= :d7) erros_7d, "
               "(select max(ultimo) from uso_api a where a.empresa_id = e.id) ultimo_uso, "
               + notas("notas", emitida_prod) + " nfse_producao_mes, "
               + notas("notas", emitida_teste) + " nfse_teste_mes, "
               + notas("notas", "status = 'recusada'") + " nfse_recusadas_mes, "
               + notas("nfe_notas", emitida_prod) + " nfe_producao_mes, "
               + notas("nfce_notas", emitida_prod) + " nfce_producao_mes "
               "from empresas e join usuarios u on u.id = e.usuario_id left join certificados c on c.empresa_id = e.id "
               "order by coalesce((select max(ultimo) from uso_api a where a.empresa_id = e.id), e.criado) desc")
        return self._linhas(sql, {"mes": mes, "d7": d7})

    def _conta_existe(self, usuario_id: str) -> None:
        if not re.fullmatch(r"usu_[A-Za-z0-9_-]{1,40}", usuario_id) or not self.c.usuario(usuario_id):
            raise Erro(404, "conta_nao_encontrada", "conta não encontrada")

    def cadastrar(self, admin: str, d: dict) -> dict:
        """Conta (e-mail e senha temporária) e, se vier, a primeira empresa. A empresa é conferida antes: se der erro,
        nada é criado."""
        emp = d.get("empresa") or None
        if emp is not None and not isinstance(emp, dict):
            raise Erro(400, "json_invalido", "empresa precisa ser um objeto")
        if emp:
            self.c.conferir_empresa(str(emp.get("cnpj", "")), str(emp.get("razao", "")), emp.get("municipio_ibge"),
                                    str(emp.get("regime") or "simples"))
        u, temporaria = self.c.cadastrar_pelo_admin(str(d.get("email", "")), str(d.get("nome", "")))
        empresa = None
        if emp:
            try:
                empresa = self.c.cadastrar_empresa(u["id"], str(emp["cnpj"]), str(emp["razao"]), int(emp["municipio_ibge"]),
                                                   str(emp.get("regime") or "simples"),
                                                   str(emp.get("inscricao_municipal") or ""),
                                                   str(emp.get("regime_especial") or "0"))
            except Erro:
                self.c.apagar_conta(u["id"])  # CNPJ cadastrado por outra conta no meio tempo: desfaz
                raise
        print(f"admin {admin}: cadastrou a conta {u['id']} ({u['email']})"
              + (f" com a empresa {empresa['id']}" if empresa else ""), flush=True)
        return {"usuario": u, "empresa": empresa, "senha_temporaria": temporaria,
                "aviso": "repasse ao cliente; ela não aparece de novo e precisa ser trocada no 1º acesso"}

    def conta(self, usuario_id: str) -> dict:
        if not re.fullmatch(r"usu_[A-Za-z0-9_-]{1,40}", usuario_id):
            raise Erro(404, "conta_nao_encontrada", "conta não encontrada")
        u = self.c.usuario(usuario_id)
        if not u:
            raise Erro(404, "conta_nao_encontrada", "conta não encontrada")
        notas = self._linhas(
            "select n.id, n.ref, n.status, n.producao, n.criada, n.erros, e.razao from notas n join empresas e on "
            "e.id = n.empresa_id where e.usuario_id = ? order by n.criada desc limit 25", (usuario_id,))
        for n in notas:
            n["erros"] = json.loads(n["erros"] or "[]")
            n["producao"] = bool(n["producao"])
        return {"usuario": u, "empresas": self.c.empresas(usuario_id), "chaves": self.c.chaves(usuario_id),
                "uso": relatorio_uso(self.c, usuario_id, 30), "ultimas_notas": notas,
                "webhook": self.webhooks.ver(usuario_id, 20) if self.webhooks else None}
