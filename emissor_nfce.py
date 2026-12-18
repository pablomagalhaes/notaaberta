"""NFC-e (modelo 65) por empresa: a mesma máquina da NF-e (`emissor_nfe.EmissorNfe`: ref sem nota dupla, XML gravado
antes do envio, consulta antes de reenviar, pulo de número 539, cancelamento e inutilização), com o que muda na NFC-e:

  - tabelas próprias (nfce_notas, nfce_numeracao...): a numeração é por modelo e série, como na SEFAZ;
  - o cadastro fiscal (IE e endereço) é o mesmo da NF-e; a NFC-e só acrescenta série própria e o CSC;
  - CSC (código de segurança do contribuinte, gerado no site da SEFAZ) fica cifrado no cofre, por ambiente; só é
    exigido onde a UF ainda pede o QR-Code versão 2 (`sefaz_nfce.json`);
  - destinatário opcional (consumidor não identificado), sempre presencial, dentro da UF, sem frete;
  - carta de correção não existe na NFC-e: corrige-se cancelando e emitindo de novo.
"""
from __future__ import annotations

import functools
import json
import re

import cofre
import nfe
from contas import Contas, Erro, _agora
from emissor_nfe import CADASTRO, EmissorNfe

ESQUEMA_CSC = """
create table if not exists nfce_csc (
  empresa_id text not null references empresas(id) on delete cascade, producao integer not null, id_csc text not null,
  cifrado blob not null, chave_embrulhada blob not null, atualizado text not null, primary key (empresa_id, producao));
"""
ENDERECO_DEST = ("cep", "logradouro", "numero", "bairro", "municipio_ibge", "municipio")


def _dig(t) -> str:
    return re.sub(r"\D", "", str(t or ""))


class EmissorNfce(EmissorNfe):
    MODELO = "65"
    PREFIXO = "nfce"

    def __init__(self, contas: Contas, *, producao: bool, fabrica_sefaz=None, agora=None):
        super().__init__(contas, producao=producao, fabrica_sefaz=fabrica_sefaz or functools.partial(nfe.Sefaz, modelo="65"),
                         agora=agora)
        self.bd.executescript(ESQUEMA_CSC)

    # ------------------------------------------------------------------ cadastro

    def _dados(self, empresa_id: str) -> dict:
        linha = self.bd.execute("select dados from nfe_cadastro where empresa_id = ?", (empresa_id,)).fetchone()
        return json.loads(linha[0]) if linha else {}

    def _csc_id(self, empresa_id: str, producao: bool) -> str:
        r = self.bd.execute("select id_csc from nfce_csc where empresa_id = ? and producao = ?",
                            (empresa_id, int(producao))).fetchone()
        return r[0] if r else ""

    def cadastro(self, usuario_id: str, empresa_id: str) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        dados = self._dados(empresa_id)
        uf = nfe.UF_DO_CUF.get(str(emp["municipio_ibge"])[:2], "")
        serie_t, serie_p = dados.get("nfce_serie_teste") or "1", dados.get("nfce_serie_producao") or "1"
        qr = nfe.SERVIDORES_NFCE["qrcode"].get(uf, {})
        versoes = {"teste": qr.get("homologacao", {}).get("versao", ""), "producao": qr.get("producao", {}).get("versao", "")}
        csc = {"teste": self._csc_id(empresa_id, False), "producao": self._csc_id(empresa_id, True)}
        falta = [amb for amb in ("teste", "producao") if versoes[amb] == "2" and not csc[amb]]
        return {"empresa_id": empresa_id, "regime": emp["regime"], "municipio_ibge": str(emp["municipio_ibge"]), "uf": uf,
                "pronto": bool(dados.get("ie")) and emp["regime"] in nfe.CRT,
                **{k: dados.get(k, "") for k in CADASTRO if k not in ("serie_teste", "serie_producao")},
                "serie_teste": serie_t, "serie_producao": serie_p,
                "proximo_teste": self._ultimo(empresa_id, False, int(serie_t)) + 1,
                "proximo_producao": self._ultimo(empresa_id, True, int(serie_p)) + 1,
                "qrcode_versao": versoes, "csc_id_teste": csc["teste"], "csc_id_producao": csc["producao"],
                "csc_faltando": falta}

    def salvar_cadastro(self, usuario_id: str, empresa_id: str, d: dict, *, mestra: bytes | None = None) -> dict:
        """Grava IE e endereço (os mesmos da NF-e), a série da NFC-e, o próximo número e o CSC de cada ambiente.
        Campo ausente fica como está; o CSC nunca volta na resposta."""
        emp = self.c.empresa(usuario_id, empresa_id)
        dados = self._dados(empresa_id)
        for k in CADASTRO:
            if k in d and k not in ("serie_teste", "serie_producao"):
                dados[k] = str(d.get(k) or "").strip()
        dados["uf"] = nfe.UF_DO_CUF.get(str(emp["municipio_ibge"])[:2], "")
        for k, destino in (("serie_teste", "nfce_serie_teste"), ("serie_producao", "nfce_serie_producao")):
            if k in d:
                dados[destino] = str(d.get(k) or "").strip() or "1"
            dados[destino] = dados.get(destino) or "1"
            if not re.fullmatch(r"\d{1,3}", dados[destino]):
                raise Erro(422, "serie_invalida", "série da NFC-e é de 0 a 999")
        if not re.fullmatch(r"\d{2,14}", _dig(dados.get("ie"))):
            raise Erro(422, "ie_invalida", "inscrição estadual: só números (de 2 a 14)")
        try:
            self._endereco_emitente(emp, dados).validar("endereço da empresa")
        except nfe.NfeInvalida as e:
            raise Erro(422, "endereco_invalido", str(e)) from None
        cscs = []
        for amb, producao in (("teste", False), ("producao", True)):
            ident, codigo = str(d.get(f"csc_id_{amb}") or "").strip(), str(d.get(f"csc_{amb}") or "").strip()
            if not ident and not codigo:
                continue
            if not re.fullmatch(r"\d{1,6}", ident) or not re.fullmatch(r"[A-Za-z0-9]{16,36}", codigo):
                raise Erro(422, "csc_invalido", f"CSC de {amb}: identificador numérico (ex.: 000001) e código de 16 a 36 "
                                                "letras e números, como a SEFAZ gerou")
            if mestra is None:
                raise Erro(503, "cofre_indisponivel", "o cofre está fora do ar; o CSC não pode ser guardado agora")
            cscs.append((producao, ident, codigo))
        with self.c.trava:
            self.bd.execute("insert into nfe_cadastro values (?, ?, ?) on conflict(empresa_id) do update set "
                            "dados = excluded.dados, atualizada = excluded.atualizada",
                            (empresa_id, json.dumps(dados, ensure_ascii=False), _agora()))
            for producao, ident, codigo in cscs:
                col = cofre.guardar_segredo(f"csc:{empresa_id}:{int(producao)}", codigo, mestra)
                self.bd.execute("insert into nfce_csc values (?, ?, ?, ?, ?, ?) on conflict(empresa_id, producao) do update "
                                "set id_csc = excluded.id_csc, cifrado = excluded.cifrado, "
                                "chave_embrulhada = excluded.chave_embrulhada, atualizado = excluded.atualizado",
                                (empresa_id, int(producao), ident, col["cifrado"], col["chave_embrulhada"], _agora()))
        for producao, chave in ((False, "proximo_teste"), (True, "proximo_producao")):
            if d.get(chave):
                self._definir_proximo(empresa_id, producao, int(dados["nfce_serie_producao" if producao else "nfce_serie_teste"]),
                                      d.get(chave))
        return self.cadastro(usuario_id, empresa_id)

    def _cadastro_emissao(self, usuario_id: str, empresa_id: str, mestra: bytes) -> dict:
        cad = self.cadastro(usuario_id, empresa_id)
        cad["_csc"] = {}
        for r in self.bd.execute("select producao, id_csc, cifrado, chave_embrulhada from nfce_csc where empresa_id = ?",
                                 (empresa_id,)).fetchall():
            codigo = cofre.abrir_segredo(f"csc:{empresa_id}:{r[0]}", {"cifrado": r[2], "chave_embrulhada": r[3]}, mestra)
            cad["_csc"][bool(r[0])] = (r[1], codigo)
        return cad

    def _conferir_cadastro(self, cad: dict, producao: bool, empresa_id: str) -> None:
        amb = "producao" if producao else "teste"
        if amb in (cad.get("csc_faltando") or []):
            raise Erro(409, "csc_faltando",
                       f"a SEFAZ-{cad['uf']} pede o CSC para a NFC-e {'com valor fiscal' if producao else 'de teste'}: "
                       "gere no site da SEFAZ e grave no cadastro da NFC-e",
                       {"faltando": [f"csc_id_{amb}", f"csc_{amb}"],
                        "completar": {"metodo": "PUT", "rota": f"/conta/empresas/{empresa_id}/nfce/cadastro"}})

    def _completar(self, venda: nfe.Venda, cad: dict) -> nfe.Venda:
        venda.csc_id, venda.csc = (cad.get("_csc") or {}).get(venda.producao, ("", ""))
        return venda

    # ------------------------------------------------------------------ pedido

    def _validar(self, p: dict) -> dict:
        ambiente = str(p.get("ambiente") or "teste")
        if ambiente not in ("teste", "producao"):
            raise Erro(422, "ambiente_invalido", 'ambiente é "teste" (sem valor fiscal) ou "producao" (valor fiscal)')
        itens = p.get("itens")
        if not isinstance(itens, list) or not itens:
            raise Erro(422, "pedido_invalido", "a NFC-e precisa de itens")
        dest = p.get("destinatario") if isinstance(p.get("destinatario"), dict) else {}
        try:
            venda_itens = [self._item(i) for i in itens]
        except nfe.NfeInvalida as e:
            raise Erro(422, "nfce_invalida", str(e)) from None
        except (TypeError, AttributeError):
            raise Erro(422, "pedido_invalido", "cada item é um objeto com codigo, descricao, ncm, quantidade e valor_unitario") from None
        total = sum((i.total for i in venda_itens), nfe.Decimal(0))
        pags = p.get("pagamentos") or [{"forma": str(p.get("forma_pagamento") or "dinheiro"), "valor": str(total)}]
        doc = _dig(dest.get("documento"))
        if doc and len(doc) not in (11, 14):
            raise Erro(422, "destinatario_invalido", "CPF (11) ou CNPJ (14) do consumidor, ou nenhum")
        return {"producao": ambiente == "producao", "ambiente": ambiente, "itens": itens, "frete": "0",
                "total": f"{total:.2f}", "pagamentos": pags, "presencial": True,
                "natureza": str(p.get("natureza") or "VENDA DE MERCADORIA"), "informacoes": str(p.get("informacoes") or ""),
                "destinatario": {k: str(dest.get(k) or "") for k in ("documento", "nome", "email", *ENDERECO_DEST,
                                                                      "complemento", "uf")} | {"ie": ""}}

    def _venda(self, emp: dict, cad: dict, nota: dict) -> nfe.Venda:
        v = super()._venda(emp, cad, {**nota, "pedido": {**nota["pedido"], "destinatario": {
            "documento": "", "nome": "", "ie": "", "email": "", "logradouro": "", "numero": "", "bairro": "",
            "municipio_ibge": "", "municipio": "", "uf": "", "cep": "", "complemento": ""}}})
        d = nota["pedido"]["destinatario"]
        if not _dig(d.get("documento")):
            v.destinatario = None
        else:
            endereco = None
            if all(str(d.get(k) or "").strip() for k in ENDERECO_DEST):
                endereco = nfe.Endereco(d["logradouro"], d["numero"], d["bairro"], d["municipio_ibge"], d["municipio"],
                                        (d.get("uf") or cad["uf"]).upper(), d["cep"], d.get("complemento", ""))
            v.destinatario = nfe.Destinatario(documento=d["documento"], nome=d.get("nome", ""), endereco=endereco,
                                              email=d.get("email", ""))
        return v

    def corrigir(self, *args, **kwargs) -> dict:
        raise Erro(409, "cce_nfce", "NFC-e não tem carta de correção: cancele (dentro do prazo da SEFAZ) e emita outra")
