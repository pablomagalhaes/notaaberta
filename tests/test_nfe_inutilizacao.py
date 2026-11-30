"""Inutilização de numeração da NF-e: XML contra o XSD oficial, regras de faixa, números pulados, a numeração que nunca
volta para dentro da faixa e a nota recusada que ganha número novo, com uma SEFAZ falsa."""
from __future__ import annotations

import base64
import copy
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path
from typing import ClassVar

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.serialization import pkcs12
from lxml import etree

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_contas import CNPJ, MESTRA, SENHA, fazer_pfx
from test_nfe import CADASTRO, PEDIDO, SefazFalsa

import contas
import emissor_nfe
import mcp
import nfe
from contas import Erro

XSD = AQUI / "tests" / "xsd" / "nfe_v4"
DS = "{http://www.w3.org/2000/09/xmldsig#}"
QUANDO = dt.datetime(2026, 11, 30, 18, 0, tzinfo=dt.timezone.utc)


def test_pedido_assinado_passa_no_xsd_e_a_assinatura_confere():
    k, cert, _ = pkcs12.load_key_and_certificates(fazer_pfx(), SENHA.encode())
    xml = nfe.assinar(nfe.montar_inutilizacao(nfe.Inutilizacao(
        uf="RJ", cnpj=CNPJ, producao=True, serie=1, inicio=12, fim=15,
        justificativa="Números pulados por falha de comunicação com a SEFAZ", quando=QUANDO)), k, cert)
    doc = etree.fromstring(xml.encode())
    xsd = etree.XMLSchema(etree.parse(str(XSD / "inutNFe_v4.00.xsd")))
    assert xsd.validate(doc), xsd.error_log
    inf, sig = doc.find(f"{{{nfe.NS}}}infInut"), doc.find(f"{DS}Signature")
    assert inf.get("Id") == f"ID3326{CNPJ}55001000000012000000015"
    assert base64.b64encode(hashlib.sha1(etree.tostring(copy.deepcopy(inf), method="c14n")).digest()).decode() == \
        sig.find(f".//{DS}DigestValue").text
    cert.public_key().verify(base64.b64decode(sig.find(f"{DS}SignatureValue").text),
                             etree.tostring(copy.deepcopy(sig.find(f"{DS}SignedInfo")), method="c14n"),
                             padding.PKCS1v15(), hashes.SHA1())


@pytest.mark.parametrize("campos,trecho", [
    ({"inicio": 0, "fim": 3}, "faixa"), ({"inicio": 5, "fim": 4}, "faixa"), ({"inicio": 1, "fim": 10_001}, "grande"),
    ({"inicio": 1, "fim": 1, "justificativa": "curta"}, "justificativa"), ({"inicio": 1, "fim": 1, "serie": 1000}, "série"),
])
def test_pedido_invalido_nao_vai_a_sefaz(campos, trecho):
    base = {"uf": "RJ", "cnpj": CNPJ, "producao": False, "serie": 1, "justificativa": "Justificativa longa o bastante",
            "quando": QUANDO}
    with pytest.raises(nfe.NfeInvalida) as e:
        nfe.montar_inutilizacao(nfe.Inutilizacao(**(base | campos)))
    assert trecho in str(e.value)


# ---------------------------------------------------------------- emissor


def inut_ok(prot="333260000001234") -> nfe.RetornoInut:
    return nfe.RetornoInut(True, cstat="102", motivo="Inutilização de número homologado", protocolo=prot,
                           quando="2026-11-30T15:05:00-03:00",
                           ret_xml=f'<retInutNFe versao="4.00"><infInut><cStat>102</cStat><nProt>{prot}</nProt></infInut></retInutNFe>')


class SefazInut(SefazFalsa):
    pedidos: ClassVar[list] = []
    roteiro_inut: ClassVar[list] = []

    def inutilizar(self, xml):
        SefazInut.pedidos.append(xml)
        return SefazInut.roteiro_inut.pop(0)


def autorizada(prot):
    return nfe.Retorno(True, cstat="100", motivo="Autorizado", protocolo=prot,
                       prot_xml=f'<protNFe versao="4.00"><infProt><nProt>{prot}</nProt><cStat>100</cStat></infProt></protNFe>')


@pytest.fixture()
def amb(tmp_path):
    SefazFalsa.roteiro, SefazFalsa.enviadas, SefazFalsa.consultas, SefazFalsa.autorizadas = [], [], [], {}
    SefazInut.pedidos, SefazInut.roteiro_inut = [], []
    c = contas.Contas(tmp_path / "n.db", b"s" * 32)
    avisos = []
    c.notificar = lambda dono, evento, dados: avisos.append((evento, dados))
    u = c.entrar_google({"sub": "g", "email": "a@b.com", "verificado": True})
    e = c.cadastrar_empresa(u["id"], CNPJ, "Empresa", 3304557, "simples")
    c.guardar_certificado(u["id"], e["id"], fazer_pfx(), SENHA, MESTRA)
    em = emissor_nfe.EmissorNfe(c, producao=False, fabrica_sefaz=SefazInut)
    em.salvar_cadastro(u["id"], e["id"], CADASTRO)
    a = {"c": c, "u": u, "e": e, "em": em, "avisos": avisos}

    def emitir(ref, roteiro):
        SefazFalsa.roteiro = roteiro
        return em.emitir(u["id"], e["id"], PEDIDO | {"ref": ref}, limite_mes=None, mestra=MESTRA)

    def inutilizar(**pedido):
        return em.inutilizar(u["id"], e["id"], {"serie": 1, "justificativa": "Números pulados na emissão do mês"} | pedido,
                             mestra=MESTRA)

    a["emitir"], a["inutilizar"] = emitir, inutilizar
    return a


def test_numeros_pulados_por_salto_e_inutilizacao_os_tira_da_lista(amb):
    assert amb["emitir"]("n1", [autorizada("333260000000001")])["numero"] == 1
    amb["c"].bd.execute("update nfe_numeracao set ultimo = 5")  # salto (ex.: numeração vinda de outro sistema)
    assert amb["emitir"]("n6", [autorizada("333260000000006")])["numero"] == 6
    pulados = amb["em"].lacunas(amb["u"]["id"], amb["e"]["id"])
    assert pulados == [{"producao": False, "serie": 1, "inicio": 2, "fim": 5}]
    SefazInut.roteiro_inut = [inut_ok()]
    r = amb["inutilizar"](inicio=2, fim=5)
    assert r["status"] == "registrada" and r["protocolo"] == "333260000001234" and r["tem_xml"]
    assert amb["em"].lacunas(amb["u"]["id"], amb["e"]["id"]) == []
    assert [x[0] for x in amb["avisos"]][-1] == "nfe.inutilizada"
    _, xml = amb["em"].inut_xml(amb["u"]["id"], amb["e"]["id"], r["id"])
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?><ProcInutNFe') and "<retInutNFe" in xml


def test_faixa_com_nota_emitida_ou_cancelada_e_recusada_sem_ir_a_sefaz(amb):
    amb["emitir"]("n1", [autorizada("333260000000001")])
    with pytest.raises(Erro) as e:
        amb["inutilizar"](inicio=1, fim=3)
    assert e.value.codigo == "numero_em_uso" and "1" in e.value.mensagem and SefazInut.pedidos == []


def test_faixa_alem_do_ultimo_empurra_a_numeracao(amb):
    SefazInut.roteiro_inut = [inut_ok()]
    amb["inutilizar"](inicio=1, fim=3)
    assert amb["emitir"]("n", [autorizada("333260000000004")])["numero"] == 4


def test_nota_recusada_com_numero_inutilizado_ganha_numero_novo_ao_reenviar(amb):
    amb["emitir"]("n1", [autorizada("333260000000001")])
    recusada = amb["emitir"]("n2", [nfe.Retorno(True, cstat="778", motivo="NCM inexistente")])
    assert recusada["status"] == "recusada" and recusada["numero"] == 2
    SefazInut.roteiro_inut = [inut_ok()]
    amb["inutilizar"](inicio=2, fim=2)
    nova = amb["emitir"]("n2", [autorizada("333260000000003")])
    assert nova["status"] == "emitida" and nova["numero"] == 3


def test_sem_resposta_reenvia_o_mesmo_pedido_e_563_conta_como_feita(amb):
    SefazInut.roteiro_inut = [nfe.RetornoInut(False),
                              nfe.RetornoInut(True, cstat="563", motivo="Já existe pedido de inutilização com a mesma faixa")]
    assert amb["inutilizar"](inicio=7, fim=9)["status"] == "desconhecida"
    r = amb["inutilizar"](inicio=7, fim=9)
    assert r["status"] == "registrada" and SefazInut.pedidos[0] == SefazInut.pedidos[1]
    assert amb["inutilizar"](inicio=7, fim=9)["status"] == "registrada" and len(SefazInut.pedidos) == 2  # não vai de novo


def test_recusa_da_sefaz_vem_com_dica(amb):
    SefazInut.roteiro_inut = [nfe.RetornoInut(True, cstat="241", motivo="Um número da faixa já foi utilizado")]
    r = amb["inutilizar"](inicio=1, fim=1)
    assert r["status"] == "recusada" and "outro sistema" in r["erros"][0]["dica"]


def test_justificativa_curta_e_producao_desligada(amb):
    with pytest.raises(Erro) as e:
        amb["inutilizar"](inicio=1, fim=1, justificativa="curta")
    assert e.value.codigo == "justificativa_curta"
    with pytest.raises(Erro) as e:
        amb["inutilizar"](inicio=1, fim=1, ambiente="producao")
    assert e.value.codigo == "producao_desligada"


def test_mcp_exige_confirmacao():
    with pytest.raises(mcp.ErroFerramenta):
        mcp.executar_conta("inutilizar_nfe", {"empresa_id": "emp_x", "inicio": 1, "fim": 1, "justificativa": "x" * 20},
                           lambda *a: (200, {}))
    chamadas = []
    mcp.executar_conta("inutilizar_nfe", {"empresa_id": "emp_x", "inicio": 1, "fim": 2, "justificativa": "x" * 20,
                                          "confirmar": True}, lambda *a: chamadas.append(a) or (200, {"status": "registrada"}))
    assert chamadas[0][1] == "/conta/empresas/emp_x/nfe/inutilizar" and json.dumps(chamadas[0][2])
