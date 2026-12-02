"""Webhooks: avisa o sistema do cliente quando uma nota é emitida, recusada, denegada ou cancelada.

Contrato (compatível com a Nota Aberta hospedada, para quem já integrou lá):
  - POST JSON `{"id": "evt_...", "evento": "nfse.emitida", "criado": "<ISO 8601>", "dados": {"empresa_id": ..., "nota": {...}}}`
  - cabeçalhos `X-Nota-Timestamp` (segundos Unix), `X-Nota-Assinatura: sha256=<hex>`, `X-Nota-Evento` e `X-Nota-Id`;
  - assinatura = HMAC-SHA256 do segredo sobre `timestamp + "." + corpo` (bytes exatos do corpo);
  - qualquer 2xx é entregue; senão tenta de novo após 30 s e 5 min (3 tentativas). Redirecionamento não é seguido.

Segurança:
  - a URL tem de ser `https://` e resolver só para IP público (sem loopback, rede privada, link-local, metadados de
    nuvem): o servidor não vira um proxy para a rede interna (SSRF). `NOTA_WEBHOOK_LOCAL=1` libera http e IP local,
    só para desenvolvimento;
  - o segredo aparece UMA vez (na criação) e fica cifrado no banco com a chave mestra do cofre;
  - as entregas ficam no banco: se o servidor reiniciar, as pendentes saem na volta.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import secrets
import socket
import ssl
import threading
import time
import urllib.parse

import cofre
from contas import Contas, Erro

EVENTOS = ("nfse.emitida", "nfse.recusada", "nfse.cancelada",
           "nfe.emitida", "nfe.recusada", "nfe.denegada", "nfe.cancelada", "nfe.carta_correcao", "nfe.inutilizada",
           "nfce.emitida", "nfce.recusada", "nfce.denegada", "nfce.cancelada", "nfce.inutilizada", "teste")
ESPERAS = (0, 30, 300)  # segundos antes de cada tentativa: na hora, +30 s, +5 min
TIMEOUT = 10.0
MAX_RESPOSTA = 2048

ESQUEMA = """
create table if not exists webhooks (
  usuario_id text primary key references usuarios(id) on delete cascade, url text not null,
  segredo_cifrado blob not null, chave_embrulhada blob not null, criado text not null);
create table if not exists webhook_entregas (
  id text primary key, usuario_id text not null references usuarios(id) on delete cascade,
  evento_id text not null, evento text not null, corpo text not null, tentativas integer not null default 0,
  proxima real, ok integer not null default 0, status_http integer not null default 0, resposta text not null default '',
  criado text not null, atualizado text not null);
create index if not exists webhook_pendentes on webhook_entregas (proxima) where proxima is not null;
"""


def _agora_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def assinar(segredo: str, timestamp: str, corpo: bytes) -> str:
    return "sha256=" + hmac.new(segredo.encode(), timestamp.encode() + b"." + corpo, hashlib.sha256).hexdigest()


def verificar(segredo: str, timestamp: str, corpo: bytes, assinatura: str, *, tolerancia: int = 300,
              agora: float | None = None) -> bool:
    """O que o sistema do cliente roda ao receber (exportado para testes e para quem usa Python)."""
    try:
        idade = abs((agora or time.time()) - int(timestamp))
    except ValueError:
        return False
    return idade <= tolerancia and hmac.compare_digest(assinar(segredo, timestamp, corpo), assinatura or "")


def _ip_publico(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_global and not a.is_multicast


def _local_liberado(env: dict) -> bool:
    return env.get("NOTA_WEBHOOK_LOCAL") == "1"


def validar_url(url: str, env: dict | None = None, resolver=socket.getaddrinfo) -> urllib.parse.SplitResult:
    env = env if env is not None else os.environ
    u = urllib.parse.urlsplit((url or "").strip())
    local = _local_liberado(env)
    if u.scheme != "https" and not (local and u.scheme == "http"):
        raise Erro(422, "webhook_url_invalida", "a URL do webhook precisa começar com https://")
    if not u.hostname or u.username or u.password or len(url) > 500:
        raise Erro(422, "webhook_url_invalida", "URL do webhook inválida")
    if not local:
        try:
            ips = {i[4][0] for i in resolver(u.hostname, u.port or 443, proto=socket.IPPROTO_TCP)}
        except (socket.gaierror, UnicodeError):
            raise Erro(422, "webhook_host_desconhecido", "o endereço do webhook não resolve no DNS") from None
        if not ips or not all(_ip_publico(ip) for ip in ips):
            raise Erro(422, "webhook_host_privado", "o webhook precisa apontar para um endereço público na internet")
    return u


class _ConexaoFixa(http.client.HTTPSConnection):
    """Conecta no IP já conferido (sem segunda consulta ao DNS, que poderia trocar para IP interno) mantendo o SNI e a
    verificação do certificado pelo nome do host."""

    def __init__(self, host: str, ip: str, porta: int, **kw):
        super().__init__(host, porta, **kw)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def enviar_http(url: str, corpo: bytes, cabecalhos: dict, env: dict | None = None) -> tuple[int, str]:
    """POST sem seguir redirecionamento. (status, começo da resposta); status 0 = sem resposta (rede, tempo, TLS)."""
    env = env if env is not None else os.environ
    try:
        u = validar_url(url, env)
    except Erro as e:
        return 0, e.mensagem
    porta = u.port or (443 if u.scheme == "https" else 80)
    caminho = (u.path or "/") + (f"?{u.query}" if u.query else "")
    try:
        if u.scheme == "http":
            con = http.client.HTTPConnection(u.hostname, porta, timeout=TIMEOUT)
        elif _local_liberado(env):
            con = http.client.HTTPSConnection(u.hostname, porta, timeout=TIMEOUT, context=ssl.create_default_context())
        else:
            ip = socket.getaddrinfo(u.hostname, porta, proto=socket.IPPROTO_TCP)[0][4][0]
            if not _ip_publico(ip):
                return 0, "endereço deixou de ser público"
            con = _ConexaoFixa(u.hostname, ip, porta, timeout=TIMEOUT, context=ssl.create_default_context())
        try:
            con.request("POST", caminho, body=corpo, headers=cabecalhos)
            r = con.getresponse()
            return r.status, r.read(MAX_RESPOSTA).decode("utf-8", "replace")
        finally:
            con.close()
    except (OSError, http.client.HTTPException, ssl.SSLError) as e:
        return 0, f"{type(e).__name__}: {e}"[:300]


class Webhooks:
    def __init__(self, contas: Contas, *, env: dict | None = None, enviar=None, relogio=time.time):
        self.c, self.env = contas, env if env is not None else os.environ
        self.enviar = enviar or (lambda url, corpo, cab: enviar_http(url, corpo, cab, self.env))
        self.relogio = relogio
        self.c.bd.executescript(ESQUEMA)
        self._acordar = threading.Event()
        self._parar = threading.Event()
        self._fio: threading.Thread | None = None
        contas.notificar = self.disparar  # os emissores chamam contas.notificar(...) quando o status muda

    # ------------------------------------------------------------ cadastro

    def configurar(self, usuario_id: str, url: str, mestra: bytes) -> dict:
        validar_url(url, self.env)
        segredo = "whsec_" + secrets.token_urlsafe(32)
        colunas = cofre.guardar_segredo(f"webhook:{usuario_id}", segredo, mestra)
        with self.c.trava:
            self.c.bd.execute("insert or replace into webhooks values (?, ?, ?, ?, ?)",
                              (usuario_id, url.strip(), colunas["cifrado"], colunas["chave_embrulhada"], _agora_iso()))
        return {"url": url.strip(), "segredo": segredo, "eventos": [e for e in EVENTOS if e != "teste"],
                "aviso": "guarde o segredo agora: ele não aparece de novo"}

    def ver(self, usuario_id: str, limite: int = 20) -> dict:
        w = self.c.bd.execute("select url, criado from webhooks where usuario_id = ?", (usuario_id,)).fetchone()
        entregas = [dict(r) for r in self.c.bd.execute(
            "select evento_id, evento, tentativas, ok, status_http, resposta, criado, atualizado, proxima is not null as pendente "
            "from webhook_entregas where usuario_id = ? order by criado desc, rowid desc limit ?", (usuario_id, limite))]
        for e in entregas:
            e["ok"], e["pendente"] = bool(e["ok"]), bool(e["pendente"])
        return {"webhook": dict(w) if w else None, "entregas": entregas}

    def apagar(self, usuario_id: str) -> bool:
        with self.c.trava:
            self.c.bd.execute("update webhook_entregas set proxima = null where usuario_id = ?", (usuario_id,))
            return self.c.bd.execute("delete from webhooks where usuario_id = ?", (usuario_id,)).rowcount == 1

    def _segredo(self, usuario_id: str, mestra: bytes) -> tuple[str, str] | None:
        w = self.c.bd.execute("select url, segredo_cifrado, chave_embrulhada from webhooks where usuario_id = ?",
                              (usuario_id,)).fetchone()
        if not w:
            return None
        segredo = cofre.abrir_segredo(f"webhook:{usuario_id}", {"chave_embrulhada": w["chave_embrulhada"],
                                                                 "cifrado": w["segredo_cifrado"]}, mestra)
        return w["url"], segredo

    # ------------------------------------------------------------- eventos

    def disparar(self, usuario_id: str, evento: str, dados: dict) -> str | None:
        """Enfileira (no banco) e acorda o entregador. Sem webhook cadastrado, não faz nada."""
        if evento not in EVENTOS:
            raise ValueError(f"evento desconhecido: {evento}")
        if not self.c.bd.execute("select 1 from webhooks where usuario_id = ?", (usuario_id,)).fetchone():
            return None
        evt = f"evt_{secrets.token_urlsafe(12)}"
        corpo = json.dumps({"id": evt, "evento": evento, "criado": _agora_iso(), "dados": dados},
                           ensure_ascii=False, separators=(",", ":"), default=str)
        with self.c.trava:
            self.c.bd.execute("insert into webhook_entregas (id, usuario_id, evento_id, evento, corpo, proxima, criado, atualizado) "
                              "values (?, ?, ?, ?, ?, ?, ?, ?)",
                              (f"ent_{secrets.token_urlsafe(10)}", usuario_id, evt, evento, corpo, self.relogio(),
                               _agora_iso(), _agora_iso()))
        self._acordar.set()
        return evt

    def testar(self, usuario_id: str, mestra: bytes) -> dict:
        """Entrega síncrona de um evento `teste` (uma tentativa só), para o painel dizer na hora se o 2xx veio."""
        if not self._segredo(usuario_id, mestra):
            raise Erro(404, "sem_webhook", "cadastre a URL do webhook primeiro")
        evt = self.disparar(usuario_id, "teste", {"mensagem": "teste de webhook"})
        linha = self.c.bd.execute("select id from webhook_entregas where evento_id = ?", (evt,)).fetchone()
        resultado = self._entregar(linha["id"], mestra, ultima=True)
        return {"evento_id": evt, **resultado}

    # ------------------------------------------------------------- entrega

    def _entregar(self, entrega_id: str, mestra: bytes, *, ultima: bool = False) -> dict:
        e = self.c.bd.execute("select * from webhook_entregas where id = ?", (entrega_id,)).fetchone()
        alvo = self._segredo(e["usuario_id"], mestra)
        if not alvo:  # webhook apagado no meio do caminho
            with self.c.trava:
                self.c.bd.execute("update webhook_entregas set proxima = null where id = ?", (entrega_id,))
            return {"ok": False, "status_http": 0, "resposta": "webhook apagado"}
        url, segredo = alvo
        corpo, ts = e["corpo"].encode(), str(int(self.relogio()))
        status, resposta = self.enviar(url, corpo, {
            "Content-Type": "application/json", "User-Agent": "nota-aberta-webhook/1",
            "X-Nota-Timestamp": ts, "X-Nota-Assinatura": assinar(segredo, ts, corpo),
            "X-Nota-Evento": e["evento"], "X-Nota-Id": e["evento_id"]})
        ok = 200 <= status < 300
        tentativas = e["tentativas"] + 1
        proxima = None if ok or ultima or tentativas >= len(ESPERAS) else self.relogio() + ESPERAS[tentativas]
        with self.c.trava:
            self.c.bd.execute("update webhook_entregas set tentativas = ?, ok = ?, status_http = ?, resposta = ?, proxima = ?, "
                              "atualizado = ? where id = ?",
                              (tentativas, int(ok), status, resposta[:500], proxima, _agora_iso(), entrega_id))
        return {"ok": ok, "status_http": status, "resposta": resposta[:500]}

    def processar_pendentes(self, mestra: bytes | None = None) -> int:
        """Entrega o que venceu. Devolve quantas tentativas fez (o laço e os testes usam)."""
        try:
            mestra = mestra or cofre.chave_mestra(self.env)
        except cofre.CofreIndisponivel:
            return 0
        vencidas = [r["id"] for r in self.c.bd.execute(
            "select id from webhook_entregas where proxima is not null and proxima <= ? order by proxima limit 50",
            (self.relogio(),))]
        for eid in vencidas:
            self._entregar(eid, mestra)
        return len(vencidas)

    def iniciar(self) -> None:
        if self._fio and self._fio.is_alive():
            return

        def laco():
            while not self._parar.is_set():
                try:
                    self.processar_pendentes()
                except Exception as e:  # o entregador nunca morre por causa de um evento
                    print(f"webhooks: {type(e).__name__}: {e}", flush=True)
                self._acordar.wait(2.0)
                self._acordar.clear()

        self._fio = threading.Thread(target=laco, name="webhooks", daemon=True)
        self._fio.start()

    def parar(self) -> None:
        self._parar.set()
        self._acordar.set()
