"""Contas, empresas, certificado guardado e uso do mês (SQLite, só biblioteca padrão + o cofre).

Regras que o banco impõe sozinho (e os testes cobram):
  - uma pessoa entra só com e-mail VERIFICADO pelo Google (quem decide isso é o oauth.py);
  - uma empresa (CNPJ) pertence a uma conta só; outra pessoa não "adota" o CNPJ de alguém;
  - certificado só entra depois de conferido (certificado.ler) e só cifrado (cofre.guardar);
  - apagar o certificado apaga as três colunas cifradas: a inversa é real, não um "desativado".
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import certificado
import cofre

ESQUEMA = """
create table if not exists usuarios (
  id text primary key, google_sub text unique not null, email text not null, nome text not null default '',
  criado text not null);
create table if not exists empresas (
  id text primary key, usuario_id text not null references usuarios(id), cnpj text unique not null,
  razao text not null, municipio_ibge integer not null, regime text not null default 'simples',
  criado text not null, inscricao_municipal text not null default '', regime_especial text not null default '0');
create table if not exists certificados (
  empresa_id text primary key references empresas(id) on delete cascade,
  chave_embrulhada blob not null, pfx_cifrado blob not null, senha_cifrada blob not null,
  titular text not null, valido_ate text not null, guardado text not null);
create table if not exists chaves (
  hash text primary key, usuario_id text not null references usuarios(id) on delete cascade, nome text not null,
  prefixo text not null, criada text not null);
create table if not exists senhas (
  usuario_id text primary key references usuarios(id) on delete cascade, email text unique not null, hash text not null,
  falhas integer not null default 0, travado_ate real not null default 0, criado text not null);
create table if not exists admins (
  usuario text primary key, hash text not null, falhas integer not null default 0, travado_ate real not null default 0,
  criado text not null, ultimo_acesso text not null default '');
create table if not exists uso_api (
  dia text not null, usuario_id text not null, chave text not null, empresa_id text not null, rota text not null,
  chamadas integer not null default 0, erros integer not null default 0, ultimo text not null,
  primary key (dia, usuario_id, chave, empresa_id, rota));
create index if not exists uso_api_usuario on uso_api (usuario_id, dia);
create table if not exists uso (
  empresa_id text not null references empresas(id) on delete cascade, mes text not null, notas integer not null default 0,
  primary key (empresa_id, mes));
"""
# Colunas que nasceram depois do banco de produção: `create table if not exists` não as acrescenta num banco que já
# existe, então cada uma entra por `alter table` na abertura, só se faltar (idempotente, sem perder linha).
COLUNAS_NOVAS = {"empresas": [("inscricao_municipal", "text not null default ''"),
                              ("regime_especial", "text not null default '0'")],
                 # Chave por loja: com empresa_id ela só enxerga aquela empresa (SaaS que dá uma chave a cada cliente).
                 "chaves": [("empresa_id", "text references empresas(id) on delete cascade"),
                            ("ultimo_uso", "text not null default ''")],
                 # Suspensão pelo admin: chave e sessão param de valer, nada é apagado.
                 "usuarios": [("bloqueado", "integer not null default 0")],
                 # Senha temporária (cadastro ou nova senha pelo admin): o painel exige a troca antes de tudo.
                 "senhas": [("trocar", "integer not null default 0")]}
# TSRegEspTrib do XSD 1.01 da NFS-e nacional (nfelib 3.3.0, nfse/schemas/v1_0/tiposSimples_v1.01.xsd).
REGIMES_ESPECIAIS = {"0": "Nenhum", "1": "Ato Cooperado (Cooperativa)", "2": "Estimativa", "3": "Microempresa Municipal",
                     "4": "Notário ou Registrador", "5": "Profissional Autônomo", "6": "Sociedade de Profissionais",
                     "9": "Outros"}
SESSAO_SEGUNDOS = 14 * 24 * 3600
ADMIN_SESSAO_SEGUNDOS = 12 * 3600
TENTATIVAS = 5  # erros seguidos de senha antes de travar
TRAVA_SEGUNDOS = 15 * 60
SENHA_MIN, SENHA_MAX = 10, 200
_EMAIL = re.compile(r"[^@\s]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}")
_ADMIN = re.compile(r"[a-z0-9][a-z0-9._-]{2,31}")


def hash_senha(senha: str, sal: bytes | None = None) -> str:
    """scrypt da biblioteca padrão (n=2^14, r=8, p=1): lento de propósito para quem roubar o banco."""
    sal = sal or secrets.token_bytes(16)
    h = hashlib.scrypt(senha.encode(), salt=sal, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(sal).decode() + "$" + base64.b64encode(h).decode()


def confere_senha(senha: str, guardado: str) -> bool:
    try:
        _, n, r, p, sal, h = guardado.split("$")
        calc = hashlib.scrypt(senha.encode(), salt=base64.b64decode(sal), n=int(n), r=int(r), p=int(p), dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(calc, base64.b64decode(h))


_HASH_FALSO = hash_senha("senha-que-ninguem-tem")  # e-mail inexistente custa o mesmo tempo que senha errada


def validar_senha(senha: str) -> str:
    if not isinstance(senha, str) or not (SENHA_MIN <= len(senha) <= SENHA_MAX):
        raise Erro(422, "senha_fraca", f"a senha precisa ter de {SENHA_MIN} a {SENHA_MAX} caracteres")
    if len(set(senha)) < 4:
        raise Erro(422, "senha_fraca", "a senha repete caracteres demais")
    return senha


class Erro(Exception):
    def __init__(self, status: int, codigo: str, mensagem: str, detalhes: dict | None = None):
        super().__init__(mensagem)
        self.status, self.codigo, self.mensagem = status, codigo, mensagem
        # Campos a mais no corpo do erro, para quem integra por API (ex.: o que falta e qual rota completa).
        self.detalhes = detalhes or {}


def _agora() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def mes_atual() -> str:
    """A cota vira à meia-noite de Brasília, não à do servidor (que roda em UTC)."""
    return dt.datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m")


def _inscricao_municipal(valor: object) -> str:
    """IM do prestador (TSInscMun: 1 a 15 caracteres). Pontuação de máscara sai; o resto tem de ser letra ou dígito."""
    im = re.sub(r"[.\-/\s]", "", str(valor or ""))
    if im and not re.fullmatch(r"[A-Za-z0-9]{1,15}", im):
        raise Erro(422, "inscricao_municipal_invalida", "inscrição municipal tem de 1 a 15 letras ou dígitos")
    return im


def _regime_especial(valor: object) -> str:
    v = str(valor if valor is not None else "0").strip() or "0"
    if v not in REGIMES_ESPECIAIS:
        raise Erro(422, "regime_especial_invalido",
                   "regime especial é " + ", ".join(f"{k} ({n})" for k, n in REGIMES_ESPECIAIS.items()))
    return v


def _id(prefixo: str) -> str:
    return f"{prefixo}_{secrets.token_urlsafe(12)}"


class Contas:
    def __init__(self, caminho: str | Path, segredo_sessao: bytes):
        if len(segredo_sessao) < 32:
            raise ValueError("segredo de sessão com menos de 32 bytes")
        self.segredo = segredo_sessao
        self.trava = threading.Lock()
        self.bd = sqlite3.connect(str(caminho), check_same_thread=False, isolation_level=None)
        self.bd.row_factory = sqlite3.Row
        self.bd.execute("pragma foreign_keys = on")
        self.bd.execute("pragma journal_mode = wal")
        self.bd.executescript(ESQUEMA)
        self._migrar()
        # Gancho de eventos: os emissores chamam quando a nota muda de status; webhooks.Webhooks se pendura aqui.
        self.notificar = lambda usuario_id, evento, dados: None

    def _migrar(self) -> None:
        for tabela, colunas in COLUNAS_NOVAS.items():
            tem = {r["name"] for r in self.bd.execute(f"pragma table_info({tabela})")}
            for nome, tipo in colunas:
                if nome not in tem:
                    self.bd.execute(f"alter table {tabela} add column {nome} {tipo}")

    # ------------------------------------------------------------------ sessão

    def emitir_sessao(self, usuario_id: str, agora: float | None = None) -> str:
        corpo = base64.urlsafe_b64encode(json.dumps({"u": usuario_id, "e": int((agora or time.time()) + SESSAO_SEGUNDOS)}).encode()).decode()
        assinatura = hmac.new(self.segredo, corpo.encode(), hashlib.sha256).hexdigest()
        return f"{corpo}.{assinatura}"

    def usuario_da_sessao(self, token: str, agora: float | None = None) -> dict | None:
        corpo, _, assinatura = (token or "").rpartition(".")
        esperado = hmac.new(self.segredo, corpo.encode(), hashlib.sha256).hexdigest()
        if not corpo or not hmac.compare_digest(assinatura, esperado):
            return None
        try:
            dados = json.loads(base64.urlsafe_b64decode(corpo))
        except ValueError:
            return None
        if dados.get("e", 0) < (agora or time.time()):
            return None
        return self.usuario(dados.get("u", ""))

    # ---------------------------------------------------------------- usuários

    def entrar_google(self, ident: dict) -> dict:
        if not ident.get("verificado") or not ident.get("email") or not ident.get("sub"):
            raise Erro(403, "email_nao_verificado", "a conta Google precisa ter o e-mail verificado")
        with self.trava:
            linha = self.bd.execute("select * from usuarios where google_sub = ?", (ident["sub"],)).fetchone()
            if linha:
                self.bd.execute("update usuarios set email = ?, nome = ? where id = ?", (ident["email"], ident.get("nome", ""), linha["id"]))
                return self.usuario(linha["id"])
            uid = _id("usu")
            self.bd.execute("insert into usuarios (id, google_sub, email, nome, criado) values (?, ?, ?, ?, ?)",
                            (uid, ident["sub"], ident["email"], ident.get("nome", ""), _agora()))
            return self.usuario(uid)

    def usuario(self, uid: str) -> dict | None:
        linha = self.bd.execute("select u.id, u.email, u.nome, u.criado, u.bloqueado, u.google_sub, coalesce(s.trocar, 0) "
                                "trocar_senha from usuarios u left join senhas s on s.usuario_id = u.id where u.id = ?",
                                (uid,)).fetchone()
        if not linha:
            return None
        u = dict(linha)
        u["bloqueado"], u["trocar_senha"] = bool(u["bloqueado"]), bool(u["trocar_senha"])
        u["via"] = "senha" if u.pop("google_sub").startswith("senha:") else "google"
        return u

    # ------------------------------------------------------------ e-mail e senha

    def cadastrar_com_senha(self, email: str, senha: str, nome: str = "") -> dict:
        """Conta com e-mail e senha. O e-mail ainda não é confirmado por mensagem (não há SMTP configurado); por isso
        ele nunca se junta a uma conta Google do mesmo endereço (evita sequestro de conta por pré-cadastro)."""
        email = (email or "").strip().lower()
        if not _EMAIL.fullmatch(email):
            raise Erro(422, "email_invalido", "informe um e-mail válido")
        validar_senha(senha)
        with self.trava:
            if self.bd.execute("select 1 from senhas where email = ?", (email,)).fetchone():
                raise Erro(409, "email_ja_cadastrado", "já existe conta com esse e-mail; entre com a sua senha")
            uid = _id("usu")
            self.bd.execute("insert into usuarios (id, google_sub, email, nome, criado) values (?, ?, ?, ?, ?)",
                            (uid, "senha:" + uid, email, (nome or "").strip()[:80], _agora()))
            self.bd.execute("insert into senhas (usuario_id, email, hash, criado) values (?, ?, ?, ?)",
                            (uid, email, hash_senha(senha), _agora()))
        return self.usuario(uid)

    def _conferir_com_trava(self, tabela: str, chave: str, valor: str, senha: str, agora: float) -> bool:
        linha = self.bd.execute(f"select hash, falhas, travado_ate from {tabela} where {chave} = ?", (valor,)).fetchone()
        if linha and linha["travado_ate"] > agora:
            raise Erro(429, "conta_travada", "muitas tentativas erradas; espere 15 minutos")
        ok = confere_senha(senha or "", linha["hash"] if linha else _HASH_FALSO) and bool(linha)
        if linha:
            with self.trava:
                if ok:
                    self.bd.execute(f"update {tabela} set falhas = 0, travado_ate = 0 where {chave} = ?", (valor,))
                else:
                    falhas = linha["falhas"] + 1
                    trava = agora + TRAVA_SEGUNDOS if falhas >= TENTATIVAS else 0
                    self.bd.execute(f"update {tabela} set falhas = ?, travado_ate = ? where {chave} = ?",
                                    (0 if trava else falhas, trava, valor))
        return ok

    def entrar_com_senha(self, email: str, senha: str, agora: float | None = None) -> dict:
        email = (email or "").strip().lower()
        if not self._conferir_com_trava("senhas", "email", email, senha, agora or time.time()):
            raise Erro(401, "login_invalido", "e-mail ou senha incorretos")
        uid = self.bd.execute("select usuario_id from senhas where email = ?", (email,)).fetchone()["usuario_id"]
        u = self.usuario(uid)
        if u["bloqueado"]:
            raise Erro(403, "conta_suspensa", "esta conta está suspensa; fale com o suporte")
        return u

    def trocar_senha(self, usuario_id: str, atual: str, nova: str) -> None:
        linha = self.bd.execute("select email from senhas where usuario_id = ?", (usuario_id,)).fetchone()
        if not linha:
            raise Erro(409, "conta_google", "esta conta entra com o Google e não tem senha")
        if not self._conferir_com_trava("senhas", "usuario_id", usuario_id, atual, time.time()):
            raise Erro(401, "login_invalido", "senha atual incorreta")
        validar_senha(nova)
        if hmac.compare_digest(nova, atual):
            raise Erro(422, "senha_repetida", "escolha uma senha diferente da atual")
        with self.trava:
            self.bd.execute("update senhas set hash = ?, trocar = 0 where usuario_id = ?", (hash_senha(nova), usuario_id))

    # ------------------------------------------------- cadastro e senha pelo admin

    @staticmethod
    def _senha_temporaria() -> str:
        """16 caracteres sem os que se confundem ao ditar (0/O, 1/l/I): o admin repassa ao cliente."""
        alfabeto = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        while True:
            s = "".join(secrets.choice(alfabeto) for _ in range(16))
            if len(set(s)) >= 8:
                return s

    def conferir_empresa(self, cnpj: str, razao: str, municipio_ibge, regime: str) -> None:
        """As mesmas regras de cadastrar_empresa, sem gravar: o admin cria conta + empresa sem sobrar conta pela metade."""
        cnpj = certificado.so_digitos(cnpj)
        if len(cnpj) != 14:
            raise Erro(422, "cnpj_invalido", "CNPJ precisa ter 14 dígitos")
        if not (razao or "").strip():
            raise Erro(422, "razao_vazia", "informe a razão social")
        try:
            ok = 1_000_000 <= int(municipio_ibge) <= 9_999_999
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise Erro(422, "municipio_invalido", "código IBGE do município tem 7 dígitos")
        if regime not in ("simples", "mei", "normal"):
            raise Erro(422, "regime_invalido", "regime é simples, mei ou normal")
        if self.bd.execute("select 1 from empresas where cnpj = ?", (cnpj,)).fetchone():
            raise Erro(409, "cnpj_de_outra_conta", "esse CNPJ já está cadastrado em uma conta")

    def cadastrar_pelo_admin(self, email: str, nome: str) -> tuple[dict, str]:
        """Conta com senha temporária (mostrada uma vez ao admin) que o cliente troca no primeiro acesso."""
        temporaria = self._senha_temporaria()
        u = self.cadastrar_com_senha(email, temporaria, nome)
        with self.trava:
            self.bd.execute("update senhas set trocar = 1 where usuario_id = ?", (u["id"],))
        return self.usuario(u["id"]), temporaria

    def nova_senha_pelo_admin(self, usuario_id: str) -> str:
        """Cliente esqueceu a senha (não há envio de e-mail): senha temporária nova, destrava, exige troca."""
        if not self.bd.execute("select 1 from senhas where usuario_id = ?", (usuario_id,)).fetchone():
            raise Erro(409, "conta_google", "esta conta entra com o Google e não tem senha")
        temporaria = self._senha_temporaria()
        with self.trava:
            self.bd.execute("update senhas set hash = ?, trocar = 1, falhas = 0, travado_ate = 0 where usuario_id = ?",
                            (hash_senha(temporaria), usuario_id))
        return temporaria

    def apagar_conta(self, usuario_id: str) -> None:
        """Só para desfazer o cadastro do admin que falhou no meio (a conta acabou de nascer, vazia)."""
        with self.trava:
            self.bd.execute("delete from usuarios where id = ?", (usuario_id,))

    def suspender(self, usuario_id: str, bloqueado: bool) -> dict:
        if not self.usuario(usuario_id):
            raise Erro(404, "conta_nao_encontrada", "conta não encontrada")
        with self.trava:
            self.bd.execute("update usuarios set bloqueado = ? where id = ?", (int(bool(bloqueado)), usuario_id))
        return self.usuario(usuario_id)

    # ---------------------------------------------------------------- admins

    def salvar_admin(self, usuario: str, senha: str) -> None:
        """Cria ou troca a senha de um admin (só pelo admin.py, na VPS)."""
        usuario = (usuario or "").strip().lower()
        if not _ADMIN.fullmatch(usuario):
            raise Erro(422, "admin_invalido", "usuário de 3 a 32 letras minúsculas, dígitos, ponto, hífen ou _")
        validar_senha(senha)
        with self.trava:
            self.bd.execute("insert into admins (usuario, hash, criado) values (?, ?, ?) on conflict(usuario) do update "
                            "set hash = excluded.hash, falhas = 0, travado_ate = 0", (usuario, hash_senha(senha), _agora()))

    def remover_admin(self, usuario: str) -> bool:
        with self.trava:
            return self.bd.execute("delete from admins where usuario = ?", ((usuario or "").lower(),)).rowcount == 1

    def admins(self) -> list[dict]:
        return [dict(r) for r in self.bd.execute("select usuario, criado, ultimo_acesso from admins order by usuario")]

    def entrar_admin(self, usuario: str, senha: str, agora: float | None = None) -> str:
        usuario = (usuario or "").strip().lower()
        if not self._conferir_com_trava("admins", "usuario", usuario, senha, agora or time.time()):
            raise Erro(401, "login_invalido", "usuário ou senha incorretos")
        with self.trava:
            self.bd.execute("update admins set ultimo_acesso = ? where usuario = ?", (_agora(), usuario))
        return self._assinar({"a": usuario, "e": int((agora or time.time()) + ADMIN_SESSAO_SEGUNDOS)}, b"admin")

    def admin_da_sessao(self, token: str, agora: float | None = None) -> str | None:
        dados = self._abrir(token, b"admin", agora)
        if not dados or not self.bd.execute("select 1 from admins where usuario = ?", (dados.get("a", ""),)).fetchone():
            return None
        return dados["a"]

    def _assinar(self, dados: dict, contexto: bytes) -> str:
        corpo = base64.urlsafe_b64encode(json.dumps(dados).encode()).decode()
        return corpo + "." + hmac.new(self.segredo + contexto, corpo.encode(), hashlib.sha256).hexdigest()

    def _abrir(self, token: str, contexto: bytes, agora: float | None) -> dict | None:
        corpo, _, assinatura = (token or "").rpartition(".")
        if not corpo or not hmac.compare_digest(assinatura,
                                                hmac.new(self.segredo + contexto, corpo.encode(), hashlib.sha256).hexdigest()):
            return None
        try:
            dados = json.loads(base64.urlsafe_b64decode(corpo))
        except ValueError:
            return None
        return dados if isinstance(dados, dict) and dados.get("e", 0) >= (agora or time.time()) else None

    # ------------------------------------------------------------ uso da API

    def registrar_uso(self, usuario_id: str, chave: str, empresa_id: str, rota: str, ok: bool) -> None:
        dia, agora = mes_atual() + dt.datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("-%d"), _agora()
        with self.trava:
            self.bd.execute("insert into uso_api values (?, ?, ?, ?, ?, 1, ?, ?) on conflict (dia, usuario_id, chave, "
                            "empresa_id, rota) do update set chamadas = chamadas + 1, erros = erros + excluded.erros, "
                            "ultimo = excluded.ultimo", (dia, usuario_id, chave, empresa_id or "", rota, int(not ok), agora))
            if chave not in ("painel", ""):
                self.bd.execute("update chaves set ultimo_uso = ? where usuario_id = ? and prefixo = ?",
                                (agora, usuario_id, chave))

    # ------------------------------------------------------------ chaves de API

    def criar_chave(self, usuario_id: str, nome: str, empresa_id: str | None = None) -> str:
        """O valor aparece UMA vez; o banco guarda só o SHA-256 (vazar o banco não vaza a chave).

        Com `empresa_id`, a chave só vale para aquela empresa (ver `escopo` em usuario_da_chave)."""
        if empresa_id:
            self.empresa(usuario_id, empresa_id)  # 404 se não for desta conta
        token = "na_" + secrets.token_urlsafe(32)
        with self.trava:
            self.bd.execute("insert into chaves (hash, usuario_id, nome, prefixo, criada, empresa_id) values (?, ?, ?, ?, ?, ?)",
                            (hashlib.sha256(token.encode()).hexdigest(), usuario_id, (nome or "chave")[:60], token[:12], _agora(),
                             empresa_id or None))
        return token

    def usuario_da_chave(self, token: str) -> dict | None:
        """Usuário dono da chave, com `escopo` = empresa_id (chave de loja) ou None (chave da conta inteira)."""
        if not (token or "").startswith("na_"):
            return None
        linha = self.bd.execute("select usuario_id, empresa_id, prefixo from chaves where hash = ?",
                                (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if not linha:
            return None
        u = self.usuario(linha["usuario_id"])
        return u | {"escopo": linha["empresa_id"], "chave_prefixo": linha["prefixo"]} if u else None

    def chaves(self, usuario_id: str) -> list[dict]:
        return [dict(r) for r in self.bd.execute("select prefixo, nome, criada, empresa_id, ultimo_uso from chaves "
                                                 "where usuario_id = ? order by criada", (usuario_id,))]

    def dono_da_empresa(self, empresa_id: str) -> str | None:
        linha = self.bd.execute("select usuario_id from empresas where id = ?", (empresa_id,)).fetchone()
        return linha["usuario_id"] if linha else None

    def revogar_chave(self, usuario_id: str, prefixo: str) -> int:
        with self.trava:
            return self.bd.execute("delete from chaves where usuario_id = ? and prefixo = ?", (usuario_id, prefixo)).rowcount

    # ---------------------------------------------------------------- empresas

    def cadastrar_empresa(self, usuario_id: str, cnpj: str, razao: str, municipio_ibge: int, regime: str = "simples",
                          inscricao_municipal: str = "", regime_especial: str = "0") -> dict:
        cnpj = certificado.so_digitos(cnpj)
        if len(cnpj) != 14:
            raise Erro(422, "cnpj_invalido", "CNPJ precisa ter 14 dígitos")
        if not (razao or "").strip():
            raise Erro(422, "razao_vazia", "informe a razão social")
        if not (1_000_000 <= int(municipio_ibge) <= 9_999_999):
            raise Erro(422, "municipio_invalido", "código IBGE do município tem 7 dígitos")
        if regime not in ("simples", "mei", "normal"):
            raise Erro(422, "regime_invalido", "regime é simples, mei ou normal")
        im, esp = _inscricao_municipal(inscricao_municipal), _regime_especial(regime_especial)
        with self.trava:
            dono = self.bd.execute("select usuario_id from empresas where cnpj = ?", (cnpj,)).fetchone()
            if dono and dono["usuario_id"] != usuario_id:
                raise Erro(409, "cnpj_de_outra_conta", "esse CNPJ já está em outra conta; fale com o suporte se ele é seu")
            if dono:
                raise Erro(409, "cnpj_ja_cadastrado", "esse CNPJ já está na sua conta")
            eid = _id("emp")
            self.bd.execute("insert into empresas (id, usuario_id, cnpj, razao, municipio_ibge, regime, criado, "
                            "inscricao_municipal, regime_especial) values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (eid, usuario_id, cnpj, razao.strip(), int(municipio_ibge), regime, _agora(), im, esp))
        return self.empresa(usuario_id, eid)

    def editar_empresa(self, usuario_id: str, empresa_id: str, dados: dict) -> dict:
        """Só os campos da lista mudam (razão social, regime, inscrição municipal, regime especial); CNPJ e município
        ficam como cadastrados. O regime vale para as próximas notas: as já emitidas não mudam."""
        self.empresa(usuario_id, empresa_id)
        novos = {}
        if "regime" in dados:
            if dados["regime"] not in ("simples", "mei", "normal"):
                raise Erro(422, "regime_invalido", "regime é simples, mei ou normal")
            novos["regime"] = dados["regime"]
        if "razao" in dados:
            razao = str(dados["razao"] or "").strip()
            if not 2 <= len(razao) <= 150:
                raise Erro(422, "razao_invalida", "razão social de 2 a 150 caracteres")
            novos["razao"] = razao
        if "inscricao_municipal" in dados:
            novos["inscricao_municipal"] = _inscricao_municipal(dados["inscricao_municipal"])
        if "regime_especial" in dados:
            novos["regime_especial"] = _regime_especial(dados["regime_especial"])
        if novos:
            with self.trava:
                self.bd.execute(f"update empresas set {', '.join(k + ' = ?' for k in novos)} where id = ? and usuario_id = ?",
                                (*novos.values(), empresa_id, usuario_id))
        return self.empresa(usuario_id, empresa_id)

    def empresas(self, usuario_id: str) -> list[dict]:
        linhas = self.bd.execute("select id from empresas where usuario_id = ? order by criado", (usuario_id,)).fetchall()
        return [self.empresa(usuario_id, l["id"]) for l in linhas]

    def empresa(self, usuario_id: str, empresa_id: str) -> dict:
        """Só devolve empresa da própria conta: id de empresa de outra pessoa é 404, não 403 (não confirma que existe)."""
        e = self.bd.execute("select * from empresas where id = ? and usuario_id = ?", (empresa_id, usuario_id)).fetchone()
        if not e:
            raise Erro(404, "empresa_nao_encontrada", "empresa não encontrada")
        c = self.bd.execute("select titular, valido_ate, guardado from certificados where empresa_id = ?", (empresa_id,)).fetchone()
        mes = mes_atual()
        u = self.bd.execute("select notas from uso where empresa_id = ? and mes = ?", (empresa_id, mes)).fetchone()
        return {"id": e["id"], "cnpj": e["cnpj"], "razao": e["razao"], "municipio_ibge": e["municipio_ibge"], "regime": e["regime"],
                "inscricao_municipal": e["inscricao_municipal"], "regime_especial": e["regime_especial"],
                "certificado": dict(c) if c else None, "notas_no_mes": u["notas"] if u else 0}

    # ------------------------------------------------------------ certificado

    def guardar_certificado(self, usuario_id: str, empresa_id: str, pfx: bytes, senha: str, mestra: bytes) -> dict:
        emp = self.empresa(usuario_id, empresa_id)
        try:
            info = certificado.ler(pfx, senha, cnpj_esperado=emp["cnpj"])
        except certificado.CertificadoRecusado as e:
            raise Erro(422, "certificado_recusado", str(e)) from None
        colunas = cofre.guardar(empresa_id, pfx, senha, mestra)
        with self.trava:
            self.bd.execute("insert or replace into certificados values (?, ?, ?, ?, ?, ?, ?)",
                            (empresa_id, colunas["chave_embrulhada"], colunas["pfx_cifrado"], colunas["senha_cifrada"],
                             info["titular"], info["valido_ate"], _agora()))
        return {"titular": info["titular"], "valido_ate": info["valido_ate"], "dias_restantes": info["dias_restantes"]}

    def abrir_certificado(self, usuario_id: str, empresa_id: str, mestra: bytes) -> tuple[bytes, str]:
        self.empresa(usuario_id, empresa_id)
        r = self.bd.execute("select chave_embrulhada, pfx_cifrado, senha_cifrada from certificados where empresa_id = ?",
                            (empresa_id,)).fetchone()
        if not r:
            raise Erro(409, "sem_certificado", "suba o certificado A1 da empresa antes de emitir")
        return cofre.abrir(empresa_id, dict(r), mestra)

    def apagar_certificado(self, usuario_id: str, empresa_id: str) -> bool:
        self.empresa(usuario_id, empresa_id)
        with self.trava:
            return self.bd.execute("delete from certificados where empresa_id = ?", (empresa_id,)).rowcount == 1

    # -------------------------------------------------------------------- uso

    def consumir_nota(self, empresa_id: str, limite: int | None, mes: str | None = None) -> int:
        """Reserva uma nota da cota do mês de forma atômica; acima do limite recusa sem gastar."""
        mes = mes or mes_atual()
        with self.trava:
            self.bd.execute("insert or ignore into uso values (?, ?, 0)", (empresa_id, mes))
            if limite is None:  # plano sem teto de notas (null no planos.json): só conta o uso
                self.bd.execute("update uso set notas = notas + 1 where empresa_id = ? and mes = ?", (empresa_id, mes))
                return self.bd.execute("select notas from uso where empresa_id = ? and mes = ?", (empresa_id, mes)).fetchone()["notas"]
            cur = self.bd.execute("update uso set notas = notas + 1 where empresa_id = ? and mes = ? and notas < ?",
                                  (empresa_id, mes, limite))
            if cur.rowcount != 1:
                raise Erro(402, "cota_esgotada", f"a cota de {limite} notas do mês acabou; escolha um plano maior")
            return self.bd.execute("select notas from uso where empresa_id = ? and mes = ?", (empresa_id, mes)).fetchone()["notas"]

    def devolver_nota(self, empresa_id: str, mes: str | None = None) -> None:
        """Nota recusada pela Receita não conta na cota."""
        mes = mes or mes_atual()
        with self.trava:
            self.bd.execute("update uso set notas = max(notas - 1, 0) where empresa_id = ? and mes = ?", (empresa_id, mes))
