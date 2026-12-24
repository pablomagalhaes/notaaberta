"""MDF-e por empresa: numeração, emissão, encerramento e cancelamento, com as mesmas salvaguardas da NF-e:
`ref` igual devolve o mesmo manifesto; chave e XML assinado são gravados ANTES do envio; sem resposta, a próxima chamada
consulta a chave em vez de criar outro. O cadastro (IE, endereço) e o certificado são os da NF-e da empresa.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import secrets
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation

from cryptography.hazmat.primitives.serialization import pkcs12

import mdfe
import nfe
from contas import Contas, Erro, _agora
from emissor_nfe import ATRASO_RELOGIO, EmissorNfe

ESQUEMA = """
create table if not exists mdfe_manifestos (
  id text primary key, empresa_id text not null references empresas(id) on delete cascade, ref text not null,
  status text not null, producao integer not null, serie integer not null, numero integer not null,
  pedido text not null, resumo text not null default '{}', chave text not null default '',
  xml_assinado text not null default '', xml text not null default '', protocolo text not null default '',
  eventos text not null default '[]', erros text not null default '[]', criado text not null, atualizado text not null,
  unique (empresa_id, ref));
"""
ABERTOS = ("autorizado",)
DICAS = {
    "611": "Há um MDF-e desta placa ainda aberto: encerre o anterior.",
    "662": "Há um MDF-e desta placa ainda aberto: encerre o anterior.",
    "686": "Há um MDF-e não encerrado há mais de 30 dias: encerre antes de emitir outro.",
    "203": "A SEFAZ não tem esta empresa credenciada para emitir MDF-e: peça o credenciamento ao contador.",
}


def _decimal(v, campo: str) -> Decimal:
    try:
        d = Decimal(str(v or "").strip().replace(",", ".") or "0")
    except InvalidOperation:
        raise Erro(422, "valor_invalido", f"{campo}: número inválido") from None
    if not d.is_finite() or d < 0 or d >= Decimal("1e11"):
        raise Erro(422, "valor_invalido", f"{campo}: número inválido")
    return d


def _nota_nfe(xml: str) -> dict:
    """Destino e valor de uma NF-e autorizada (nfeProc) guardada aqui."""
    raiz, ns = ET.fromstring(xml.encode()), f"{{{nfe.NS}}}"
    dest = raiz.find(f".//{ns}dest/{ns}enderDest")
    if dest is None:
        raise Erro(422, "nota_sem_destino", "uma das notas não tem endereço do destinatário")
    return {"municipio_ibge": dest.findtext(f"{ns}cMun"), "municipio": dest.findtext(f"{ns}xMun"),
            "uf": dest.findtext(f"{ns}UF"), "cep": dest.findtext(f"{ns}CEP") or "",
            "valor": raiz.findtext(f".//{ns}ICMSTot/{ns}vNF"),
            "destinatario": raiz.findtext(f".//{ns}dest/{ns}xNome") or ""}


class EmissorMdfe:
    def __init__(self, contas: Contas, emissor_nfe: EmissorNfe, *, producao: bool, fabrica_sefaz=mdfe.Sefaz, agora=None):
        self.c, self.nfe, self.producao, self.fabrica_sefaz = contas, emissor_nfe, producao, fabrica_sefaz
        self.agora = agora or (lambda: dt.datetime.now(dt.timezone.utc))
        self.bd = contas.bd
        self.bd.executescript(ESQUEMA)

    # ------------------------------------------------------------------ leitura

    def _linha(self, empresa_id: str, mid: str) -> dict:
        r = self.bd.execute("select * from mdfe_manifestos where id = ? and empresa_id = ?", (mid, empresa_id)).fetchone()
        if not r:
            raise Erro(404, "mdfe_nao_encontrado", "MDF-e não encontrado nesta empresa")
        d = dict(r)
        for k in ("pedido", "resumo", "eventos", "erros"):
            d[k] = json.loads(d[k])
        return d

    @staticmethod
    def publico(m: dict) -> dict:
        return {"id": m["id"], "ref": m["ref"], "status": m["status"], "producao": bool(m["producao"]),
                "serie": m["serie"], "numero": m["numero"], "chave": m["chave"], "protocolo": m["protocolo"],
                "erros": m["erros"], "eventos": [{k: v for k, v in e.items() if k != "xml"} for e in m["eventos"]],
                "criado": m["criado"], **m["resumo"]}

    def lista(self, usuario_id: str, empresa_id: str, limite: int = 60) -> list[dict]:
        self.c.empresa(usuario_id, empresa_id)
        ids = self.bd.execute("select id from mdfe_manifestos where empresa_id = ? order by criado desc limit ?",
                              (empresa_id, limite)).fetchall()
        return [self.publico(self._linha(empresa_id, x[0])) for x in ids]

    def xml(self, usuario_id: str, empresa_id: str, mid: str) -> tuple[str, str]:
        self.c.empresa(usuario_id, empresa_id)
        m = self._linha(empresa_id, mid)
        if not m["xml"]:
            raise Erro(404, "mdfe_sem_xml", "este MDF-e não foi autorizado")
        return m["chave"], m["xml"]

    # ------------------------------------------------------------------ emissão

    def _salvar(self, empresa_id: str, mid: str, **campos) -> dict:
        campos["atualizado"] = _agora()
        for k in ("pedido", "resumo", "eventos", "erros"):
            if k in campos:
                campos[k] = json.dumps(campos[k], ensure_ascii=False)
        with self.c.trava:
            self.bd.execute(f"update mdfe_manifestos set {', '.join(f'{k} = ?' for k in campos)} where id = ?",
                            (*campos.values(), mid))
        return self._linha(empresa_id, mid)

    def _documentos(self, empresa_id: str, pedido: dict, producao: bool) -> tuple[list[mdfe.Documento], list[dict]]:
        notas = pedido.get("notas")
        if not isinstance(notas, list) or not 1 <= len(notas) <= 200:
            raise Erro(422, "pedido_invalido", "informe de 1 a 200 notas")
        docs, resumo = [], []
        for item in notas:
            item = item if isinstance(item, dict) else {"chave": item}
            chave = re.sub(r"\D", "", str(item.get("chave") or ""))
            linha = self.bd.execute("select status, producao, xml from nfe_notas where empresa_id = ? and chave = ?",
                                    (empresa_id, chave)).fetchone()
            if linha:
                if linha[0] != "emitida" or bool(linha[1]) != producao:
                    raise Erro(422, "nota_invalida", f"a NF-e final {chave[-10:]} não está autorizada neste ambiente")
                d = _nota_nfe(linha[2])
            else:  # nota emitida em outro sistema: os dados do destino vêm no pedido
                d = {k: str(item.get(k) or "").strip() for k in
                     ("municipio_ibge", "municipio", "uf", "cep", "valor", "destinatario")}
                if not d["municipio_ibge"]:
                    raise Erro(422, "nota_de_fora", f"a NF-e final {chave[-10:]} não foi emitida aqui: informe a cidade "
                                                    "de entrega e o valor")
            valor = _decimal(d["valor"], "valor da nota")
            docs.append(mdfe.Documento(chave=chave, municipio_ibge=d["municipio_ibge"], municipio=d["municipio"],
                                       uf=d["uf"].upper(), valor=valor, cep=d["cep"]))
            resumo.append({"chave": chave, "destinatario": d["destinatario"], "municipio": d["municipio"],
                           "uf": d["uf"].upper(), "municipio_ibge": d["municipio_ibge"], "valor": f"{valor:.2f}"})
        return docs, resumo

    def _abrir(self, usuario_id: str, empresa_id: str, producao: bool, mestra: bytes):
        cad = self.nfe.cadastro(usuario_id, empresa_id)
        if not cad["pronto"]:
            raise Erro(409, "cadastro_nfe_incompleto", "complete o cadastro da NF-e da empresa (IE e endereço)")
        pfx, senha = self.c.abrir_certificado(usuario_id, empresa_id, mestra)
        sefaz = self.fabrica_sefaz(uf=cad["uf"], producao=producao, pfx=pfx, senha=senha)
        chave_priv, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode())
        return cad, sefaz, chave_priv, cert

    def emitir(self, usuario_id: str, empresa_id: str, pedido: dict, *, mestra: bytes) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        ref = str(pedido.get("ref") or secrets.token_urlsafe(12))
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", ref):
            raise Erro(422, "ref_invalido", "ref aceita letras, números e _ . : - (até 64)")
        ambiente = str(pedido.get("ambiente") or "teste")
        if ambiente not in ("teste", "producao"):
            raise Erro(422, "ambiente_invalido", 'ambiente é "teste" ou "producao"')
        producao = ambiente == "producao"
        if producao and not self.producao:
            raise Erro(403, "producao_desligada", "este servidor só emite em teste")
        linha = self.bd.execute("select id from mdfe_manifestos where empresa_id = ? and ref = ?",
                                (empresa_id, ref)).fetchone()
        atual = self._linha(empresa_id, linha[0]) if linha else None
        if atual and atual["status"] in ("autorizado", "encerrado", "cancelado"):
            return self.publico(atual)
        if atual and bool(atual["producao"]) != producao:
            raise Erro(409, "ref_em_outro_ambiente", "este ref já foi usado no outro ambiente")
        cad, sefaz, chave_priv, cert = self._abrir(usuario_id, empresa_id, producao, mestra)
        if atual and atual["status"] == "desconhecida":
            q = sefaz.consultar(atual["chave"])
            if not q.alcancou:
                return self.publico(atual)
            if q.cstat != mdfe.NAO_CONSTA:
                return self.publico(self._conciliar(atual, q))
        docs, resumo = self._documentos(empresa_id, pedido, producao)
        v = pedido.get("veiculo") if isinstance(pedido.get("veiculo"), dict) else {}
        m = pedido.get("motorista") if isinstance(pedido.get("motorista"), dict) else {}
        serie = 1
        numero = atual["numero"] if atual else 1 + self.bd.execute(
            "select coalesce(max(numero), 0) from mdfe_manifestos where empresa_id = ? and producao = ? and serie = ?",
            (empresa_id, int(producao), serie)).fetchone()[0]
        percurso = pedido.get("percurso")
        if isinstance(percurso, str):
            percurso = [u for u in re.split(r"[^A-Za-z]+", percurso) if u] or None
        s = pedido.get("saida") if isinstance(pedido.get("saida"), dict) else None
        saida = None if not s else nfe.Endereco("", "", "", str(s.get("municipio_ibge") or ""), str(s.get("municipio") or ""),
                                                str(s.get("uf") or "").upper(), str(s.get("cep") or ""))
        d = v.get("proprietario") if isinstance(v.get("proprietario"), dict) else None
        dono = None if not d else mdfe.Proprietario(str(d.get("documento") or ""), str(d.get("nome") or ""), str(d.get("rntrc") or ""),
                                                    str(d.get("uf") or ""), str(d.get("ie") or ""))
        manifesto = mdfe.Manifesto(
            proprietario=dono,
            carregamento=saida,
            cnpj=emp["cnpj"], razao=emp["razao"], ie=cad["ie"], fantasia=cad.get("fantasia", ""),
            endereco=self.nfe._endereco_emitente(emp, cad), serie=serie, numero=numero,
            codigo=f"{secrets.randbelow(10**8):08d}", producao=producao, emitido_em=self.agora() - ATRASO_RELOGIO,
            documentos=docs, peso_kg=_decimal(pedido.get("peso_kg"), "peso"), produto=str(pedido.get("produto") or ""),
            percurso=percurso if isinstance(percurso, list) else None,
            placa=str(v.get("placa") or ""), renavam=str(v.get("renavam") or ""),
            tara_kg=int(_decimal(v.get("tara_kg"), "tara")), capacidade_kg=int(_decimal(v.get("capacidade_kg"), "capacidade")),
            tipo_rodado=str(v.get("tipo_rodado") or "05"), tipo_carroceria=str(v.get("tipo_carroceria") or "02"),
            uf_veiculo=str(v.get("uf") or ""), condutor_nome=str(m.get("nome") or ""),
            condutor_cpf=str(m.get("cpf") or ""), informacoes=str(pedido.get("informacoes") or ""))
        try:
            chave, xml = mdfe.montar(manifesto)
        except mdfe.MdfeInvalido as e:
            raise Erro(422, "mdfe_invalido", str(e)) from None
        assinado = mdfe.assinar(xml, chave_priv, cert)
        dados = {"placa": manifesto.placa.upper(), "motorista": manifesto.condutor_nome, "notas": resumo,
                 "uf_origem": (saida or manifesto.endereco).uf, "saida": (saida or manifesto.endereco).municipio, "uf_destino": docs[0].uf,
                 "peso_kg": f"{manifesto.peso_kg:.2f}", "valor": f"{sum((d.valor for d in docs), Decimal(0)):.2f}"}
        gravar = dict(status="desconhecida", chave=chave, xml_assinado=assinado, pedido=pedido, resumo=dados, erros=[])
        if atual:
            item = self._salvar(empresa_id, atual["id"], **gravar)
        else:
            mid = f"mdfe_{secrets.token_urlsafe(12)}"
            with self.c.trava:
                self.bd.execute("insert into mdfe_manifestos (id, empresa_id, ref, status, producao, serie, numero, "
                                "pedido, criado, atualizado) values (?, ?, ?, 'pendente', ?, ?, ?, '{}', ?, ?)",
                                (mid, empresa_id, ref, int(producao), serie, numero, _agora(), _agora()))
            item = self._salvar(empresa_id, mid, **gravar)
        r = sefaz.autorizar(assinado)
        return self.publico(self._conciliar(item, r))

    def _conciliar(self, m: dict, r: mdfe.Retorno) -> dict:
        """Aplica a resposta da recepção ou da consulta."""
        if not r.alcancou:
            return m
        eid, mid = m["empresa_id"], m["id"]
        if r.cstat in ("100", "101", "132"):
            status = {"100": "autorizado", "101": "cancelado", "132": "encerrado"}[r.cstat]
            xml = m["xml"] or (mdfe.mdfe_proc(m["xml_assinado"], r.xml) if r.xml else "")
            return self._salvar(eid, mid, status=status, protocolo=r.protocolo or m["protocolo"], xml=xml, erros=[])
        if r.cstat == mdfe.NAO_CONSTA:
            return m
        dica = DICAS.get(r.cstat)
        return self._salvar(eid, mid, status="recusado", erros=[{"codigo": r.cstat or "sefaz",
                            "mensagem": r.motivo or "recusado", **({"dica": dica} if dica else {})}])

    def consultar(self, usuario_id: str, empresa_id: str, mid: str, *, mestra: bytes) -> dict:
        self.c.empresa(usuario_id, empresa_id)
        m = self._linha(empresa_id, mid)
        if not m["chave"]:
            return self.publico(m)
        _, sefaz, _, _ = self._abrir(usuario_id, empresa_id, bool(m["producao"]), mestra)
        return self.publico(self._conciliar(m, sefaz.consultar(m["chave"])))

    # ------------------------------------------------------------------ encerrar e cancelar

    def _evento(self, usuario_id: str, empresa_id: str, mid: str, tipo: str, novo_status: str, mestra: bytes,
                **dados) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        m = self._linha(empresa_id, mid)
        if m["status"] == novo_status:
            return self.publico(m)
        if m["status"] not in ABERTOS:
            raise Erro(409, "mdfe_nao_autorizado", "só um MDF-e autorizado e em aberto aceita este pedido")
        if tipo == mdfe.ENCERRAMENTO:
            destino = m["resumo"]["notas"][-1]
            dados["uf"] = str(dados.get("uf") or destino["uf"]).upper()
            dados["municipio_ibge"] = str(dados.get("municipio_ibge") or destino["municipio_ibge"])
        _, sefaz, chave_priv, cert = self._abrir(usuario_id, empresa_id, bool(m["producao"]), mestra)
        try:
            xml = mdfe.montar_evento(m["chave"], emp["cnpj"], tipo, bool(m["producao"]), self.agora() - ATRASO_RELOGIO,
                                     m["protocolo"], **dados)
        except mdfe.MdfeInvalido as e:
            raise Erro(422, "evento_invalido", str(e)) from None
        assinado = mdfe.assinar(xml, chave_priv, cert)
        r = sefaz.evento(assinado)
        if r.alcancou and r.cstat in mdfe.EVENTO_OK:
            evento = {"tipo": novo_status, "protocolo": r.protocolo, "quando": _agora(), "xml": assinado + r.xml}
            return self.publico(self._salvar(empresa_id, mid, status=novo_status, eventos=m["eventos"] + [evento], erros=[]))
        # sem resposta ou recusado: a consulta diz a situação real (o evento pode já ter entrado antes)
        q = sefaz.consultar(m["chave"])
        if q.alcancou and q.cstat in ("101", "132"):
            return self.publico(self._conciliar(m, q))
        if not r.alcancou:
            raise Erro(502, "sefaz_sem_resposta", "a SEFAZ não respondeu; tente de novo em instantes")
        raise Erro(422, "sefaz_recusou", f"{r.cstat}: {r.motivo}")

    def encerrar(self, usuario_id: str, empresa_id: str, mid: str, *, uf: str = "", municipio_ibge: str = "",
                 mestra: bytes) -> dict:
        return self._evento(usuario_id, empresa_id, mid, mdfe.ENCERRAMENTO, "encerrado", mestra, uf=uf,
                            municipio_ibge=municipio_ibge)

    def cancelar(self, usuario_id: str, empresa_id: str, mid: str, *, justificativa: str, mestra: bytes) -> dict:
        return self._evento(usuario_id, empresa_id, mid, mdfe.CANCELAMENTO, "cancelado", mestra,
                            justificativa=justificativa)
