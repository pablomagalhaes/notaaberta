"""Rotas da conta: login com Google, empresas, certificado, emissão, notas, chaves de API e plano.

Autenticação: cookie de sessão `na_sessao` (HttpOnly, Secure, SameSite=Lax) para a página, ou
`Authorization: Bearer na_...` para sistema e agente. Toda escrita pelo cookie exige o cabeçalho `X-Nota: 1`, que um
formulário de outro site não consegue mandar (CSRF); pela chave de API ele não é preciso.

Ambiente da emissão: produção restrita (sem valor fiscal) por padrão. Produção só com `NOTA_PRODUCAO=1` no servidor.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import os
import re
import threading
import time
import urllib.parse
from http.cookies import CookieError, SimpleCookie

import cofre
from clientes import Clientes, consultar_cnpj
import email_nota
import oauth
import planos as planos_mod
import contas as contas_mod
from contas import Contas, Erro
from emissor import Emissor
from emissor_nfce import EmissorNfce
from emissor_mdfe import EmissorMdfe
from emissor_nfe import EmissorNfe
from webhooks import Webhooks

COOKIE = "na_sessao"
_EMPRESA_NA_ROTA = re.compile(r"^/conta/empresas/(emp_[A-Za-z0-9_-]{1,40})")


def rota_de_uso(metodo: str, caminho: str) -> str:
    """Nome curto da operação para o painel de uso (sem ids, para agrupar)."""
    p = [x for x in caminho.split("/") if x][1:]
    if not p:
        return "outro"
    if p[0] != "empresas":
        return f"{p[0]}.{metodo.lower()}"
    if len(p) <= 2:
        return {"POST": "empresa.criar", "PATCH": "empresa.editar"}.get(metodo, "empresa.ver")
    r = p[2:]
    if r[0] == "notas":
        if len(r) == 1:
            return "nfse.emitir" if metodo == "POST" else "nfse.listar"
        return {"conferir": "nfse.conferir", "cancelar": "nfse.cancelar", "pdf": "nfse.pdf", "xml": "nfse.xml",
                "email": "nfse.email"}.get(r[-1], "nfse.outro")
    if r[0] in ("nfe", "nfce", "mdfe"):
        if len(r) == 1:
            return f"{r[0]}.emitir" if metodo == "POST" else f"{r[0]}.listar"
        return f"{r[0]}." + r[-1]
    return f"{r[0]}.{metodo.lower()}"


class Limite:
    """Janela deslizante em memória por chave (IP): cadastro e login por senha não viram força bruta."""

    def __init__(self, maximo: int, janela: float, relogio=time.monotonic):
        self.maximo, self.janela, self.relogio, self.marcas, self.trava = maximo, janela, relogio, {}, threading.Lock()

    def aceita(self, chave: str) -> bool:
        agora = self.relogio()
        with self.trava:
            marcas = [t for t in self.marcas.get(chave, []) if agora - t < self.janela]
            if len(marcas) >= self.maximo:
                self.marcas[chave] = marcas
                return False
            marcas.append(agora)
            self.marcas[chave] = marcas
            if len(self.marcas) > 50_000:  # memória limitada mesmo sob ataque
                self.marcas = {k: v for k, v in self.marcas.items() if v and agora - v[-1] < self.janela}
            return True
COOKIE_OAUTH = "na_oauth"
COOKIE_VOLTA = "na_volta"
VOLTAS = ("/operacao",)


class Resultado:
    def __init__(self, status: int, corpo: object = None, *, redirecionar: str = "", cookies: list[str] | None = None,
                 bruto: bytes | None = None, tipo: str = "", arquivo: str = ""):
        self.status, self.corpo, self.redirecionar, self.cookies = status, corpo, redirecionar, cookies or []
        self.bruto, self.tipo, self.arquivo = bruto, tipo, arquivo  # arquivo: nome do download (só [A-Za-z0-9.-])


def danfe(nfe_proc: str) -> bytes:
    """DANFE (PDF da NF-e) pela BrazilFiscalReport (LGPL, a mesma do emissor da casa), a partir do nfeProc autorizado."""
    try:
        from brazilfiscalreport.danfe import Danfe
    except ImportError:
        raise Erro(503, "danfe_desligado", "o gerador de DANFE não está instalado neste servidor; baixe o XML") from None
    return bytes(Danfe(xml=nfe_proc).output())


def danfce(nfe_proc: str) -> bytes:
    """DANFE NFC-e (cupom com o QR-Code) pela BrazilFiscalReport, a partir do nfeProc autorizado da NFC-e."""
    try:
        from brazilfiscalreport.danfce import Danfce
    except ImportError:
        raise Erro(503, "danfce_desligado", "o gerador de DANFE NFC-e não está instalado neste servidor; baixe o XML") from None
    return bytes(Danfce(xml=nfe_proc).output())


def damdfe(mdfe_proc: str) -> bytes:
    """DAMDFE (PDF que viaja com a carga) pela BrazilFiscalReport, a partir do mdfeProc autorizado."""
    try:
        from brazilfiscalreport.damdfe import Damdfe
    except ImportError:
        raise Erro(503, "damdfe_desligado", "o gerador de DAMDFE não está instalado neste servidor; baixe o XML") from None
    return bytes(Damdfe(xml=mdfe_proc).output())


def dacce(proc_evento: str, emitente: dict) -> bytes:
    """DACCE (PDF da carta de correção) pela BrazilFiscalReport, a partir do procEventoNFe registrado. O documento
    oficial continua sendo o XML; o PDF é a representação gráfica que o contador e o cliente leem."""
    try:
        from brazilfiscalreport.dacce import DaCCe
    except ImportError:
        raise Erro(503, "dacce_desligado", "o gerador de PDF da carta de correção não está instalado; baixe o XML") from None
    return bytes(DaCCe(xml=proc_evento, emitente=emitente).output())


def danfse(nfse_xml: str, env: dict) -> bytes:
    """PDF oficial da NFS-e pelo DANFSe Service da Receita (Go), que roda ao lado em DANFSE_URL."""
    import urllib.error
    import urllib.request
    base = env.get("DANFSE_URL", "")
    if not base:
        raise Erro(503, "danfse_desligado", "o gerador de PDF não está ligado neste servidor")
    req = urllib.request.Request(base.rstrip("/") + "/api/danfse", data=nfse_xml.encode(), method="POST",
                                 headers={"Content-Type": "application/xml"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read()
    except (urllib.error.URLError, OSError):
        raise Erro(502, "danfse_falhou", "o gerador de PDF não respondeu; tente de novo") from None


def relatorio_uso(c: Contas, usuario_id: str, dias: int = 30) -> dict:
    """Uso da API de uma conta: por dia, por chave e por operação; notas do mês por status."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    desde = (dt.datetime.now(ZoneInfo("America/Sao_Paulo")) - dt.timedelta(days=dias - 1)).strftime("%Y-%m-%d")

    def linhas(sql, args=()):
        return [dict(r) for r in c.bd.execute(sql, args)]

    por_dia = linhas("select dia, sum(chamadas) chamadas, sum(erros) erros from uso_api where usuario_id = ? and dia >= ? "
                     "group by dia order by dia", (usuario_id, desde))
    por_chave = linhas("select u.chave, coalesce(k.nome, case u.chave when 'painel' then 'Painel (navegador)' else 'chave revogada' "
                       "end) nome, k.empresa_id, sum(u.chamadas) chamadas, sum(u.erros) erros, max(u.ultimo) ultimo "
                       "from uso_api u left join chaves k on k.usuario_id = u.usuario_id and k.prefixo = u.chave "
                       "where u.usuario_id = ? and u.dia >= ? group by u.chave order by chamadas desc", (usuario_id, desde))
    por_rota = linhas("select rota, sum(chamadas) chamadas, sum(erros) erros from uso_api where usuario_id = ? and dia >= ? "
                      "group by rota order by chamadas desc", (usuario_id, desde))
    por_empresa = linhas("select e.id, e.razao, e.cnpj, "
                         "(select count(*) from notas n where n.empresa_id = e.id and n.mes = ? and n.status = 'emitida' and n.producao = 1) producao, "
                         "(select count(*) from notas n where n.empresa_id = e.id and n.mes = ? and n.status = 'emitida' and n.producao = 0) teste, "
                         "(select count(*) from notas n where n.empresa_id = e.id and n.mes = ? and n.status = 'recusada') recusadas, "
                         "(select count(*) from notas n where n.empresa_id = e.id and n.mes = ? and n.status = 'cancelada') canceladas "
                         "from empresas e where e.usuario_id = ? order by e.razao",
                         (*(contas_mod.mes_atual(),) * 4, usuario_id))
    return {"dias": dias, "por_dia": por_dia, "por_chave": por_chave, "por_rota": por_rota, "notas_do_mes": por_empresa}


def _cookie(nome: str, valor: str, idade: int) -> str:
    return f"{nome}={valor}; Path=/; Max-Age={idade}; HttpOnly; Secure; SameSite=Lax"


class Conta:
    def __init__(self, contas: Contas, *, base: str, planos: planos_mod.Planos | None = None, emissor: Emissor | None = None,
                 emissor_nfe: EmissorNfe | None = None, webhooks: Webhooks | None = None,
                 env: dict | None = None, emissor_nfce: EmissorNfce | None = None):
        self.c, self.base, self.env = contas, base.rstrip("/"), env if env is not None else os.environ
        self.planos = planos or planos_mod.Planos()
        self.emissor = emissor or Emissor(contas, producao=self.env.get("NOTA_PRODUCAO") == "1")
        self.emissor_nfe = emissor_nfe or EmissorNfe(contas, producao=self.emissor.producao)
        self.emissor_nfce = emissor_nfce or EmissorNfce(contas, producao=self.emissor.producao)
        self.emissor_mdfe = EmissorMdfe(contas, self.emissor_nfe, producao=self.emissor.producao)
        self.webhooks = webhooks or Webhooks(contas, env=self.env)
        self.clientes = Clientes(contas)
        self.limite_login = Limite(10, 60)  # por IP: 10 tentativas de senha por minuto
        self.limite_cadastro = Limite(5, 3600)  # por IP: 5 contas novas por hora
        self.limite_cnpj = Limite(30, 60)  # por conta: consultas de CNPJ por minuto (a BrasilAPI é pública e gratuita)
        self.limite_email = Limite(40, 3600)  # por conta: 40 e-mails de nota por hora (o painel não vira disparador)
        self._ctx = threading.local()

    # ---------------------------------------------------------------- portas

    def tratar(self, metodo: str, caminho: str, consulta: str, cab: dict, corpo: bytes) -> Resultado:
        self._ctx.quem = None
        try:
            r = self._rotear(metodo, caminho, urllib.parse.parse_qs(consulta), cab, corpo)
        except Erro as e:
            r = Resultado(e.status, {"erro": {"codigo": e.codigo, "mensagem": e.mensagem, **e.detalhes}})
        except cofre.CofreIndisponivel:
            r = Resultado(503, {"erro": {"codigo": "cofre_indisponivel", "mensagem": "o cofre de certificados está fora do ar"}})
        self._registrar(metodo, caminho, r.status)
        return r

    def _registrar(self, metodo: str, caminho: str, status: int) -> None:
        """Uso por conta, chave e empresa (o painel do cliente e o do admin leem daqui). Nunca derruba o pedido."""
        quem = getattr(self._ctx, "quem", None)
        if not quem or not caminho.startswith("/conta/") or caminho in ("/conta/eu", "/conta/uso", "/conta/planos"):
            return
        m = _EMPRESA_NA_ROTA.match(caminho)
        try:
            self.c.registrar_uso(quem[0], quem[1], m.group(1) if m else "", rota_de_uso(metodo, caminho), status < 400)
        except Exception as e:  # noqa: BLE001
            print(f"uso: {type(e).__name__}: {e}", flush=True)

    def _cookies(self, cab: dict) -> dict:
        jar = SimpleCookie()
        try:
            jar.load(cab.get("cookie", ""))
        except CookieError:  # cookie malformado de outro site no mesmo domínio: ignora
            return {}
        return {k: m.value for k, m in jar.items()}

    def _quem(self, cab: dict) -> tuple[dict | None, bool]:
        """(usuário, veio por chave de API)."""
        aut = cab.get("authorization", "")
        if aut.lower().startswith("bearer "):
            u = self.c.usuario_da_chave(aut[7:].strip())
            if not u:
                raise Erro(401, "chave_invalida", "chave de API inválida ou revogada")
            self._ctx.quem = (u["id"], u["chave_prefixo"])
            return u, True
        u = self.c.usuario_da_sessao(self._cookies(cab).get(COOKIE, ""))
        if u:
            self._ctx.quem = (u["id"], "painel")
        return u, False

    def _exigir(self, cab: dict, metodo: str) -> dict:
        u, por_chave = self._quem(cab)
        if not u:
            raise Erro(401, "sem_sessao", "entre com a sua conta ou use uma chave de API")
        if u.get("bloqueado"):
            raise Erro(403, "conta_suspensa", "esta conta está suspensa; fale com o suporte")
        if metodo != "GET" and not por_chave and cab.get("x-nota") != "1":
            raise Erro(403, "csrf", "pedido sem o cabeçalho X-Nota")
        return u

    @staticmethod
    def _json(corpo: bytes) -> dict:
        try:
            d = json.loads(corpo or b"{}")
        except ValueError:
            raise Erro(400, "json_invalido", "corpo não é JSON") from None
        if not isinstance(d, dict):
            raise Erro(400, "json_invalido", "corpo precisa ser um objeto")
        return d

    def _mestra(self) -> bytes:
        return cofre.chave_mestra(self.env)

    # ---------------------------------------------------------------- rotas

    def _rotear(self, m: str, caminho: str, q: dict, cab: dict, corpo: bytes) -> Resultado:
        if caminho == "/entrar/google" and m == "GET":
            if not oauth.configurado("google"):
                raise Erro(503, "login_indisponivel", "o login com Google ainda não está configurado neste servidor")
            url, estado = oauth.iniciar("google", self.base)
            # Volta depois do login só para destinos da lista (nunca um endereço livre: seria redirecionamento aberto).
            volta = q.get("volta", [""])[0]
            cookies = [_cookie(COOKIE_OAUTH, estado, 600)] + ([_cookie(COOKIE_VOLTA, volta.strip("/"), 600)]
                                                              if volta in VOLTAS else [])
            return Resultado(302, redirecionar=url, cookies=cookies)
        if caminho == "/entrar/google/retorno" and m == "GET":
            estado, _, verif = self._cookies(cab).get(COOKIE_OAUTH, "").partition(".")
            if not estado or q.get("state", [""])[0] != estado:
                raise Erro(400, "estado_invalido", "o login expirou ou veio de outra aba; tente de novo")
            ident = oauth.identidade("google", q.get("code", [""])[0], self.base, verif)
            u = self.c.entrar_google(ident)
            if u.get("bloqueado"):
                raise Erro(403, "conta_suspensa", "esta conta está suspensa; fale com o suporte")
            volta = "/" + self._cookies(cab).get(COOKIE_VOLTA, "")
            return Resultado(302, redirecionar=volta if volta in VOLTAS else "/painel.html",
                             cookies=[_cookie(COOKIE, self.c.emitir_sessao(u["id"]), 14 * 24 * 3600), _cookie(COOKIE_OAUTH, "", 0),
                                      _cookie(COOKIE_VOLTA, "", 0)])
        if caminho in ("/entrar/senha", "/entrar/cadastro") and m == "POST":
            if cab.get("x-nota") != "1":
                raise Erro(403, "csrf", "pedido sem o cabeçalho X-Nota")
            ip = cab.get("x-ip-cliente", "?")
            d = self._json(corpo)
            if caminho == "/entrar/cadastro":
                if not self.limite_cadastro.aceita(ip):
                    raise Erro(429, "muitos_cadastros", "muitas contas criadas deste endereço; tente mais tarde")
                u = self.c.cadastrar_com_senha(str(d.get("email", "")), str(d.get("senha", "")), str(d.get("nome", "")))
                status = 201
            else:
                if not self.limite_login.aceita(ip):
                    raise Erro(429, "muitas_tentativas", "muitas tentativas; espere um minuto")
                u = self.c.entrar_com_senha(str(d.get("email", "")), str(d.get("senha", "")))
                status = 200
            return Resultado(status, {"usuario": {"id": u["id"], "email": u["email"], "nome": u["nome"]}},
                             cookies=[_cookie(COOKIE, self.c.emitir_sessao(u["id"]), 14 * 24 * 3600)])
        if caminho == "/sair":
            return Resultado(302, redirecionar="/", cookies=[_cookie(COOKIE, "", 0)])
        if caminho == "/conta/planos" and m == "GET":
            return Resultado(200, {"planos": [p | {"checkout": planos_mod.link_checkout(p)} for p in self.planos.lista],
                                   "sob_medida": planos_mod.sob_medida(), "producao": self.emissor.producao,
                                   "login_google": oauth.configurado("google")})

        u = self._exigir(cab, m)
        partes = [p for p in caminho.split("/") if p][1:]  # sem o "conta"
        # Senha temporária trava só a sessão do painel; as chaves de API seguem (a integração não pode cair por isso).
        if u.get("trocar_senha") and self._ctx.quem and self._ctx.quem[1] == "painel" and partes not in (["eu"], ["senha"]):
            raise Erro(403, "trocar_senha", "troque a senha temporária antes de continuar")
        escopo = u.get("escopo")
        if escopo:  # chave de loja: só a própria empresa; não cria empresa, chave nem webhook
            if partes == ["eu"] and m == "GET":
                return Resultado(200, {"usuario": {"id": u["id"]}, "escopo": escopo,
                                       "empresas": [self.c.empresa(u["id"], escopo)], "producao": self.emissor.producao})
            if len(partes) < 2 or partes[0] != "empresas" or partes[1] != escopo:
                raise Erro(403, "chave_restrita", "esta chave só vale para a empresa " + escopo)
            return self._empresa(m, u, partes[1], partes[2:], corpo)
        if partes == ["eu"] and m == "GET":
            plano = self.planos.do_email(u["email"])
            return Resultado(200, {"usuario": u, "plano": plano, "empresas": self.c.empresas(u["id"]),
                                   "chaves": self.c.chaves(u["id"]), "producao": self.emissor.producao,
                                   "login_google": oauth.configurado("google"), "email_ativo": email_nota.configurado(self.env)})
        if partes == ["senha"] and m == "POST":
            d = self._json(corpo)
            self.c.trocar_senha(u["id"], str(d.get("atual", "")), str(d.get("nova", "")))
            return Resultado(200, {"ok": True})
        if partes == ["uso"] and m == "GET":
            try:
                dias = max(1, min(int(q.get("dias", ["30"])[0]), 90))
            except ValueError:
                dias = 30
            return Resultado(200, relatorio_uso(self.c, u["id"], dias) | {"webhook": self.webhooks.ver(u["id"], 10)})
        if partes == ["plano", "atualizar"] and m == "POST":
            self.planos.esquecer(u["email"])
            return Resultado(200, {"plano": self.planos.do_email(u["email"])})
        if partes == ["empresas"] and m == "POST":
            d = self._json(corpo)
            plano = self.planos.do_email(u["email"])
            if plano["empresas"] is not None and len(self.c.empresas(u["id"])) >= plano["empresas"]:
                raise Erro(402, "limite_empresas", f"o plano {plano['nome']} permite {plano['empresas']} empresa(s)")
            try:
                ibge = int(d.get("municipio_ibge", 0))
            except (TypeError, ValueError):
                raise Erro(422, "municipio_invalido", "código IBGE do município tem 7 dígitos") from None
            return Resultado(201, self.c.cadastrar_empresa(u["id"], str(d.get("cnpj", "")), str(d.get("razao", "")),
                                                            ibge, str(d.get("regime", "simples")),
                                                            str(d.get("inscricao_municipal") or ""),
                                                            str(d.get("regime_especial") or "0")))
        if len(partes) >= 2 and partes[0] == "empresas":
            return self._empresa(m, u, partes[1], partes[2:], corpo)
        if partes == ["chaves"] and m == "POST":
            d = self._json(corpo)
            eid = str(d.get("empresa_id") or "") or None
            return Resultado(201, {"chave": self.c.criar_chave(u["id"], str(d.get("nome", "")), eid), "empresa_id": eid,
                                   "aviso": "guarde agora: ela não aparece de novo"})
        if len(partes) == 2 and partes[0] == "cnpj" and m == "GET":
            if not self.limite_cnpj.aceita(u["id"]):
                raise Erro(429, "muitas_consultas", "muitas consultas de CNPJ; espere um minuto")
            return Resultado(200, consultar_cnpj(partes[1]))
        if partes == ["clientes"] and m == "GET":
            return Resultado(200, {"clientes": self.clientes.lista(u["id"])})
        if partes == ["clientes"] and m == "PUT":
            return Resultado(200, self.clientes.salvar(u["id"], self._json(corpo)))
        if len(partes) == 2 and partes[0] == "clientes" and m == "DELETE":
            if not self.clientes.apagar(u["id"], partes[1]):
                raise Erro(404, "cliente_nao_encontrado", "cliente não encontrado")
            return Resultado(200, {"apagado": True})
        if partes == ["webhook"] and m == "PUT":
            return Resultado(200, self.webhooks.configurar(u["id"], str(self._json(corpo).get("url", "")), self._mestra()))
        if partes == ["webhook"] and m == "GET":
            return Resultado(200, self.webhooks.ver(u["id"]))
        if partes == ["webhook"] and m == "DELETE":
            return Resultado(200, {"apagado": self.webhooks.apagar(u["id"])})
        if partes == ["webhook", "teste"] and m == "POST":
            return Resultado(200, self.webhooks.testar(u["id"], self._mestra()))
        if len(partes) == 2 and partes[0] == "chaves" and m == "DELETE":
            return Resultado(200, {"revogadas": self.c.revogar_chave(u["id"], partes[1])})
        raise Erro(404, "rota_inexistente", "rota da conta não existe")

    def _empresa(self, m: str, u: dict, eid: str, resto: list[str], corpo: bytes) -> Resultado:
        if not re.fullmatch(r"emp_[A-Za-z0-9_-]{1,40}", eid):
            raise Erro(404, "empresa_nao_encontrada", "empresa não encontrada")
        if resto == [] and m == "GET":
            return Resultado(200, self.c.empresa(u["id"], eid))
        if resto == [] and m == "PATCH":  # razao, regime, inscricao_municipal e regime_especial; o resto do corpo é ignorado
            d = self._json(corpo)
            return Resultado(200, self.c.editar_empresa(u["id"], eid, {k: d[k] for k in ("razao", "regime", "inscricao_municipal", "regime_especial")
                                                                     if k in d}))
        if resto == ["certificado"] and m == "POST":
            d = self._json(corpo)
            try:
                pfx = base64.b64decode(str(d.get("pfx_base64", "")), validate=True)
            except (binascii.Error, ValueError):
                raise Erro(422, "pfx_invalido", "envie o arquivo .pfx em base64") from None
            return Resultado(201, self.c.guardar_certificado(u["id"], eid, pfx, str(d.get("senha", "")), self._mestra()))
        if resto == ["certificado"] and m == "DELETE":
            return Resultado(200, {"apagado": self.c.apagar_certificado(u["id"], eid)})
        if resto == ["notas"] and m == "GET":
            return Resultado(200, {"notas": self.emissor.notas(u["id"], eid)})
        if resto == ["notas", "conferir"] and m == "POST":
            return Resultado(200, self.emissor.conferir(u["id"], eid, self._json(corpo)))
        if resto == ["notas"] and m == "POST":
            plano = self.planos.do_email(u["email"])
            pedido = self._json(corpo)
            nota = self.emissor.emitir(u["id"], eid, pedido, limite_mes=plano["notas_mes"], mestra=self._mestra())
            if nota["status"] == "emitida":
                self.clientes.da_nota(u["id"], pedido.get("tomador"))
            return Resultado(201 if nota["status"] == "emitida" else 202, nota)
        if len(resto) == 3 and resto[0] == "notas" and resto[2] == "cancelar" and m == "POST":
            d = self._json(corpo)
            return Resultado(200, self.emissor.cancelar(u["id"], eid, resto[1], motivo_codigo=str(d.get("motivo_codigo", "1")),
                                                        motivo=str(d.get("motivo", "")), mestra=self._mestra()))
        if len(resto) == 3 and resto[0] == "notas" and resto[2] == "pdf" and m == "GET":
            self.c.empresa(u["id"], eid)
            linha = self.c.bd.execute("select nfse_xml from notas where id = ? and empresa_id = ? and status = 'emitida'",
                                      (resto[1], eid)).fetchone()
            if not linha or not linha[0]:
                raise Erro(404, "nota_sem_xml", "nota não emitida ou sem o XML da NFS-e")
            return Resultado(200, bruto=danfse(linha[0], self.env), tipo="application/pdf")
        if len(resto) == 3 and resto[0] == "notas" and resto[2] == "xml" and m == "GET":
            self.c.empresa(u["id"], eid)
            linha = self.c.bd.execute("select nfse_xml, chave from notas where id = ? and empresa_id = ? "
                                      "and status in ('emitida', 'cancelada')", (resto[1], eid)).fetchone()
            if not linha or not linha[0]:
                raise Erro(404, "nota_sem_xml", "nota não emitida ou sem o XML da NFS-e")
            return Resultado(200, bruto=linha[0].encode(), tipo="application/xml", arquivo=f"{linha[1] or resto[1]}-nfse.xml")
        if resto == ["situacao"] and m == "GET":
            return Resultado(200, self._situacao(u, eid))
        if len(resto) == 3 and resto[0] == "notas" and resto[2] == "email" and m == "POST":
            self._email_ligado()
            emp = self.c.empresa(u["id"], eid)
            linha = self.c.bd.execute("select id from notas where id = ? and empresa_id = ? and status = 'emitida'",
                                      (resto[1], eid)).fetchone()
            if not linha:
                raise Erro(404, "nota_nao_emitida", "só nota emitida vai por e-mail")
            n = self.emissor.nota_por_id(linha[0])
            if not n["nfse_xml"]:
                raise Erro(404, "nota_sem_xml", "nota sem o XML da NFS-e")
            pub = self.emissor.publica(n)
            para = str(self._json(corpo).get("para") or (n["pedido"].get("tomador") or {}).get("email") or "")
            numero = pub["numero_nfse"] or str(n["numero"])
            nome = f"nfse-{n['chave'] or n['id']}"
            return self._mandar_email(u, emp, para, f"NFS-e nº {numero}", pub["valor"], pub["tomador"], n["producao"],
                                      [(nome + ".pdf", danfse(n["nfse_xml"], self.env), "application/pdf"),
                                       (nome + ".xml", n["nfse_xml"].encode(), "application/xml")])
        if resto and resto[0] == "nfe":
            return self._nfe(m, u, eid, resto[1:], corpo)
        if resto and resto[0] == "nfce":
            return self._nfe(m, u, eid, resto[1:], corpo, nfce=True)
        if resto and resto[0] == "mdfe":
            return self._mdfe(m, u, eid, resto[1:], corpo)
        raise Erro(404, "rota_inexistente", "rota da empresa não existe")

    def _situacao(self, u: dict, eid: str) -> dict:
        """O que falta para cada tipo de nota desta empresa, com a rota que completa. Para integração por API
        conferir antes de emitir (e o painel mostrar a mesma coisa)."""
        from emissor_nfe import CAMPOS_OBRIGATORIOS
        emp = self.c.empresa(u["id"], eid)
        base = f"/conta/empresas/{eid}"
        c = emp.get("certificado")
        vencido = bool(c) and str(c.get("valido_ate") or "") < dt.date.today().isoformat()
        cert = bool(c) and not vencido
        sem_cert = [] if cert else ["certificado_vencido" if vencido else "certificado"]
        r = {"empresa_id": eid, "certificado": cert,
             "nfse": {"pronto": cert, "faltando": sem_cert,
                      "completar": None if cert else {"metodo": "POST", "rota": f"{base}/certificado"}}}
        if emp["regime"] not in ("simples", "mei", "normal"):
            r["nfe"] = r["nfce"] = {"pronto": False, "faltando": ["regime"], "completar": None}
            return r
        cad = self.emissor_nfe.cadastro(u["id"], eid)
        falta_nfe = sem_cert + ([k for k in CAMPOS_OBRIGATORIOS if not str(cad.get(k) or "").strip()] if not cad["pronto"] else [])
        r["nfe"] = {"pronto": not falta_nfe, "faltando": falta_nfe,
                    "completar": None if not falta_nfe else {"metodo": "PUT", "rota": f"{base}/nfe/cadastro"}}
        cadc = self.emissor_nfce.cadastro(u["id"], eid)
        falta_csc = [f"{k}_{amb}" for amb in cadc.get("csc_faltando") or [] for k in ("csc_id", "csc")]
        falta_nfce = falta_nfe + falta_csc
        r["nfce"] = {"pronto": not falta_nfce, "faltando": falta_nfce,
                     "completar": None if not falta_nfce else {"metodo": "PUT", "rota": f"{base}/{'nfe' if falta_nfe else 'nfce'}/cadastro"}}
        return r

    def _email_ligado(self) -> None:
        if not email_nota.configurado(self.env):
            raise Erro(503, "email_desligado", "o envio de e-mail não está configurado neste servidor")

    def _mandar_email(self, u: dict, emp: dict, para: str, titulo: str, valor, cliente: str, producao,
                      anexos: list[tuple[str, bytes, str]]) -> Resultado:
        """Manda a nota (PDF e XML) para o cliente. Remetente: nome da empresa com o endereço do sistema; resposta
        vai para o e-mail de quem emitiu."""
        self._email_ligado()
        if not para:
            raise Erro(422, "email_faltando", "informe o e-mail do cliente")
        para = email_nota.validar(para)
        if not self.limite_email.aceita(u["id"]):
            raise Erro(429, "muitos_emails", "muitos e-mails nesta hora; espere um pouco")
        try:
            valor_txt = f"R$ {float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        except (TypeError, ValueError):
            valor_txt = ""
        teste = "" if producao else " (TESTE, sem valor fiscal)"
        assunto = f"{titulo}{teste} · {emp['razao']}"
        texto = (f"Olá{', ' + cliente if cliente else ''},\n\n"
                 f"Segue a {titulo}{teste} emitida por {emp['razao']} (CNPJ {emp['cnpj']})"
                 f"{', no valor de ' + valor_txt if valor_txt else ''}.\n\n"
                 "O PDF e o XML estão em anexo. Para falar com a empresa, é só responder este e-mail.\n\n"
                 "Enviado pela Nota Aberta · notaaberta.com.br\n")
        msg = email_nota.montar(de=email_nota.remetente(self.env, emp["razao"]), para=para, responder_para=u.get("email", ""),
                                assunto=assunto, texto=texto, anexos=anexos)
        email_nota.enviar(self.env, msg)
        return Resultado(200, {"enviado": True, "para": para})

    def _mdfe(self, m: str, u: dict, eid: str, resto: list[str], corpo: bytes) -> Resultado:
        """MDF-e (manifesto de carga): /conta/empresas/<eid>/mdfe[/<id>/encerrar|cancelar|consultar|xml|pdf]."""
        e = self.emissor_mdfe
        if resto == [] and m == "GET":
            return Resultado(200, {"manifestos": e.lista(u["id"], eid)})
        if resto == [] and m == "POST":
            r = e.emitir(u["id"], eid, self._json(corpo), mestra=self._mestra())
            return Resultado(201 if r["status"] == "autorizado" else 202, r)
        if len(resto) == 2 and resto[1] in ("encerrar", "cancelar", "consultar") and m == "POST":
            d = self._json(corpo)
            if resto[1] == "encerrar":
                r = e.encerrar(u["id"], eid, resto[0], uf=str(d.get("uf") or ""),
                               municipio_ibge=str(d.get("municipio_ibge") or ""), mestra=self._mestra())
            elif resto[1] == "cancelar":
                r = e.cancelar(u["id"], eid, resto[0], justificativa=str(d.get("motivo", "")), mestra=self._mestra())
            else:
                r = e.consultar(u["id"], eid, resto[0], mestra=self._mestra())
            return Resultado(200, r)
        if len(resto) == 2 and resto[1] in ("xml", "pdf") and m == "GET":
            chave, xml = e.xml(u["id"], eid, resto[0])
            if resto[1] == "xml":
                return Resultado(200, bruto=xml.encode(), tipo="application/xml", arquivo=f"{chave}-mdfe.xml")
            return Resultado(200, bruto=damdfe(xml), tipo="application/pdf", arquivo=f"{chave}-damdfe.pdf")
        raise Erro(404, "rota_inexistente", "rota do MDF-e não existe")

    def _nfe(self, m: str, u: dict, eid: str, resto: list[str], corpo: bytes, *, nfce: bool = False) -> Resultado:
        """NF-e de produto: /conta/empresas/<eid>/nfe[/cadastro | /<nota>/xml | /<nota>/pdf]. A NFC-e (modelo 65)
        tem as mesmas rotas em /conta/empresas/<eid>/nfce, sem carta de correção."""
        e = self.emissor_nfce if nfce else self.emissor_nfe
        if resto == ["cadastro"] and m == "GET":
            return Resultado(200, e.cadastro(u["id"], eid))
        if resto == ["cadastro"] and m == "PUT":
            if nfce:
                d = self._json(corpo)
                csc = any(str(d.get(k) or "").strip() for k in ("csc_teste", "csc_producao"))
                return Resultado(200, e.salvar_cadastro(u["id"], eid, d, mestra=self._mestra() if csc else None))
            return Resultado(200, e.salvar_cadastro(u["id"], eid, self._json(corpo)))
        if resto == [] and m == "GET":
            return Resultado(200, {"notas": e.notas(u["id"], eid)})
        if resto == [] and m == "POST":
            plano = self.planos.do_email(u["email"])
            pedido = self._json(corpo)
            nota = e.emitir(u["id"], eid, pedido, limite_mes=plano["notas_mes"], mestra=self._mestra())
            if nota["status"] == "emitida":
                self.clientes.da_nota(u["id"], pedido.get("destinatario"))
            return Resultado(201 if nota["status"] == "emitida" else 202, nota)
        if resto == ["inutilizar"] and m == "POST":
            r = e.inutilizar(u["id"], eid, self._json(corpo), mestra=self._mestra())
            return Resultado(200 if r["status"] == "registrada" else 202, r)
        if resto == ["inutilizacoes"] and m == "GET":
            return Resultado(200, {"inutilizacoes": e.inutilizacoes(u["id"], eid), "numeros_pulados": e.lacunas(u["id"], eid)})
        if len(resto) == 3 and resto[0] == "inutilizacoes" and resto[2] == "xml" and m == "GET":
            i, xml = e.inut_xml(u["id"], eid, resto[1])
            return Resultado(200, bruto=xml.encode(), tipo="application/xml",
                             arquivo=f"inut-serie{i['serie']}-{i['inicio']}-{i['fim']}.xml")
        if len(resto) == 2 and resto[1] in ("cancelar", "carta-correcao") and m == "POST":
            d = self._json(corpo)
            if resto[1] == "cancelar":
                r = e.cancelar(u["id"], eid, resto[0], motivo=str(d.get("motivo", "")), mestra=self._mestra())
            else:
                r = e.corrigir(u["id"], eid, resto[0], correcao=str(d.get("correcao", "")), mestra=self._mestra())
            feito = (r["evento"] or {}).get("status") == "registrado" or (resto[1] == "cancelar" and r["nota"]["status"] == "cancelada")
            return Resultado(200 if feito else 202, r)
        if len(resto) == 2 and resto[1] == "eventos" and m == "GET":
            return Resultado(200, {"eventos": e.eventos(u["id"], eid, resto[0])})
        if len(resto) == 4 and resto[1] == "eventos" and resto[3] in ("xml", "pdf") and m == "GET":
            nota, ev, xml = e.evento_xml(u["id"], eid, resto[0], resto[2])
            nome = f"{nota['chave']}-{'canc' if ev['tipo'] == '110111' else 'cce' + str(ev['sequencia'])}"
            if resto[3] == "xml":
                return Resultado(200, bruto=xml.encode(), tipo="application/xml", arquivo=nome + ".xml")
            if ev["tipo"] != "110110":
                raise Erro(404, "sem_pdf", "só a carta de correção tem PDF (DACCE); o cancelamento é só o XML")
            return Resultado(200, bruto=dacce(xml, e.emitente_impressao(u["id"], eid)), tipo="application/pdf",
                             arquivo=nome + ".pdf")
        if len(resto) == 2 and resto[1] == "email" and m == "POST":
            self._email_ligado()
            emp = self.c.empresa(u["id"], eid)
            chave, xml = e.xml(u["id"], eid, resto[0])
            n = e.publica(e.nota_por_id(resto[0]))
            if n["status"] != "emitida":
                raise Erro(404, "nota_nao_emitida", "só nota emitida vai por e-mail")
            para = str(self._json(corpo).get("para") or (n["pedido"].get("destinatario") or {}).get("email") or "")
            tipo = "nfce" if nfce else "nfe"
            pdf = danfce(xml) if nfce else danfe(xml)
            return self._mandar_email(u, emp, para, f"{'NFC-e' if nfce else 'NF-e'} nº {n['numero']}", n["valor"],
                                      n["destinatario"], n["producao"],
                                      [(f"{chave}-{tipo}.pdf", pdf, "application/pdf"), (f"{chave}-{tipo}.xml", xml.encode(), "application/xml")])
        if len(resto) == 2 and resto[1] in ("xml", "pdf") and m == "GET":
            chave, xml = e.xml(u["id"], eid, resto[0])
            if resto[1] == "xml":
                return Resultado(200, bruto=xml.encode(), tipo="application/xml",
                                 arquivo=f"{chave}-{'nfce' if nfce else 'nfe'}.xml")
            if nfce:
                return Resultado(200, bruto=danfce(xml), tipo="application/pdf", arquivo=f"{chave}-danfce.pdf")
            return Resultado(200, bruto=danfe(xml), tipo="application/pdf", arquivo=f"{chave}-danfe.pdf")
        raise Erro(404, "rota_inexistente", "rota da NF-e não existe")
