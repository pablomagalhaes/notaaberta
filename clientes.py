"""Clientes salvos da conta (tomadores da NFS-e e destinatários da NF-e), para não digitar tudo de novo.

Um por documento (CPF ou CNPJ) em cada conta. A nota emitida salva o cliente sozinha (o que veio na nota sobrescreve
o que estava guardado); o painel também edita e apaga.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from contas import Contas, Erro, _agora, _id

ESQUEMA = """
create table if not exists clientes (
  id text primary key, usuario_id text not null references usuarios(id) on delete cascade, documento text not null,
  nome text not null, email text not null default '', telefone text not null default '', ie text not null default '',
  cep text not null default '', municipio_ibge text not null default '', municipio text not null default '',
  uf text not null default '', logradouro text not null default '', numero text not null default '',
  complemento text not null default '', bairro text not null default '', criado text not null, atualizado text not null,
  unique (usuario_id, documento));
"""
CAMPOS = ("nome", "email", "telefone", "ie", "cep", "municipio_ibge", "municipio", "uf", "logradouro", "numero",
          "complemento", "bairro")
LIMITES = {"nome": 150, "email": 80, "telefone": 20, "ie": 14, "cep": 8, "municipio_ibge": 7, "municipio": 60, "uf": 2,
           "logradouro": 255, "numero": 60, "complemento": 156, "bairro": 60}
MAXIMO = 5000  # por conta


def _texto(valor: object, campo: str) -> str:
    t = re.sub(r"[\x00-\x1f]", " ", str(valor or "")).strip()
    if campo in ("cep", "municipio_ibge", "ie", "telefone"):
        t = re.sub(r"\D", "", t)
    if campo == "uf":
        t = t.upper()
    return t[:LIMITES[campo]]


class Clientes:
    def __init__(self, contas: Contas):
        self.c, self.bd = contas, contas.bd
        self.bd.executescript(ESQUEMA)

    def lista(self, usuario_id: str) -> list[dict]:
        return [dict(r) for r in self.bd.execute(
            "select id, documento, " + ", ".join(CAMPOS) + ", atualizado from clientes where usuario_id = ? "
            "order by nome collate nocase", (usuario_id,))]

    def salvar(self, usuario_id: str, dados: dict) -> dict:
        """Cria ou atualiza pelo documento. Campo vazio no pedido não apaga o que já estava guardado."""
        doc = re.sub(r"\D", "", str(dados.get("documento") or ""))
        if len(doc) not in (11, 14):
            raise Erro(422, "documento_invalido", "CPF (11 dígitos) ou CNPJ (14 dígitos) do cliente")
        novo = {k: _texto(dados.get(k), k) for k in CAMPOS}
        if not novo["nome"]:
            raise Erro(422, "nome_faltando", "nome ou razão social do cliente")
        agora = _agora()
        with self.c.trava:
            atual = self.bd.execute("select * from clientes where usuario_id = ? and documento = ?", (usuario_id, doc)).fetchone()
            if atual:
                campos = {k: v for k, v in novo.items() if v}
                self.bd.execute(f"update clientes set {', '.join(f'{k} = ?' for k in campos)}, atualizado = ? where id = ?",
                                (*campos.values(), agora, atual["id"]))
                cid = atual["id"]
            else:
                if self.bd.execute("select count(*) from clientes where usuario_id = ?", (usuario_id,)).fetchone()[0] >= MAXIMO:
                    raise Erro(422, "clientes_demais", f"limite de {MAXIMO} clientes salvos por conta")
                cid = _id("cli")
                self.bd.execute(f"insert into clientes (id, usuario_id, documento, {', '.join(CAMPOS)}, criado, atualizado) "
                                f"values (?, ?, ?, {', '.join('?' for _ in CAMPOS)}, ?, ?)",
                                (cid, usuario_id, doc, *novo.values(), agora, agora))
        return dict(self.bd.execute("select id, documento, " + ", ".join(CAMPOS) + ", atualizado from clientes where id = ?",
                                    (cid,)).fetchone())

    def apagar(self, usuario_id: str, cliente_id: str) -> bool:
        with self.c.trava:
            return self.bd.execute("delete from clientes where id = ? and usuario_id = ?", (cliente_id, usuario_id)).rowcount > 0

    def da_nota(self, usuario_id: str, pessoa: dict | None) -> None:
        """Depois da nota emitida: guarda o tomador/destinatário. Falha aqui nunca derruba a emissão."""
        if not isinstance(pessoa, dict) or not str(pessoa.get("documento") or "").strip() or not str(pessoa.get("nome") or "").strip():
            return
        try:
            self.salvar(usuario_id, pessoa)
        except Exception as e:  # noqa: BLE001
            print(f"salvar cliente da nota falhou: {type(e).__name__}: {e}", flush=True)


def _cnpj_valido(cnpj: str) -> bool:
    if len(cnpj) != 14 or len(set(cnpj)) == 1:
        return False
    def dv(base: str, pesos: list[int]) -> int:
        r = sum(int(d) * p for d, p in zip(base, pesos)) % 11
        return 0 if r < 2 else 11 - r
    p1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return dv(cnpj[:12], p1) == int(cnpj[12]) and dv(cnpj[:13], [6] + p1) == int(cnpj[13])


def consultar_cnpj(cnpj: str, *, buscar=None) -> dict:
    """Dados públicos do CNPJ (Receita, pela BrasilAPI) no formato do cliente: nome, e-mail, telefone e endereço."""
    doc = re.sub(r"\D", "", cnpj or "")
    if not _cnpj_valido(doc):
        raise Erro(422, "cnpj_invalido", "CNPJ inválido (confira os dígitos)")
    d = (buscar or _brasilapi)(doc)
    tipo, lgr = str(d.get("descricao_tipo_de_logradouro") or "").strip(), str(d.get("logradouro") or "").strip()
    logradouro = f"{tipo} {lgr}".strip() if tipo and not lgr.upper().startswith(tipo.upper()) else lgr
    ibge = str(d.get("codigo_municipio_ibge") or "")
    cep = re.sub(r"\D", "", str(d.get("cep") or ""))
    return {"documento": doc, "nome": str(d.get("razao_social") or "").strip(),
            "fantasia": str(d.get("nome_fantasia") or "").strip(),
            "situacao": str(d.get("descricao_situacao_cadastral") or "").strip(),
            "email": str(d.get("email") or "").strip().lower(),
            "telefone": re.sub(r"\D", "", str(d.get("ddd_telefone_1") or "")),
            "cep": cep.zfill(8) if cep else "", "municipio_ibge": ibge if re.fullmatch(r"\d{7}", ibge) else "",
            "municipio": str(d.get("municipio") or "").strip(), "uf": str(d.get("uf") or "").strip().upper(),
            "logradouro": logradouro, "numero": str(d.get("numero") or "").strip(),
            "complemento": str(d.get("complemento") or "").strip(), "bairro": str(d.get("bairro") or "").strip()}


def _brasilapi(cnpj: str) -> dict:
    req = urllib.request.Request(f"https://brasilapi.com.br/api/cnpj/v1/{cnpj}",
                                 headers={"Accept": "application/json", "User-Agent": "nota-aberta"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read(500_000))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise Erro(404, "cnpj_nao_encontrado", "CNPJ não encontrado na Receita") from None
        raise Erro(502, "cnpj_consulta_falhou", "a consulta de CNPJ não respondeu; preencha à mão") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise Erro(502, "cnpj_consulta_falhou", "a consulta de CNPJ não respondeu; preencha à mão") from None
