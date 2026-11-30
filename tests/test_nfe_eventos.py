"""Cancelamento (110111) e carta de correção (110110) da NF-e: XML contra o XSD oficial, assinatura conferida por fora,
regras do emissor com uma SEFAZ falsa (sem resposta, recusa, duplicidade) e as rotas da API e do MCP."""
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

import conta_web
import contas
import emissor_nfe
import mcp
import nfe
import planos
import webhooks
from contas import Erro

XSD = AQUI / "tests" / "xsd"
DS = "{http://www.w3.org/2000/09/xmldsig#}"
CHAVE = "43261112345678000195550010000000011234567890"
PROT = "143260000000001"
QUANDO = dt.datetime(2026, 11, 30, 18, 0, tzinfo=dt.timezone.utc)


def _chave_cert():
    k, cert, _ = pkcs12.load_key_and_certificates(fazer_pfx(), SENHA.encode())
    return k, cert


def _env(evento_assinado: str) -> etree._Element:
    return etree.fromstring(f'<envEvento xmlns="{nfe.NS}" versao="1.00"><idLote>1</idLote>{evento_assinado}</envEvento>'.encode())


def _schema(pasta: str, arquivo: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(XSD / pasta / arquivo)))


# ---------------------------------------------------------------- XML e assinatura


@pytest.mark.parametrize("tipo,extra,pasta,arquivo", [
    (nfe.CANCELAMENTO, {"protocolo": PROT, "texto": "Erro na digitação do valor do produto"},
     "nfe_evento_cancel", "envEventoCancNFe_v1.00.xsd"),
    (nfe.CARTA_CORRECAO, {"texto": "Onde se lê rua das Flores, leia-se rua das Acácias, 120", "sequencia": 3},
     "nfe_evento_cce", "envCCe_v1.00.xsd"),
])
def test_evento_assinado_passa_no_xsd_oficial_e_a_assinatura_confere(tipo, extra, pasta, arquivo):
    k, cert = _chave_cert()
    ev = nfe.Evento(chave=CHAVE, cnpj=CNPJ, tipo=tipo, producao=False, quando=QUANDO, **extra)
    doc = _env(nfe.assinar(nfe.montar_evento(ev), k, cert))
    xsd = _schema(pasta, arquivo)
    assert xsd.validate(doc), xsd.error_log
    evento = doc.find(f"{{{nfe.NS}}}evento")
    inf, sig = evento.find(f"{{{nfe.NS}}}infEvento"), evento.find(f"{DS}Signature")
    # C14N do lxml numa cópia (o lxml põe xmlns="" falso ao canonicalizar subelemento no lugar; ver test_dps)
    digest = base64.b64encode(hashlib.sha1(etree.tostring(copy.deepcopy(inf), method="c14n")).digest()).decode()
    assert digest == sig.find(f".//{DS}DigestValue").text
    assinado = etree.tostring(copy.deepcopy(sig.find(f"{DS}SignedInfo")), method="c14n")
    cert.public_key().verify(base64.b64decode(sig.find(f"{DS}SignatureValue").text), assinado,
                             padding.PKCS1v15(), hashes.SHA1())
    seq = extra.get("sequencia", 1)
    assert inf.get("Id") == f"ID{tipo}{CHAVE}{seq:02d}" and sig.find(f".//{DS}Reference").get("URI") == "#" + inf.get("Id")
    assert inf.findtext(f"{{{nfe.NS}}}cOrgao") == "43" and inf.findtext(f"{{{nfe.NS}}}dhEvento") == "2026-11-30T15:00:00-03:00"


def test_cce_leva_o_texto_fixo_de_condicao_de_uso_do_xsd():
    texto = etree.parse(str(XSD / "nfe_evento_cce" / "leiauteCCe_v1.00.xsd")).getroot()
    enumeracoes = [e.get("value") for e in texto.iter("{http://www.w3.org/2001/XMLSchema}enumeration")]
    assert nfe.CONDICAO_USO_CCE in enumeracoes and "Carta de Correcao" in enumeracoes


@pytest.mark.parametrize("campos,mensagem", [
    ({"tipo": nfe.CANCELAMENTO, "protocolo": PROT, "texto": "curto"}, "justificativa"),
    ({"tipo": nfe.CANCELAMENTO, "protocolo": "", "texto": "Justificativa longa o bastante"}, "protocolo"),
    ({"tipo": nfe.CARTA_CORRECAO, "texto": "Correção válida aqui", "sequencia": 21}, "sequência"),
    ({"tipo": nfe.CANCELAMENTO, "protocolo": PROT, "texto": "Justificativa longa o bastante", "sequencia": 2}, "sequência"),
    ({"tipo": nfe.CARTA_CORRECAO, "texto": "x" * 14}, "carta de correção"),
])
def test_evento_invalido_e_recusado_antes_de_ir_a_sefaz(campos, mensagem):
    with pytest.raises(nfe.NfeInvalida) as e:
        nfe.montar_evento(nfe.Evento(chave=CHAVE, cnpj=CNPJ, producao=False, quando=QUANDO, **campos))
    assert mensagem in str(e.value)


def test_retorno_do_evento_e_lido_do_ret_evento():
    xml = (f'<retEnvEvento xmlns="{nfe.NS}" versao="1.00"><idLote>1</idLote><tpAmb>2</tpAmb><cStat>128</cStat>'
           f'<xMotivo>Lote de evento processado</xMotivo><retEvento versao="1.00"><infEvento><tpAmb>2</tpAmb>'
           f'<cStat>135</cStat><xMotivo>Evento registrado e vinculado a NF-e</xMotivo><chNFe>{CHAVE}</chNFe>'
           f'<nProt>143260000000777</nProt><dhRegEvento>2026-11-30T15:01:02-03:00</dhRegEvento></infEvento></retEvento>'
           f'</retEnvEvento>')
    import xml.etree.ElementTree as ET
    r = nfe.interpretar_evento(ET.fromstring(xml))
    assert r.registrado and (r.lote_cstat, r.protocolo, r.quando) == ("128", "143260000000777", "2026-11-30T15:01:02-03:00")
    assert r.ret_xml.startswith("<retEvento") and "143260000000777" in nfe.proc_evento("<evento/>", r.ret_xml)


# ---------------------------------------------------------------- emissor com SEFAZ falsa


def reg(cstat="135", prot="143260000000777") -> nfe.RetornoEvento:
    return nfe.RetornoEvento(True, cstat=cstat, motivo={"135": "Evento registrado e vinculado a NF-e",
                                                        "155": "Cancelamento homologado fora de prazo"}.get(cstat, "x"),
                             protocolo=prot, quando="2026-11-30T15:01:02-03:00", lote_cstat="128",
                             ret_xml=f'<retEvento versao="1.00"><infEvento><cStat>{cstat}</cStat><nProt>{prot}</nProt>'
                                     f'</infEvento></retEvento>')


class SefazEventos(SefazFalsa):
    eventos: ClassVar[list] = []
    roteiro_eventos: ClassVar[list] = []
    canceladas: ClassVar[set] = set()

    def evento(self, xml, lote):
        SefazEventos.eventos.append(xml)
        r = SefazEventos.roteiro_eventos.pop(0)
        if r.registrado and "<tpEvento>110111</tpEvento>" in xml:
            SefazEventos.canceladas.add(xml.split("<chNFe>")[1][:44])
        return r

    def consultar(self, chave):
        SefazFalsa.consultas.append(chave)
        if chave in SefazEventos.canceladas:
            return nfe.Retorno(True, cstat="101", motivo="Cancelamento de NF-e homologado")
        return super().consultar(chave)


@pytest.fixture()
def amb(tmp_path):
    SefazFalsa.roteiro, SefazFalsa.enviadas, SefazFalsa.consultas, SefazFalsa.autorizadas = [], [], [], {}
    SefazEventos.eventos, SefazEventos.roteiro_eventos, SefazEventos.canceladas = [], [], set()
    c = contas.Contas(tmp_path / "n.db", b"s" * 32)
    avisos = []
    c.notificar = lambda dono, evento, dados: avisos.append((evento, dados))
    u = c.entrar_google({"sub": "g", "email": "a@b.com", "verificado": True})
    e = c.cadastrar_empresa(u["id"], CNPJ, "Empresa", 3304557, "simples")
    c.guardar_certificado(u["id"], e["id"], fazer_pfx(), SENHA, MESTRA)
    em = emissor_nfe.EmissorNfe(c, producao=False, fabrica_sefaz=SefazEventos)
    em.salvar_cadastro(u["id"], e["id"], CADASTRO)
    SefazFalsa.roteiro = [nfe.Retorno(True, cstat="100", motivo="Autorizado", protocolo=PROT,
                                      prot_xml=f'<protNFe versao="4.00"><infProt><nProt>{PROT}</nProt><cStat>100</cStat></infProt></protNFe>')]
    nota = em.emitir(u["id"], e["id"], PEDIDO, limite_mes=None, mestra=MESTRA)
    assert nota["status"] == "emitida"
    avisos.clear()
    return {"c": c, "u": u, "e": e, "em": em, "nota": nota, "avisos": avisos}


def _cancelar(a, motivo="Venda desfeita a pedido do cliente"):
    return a["em"].cancelar(a["u"]["id"], a["e"]["id"], a["nota"]["id"], motivo=motivo, mestra=MESTRA)


def _corrigir(a, texto):
    return a["em"].corrigir(a["u"]["id"], a["e"]["id"], a["nota"]["id"], correcao=texto, mestra=MESTRA)


def test_cancelar_registra_muda_a_nota_avisa_e_guarda_o_xml(amb):
    SefazEventos.roteiro_eventos = [reg()]
    r = _cancelar(amb)
    assert r["nota"]["status"] == "cancelada" and r["evento"]["status"] == "registrado"
    assert r["evento"]["protocolo"] == "143260000000777" and r["evento"]["tem_xml"]
    [enviado] = SefazEventos.eventos
    assert f"<nProt>{PROT}</nProt>" in enviado and "<xJust>Venda desfeita a pedido do cliente</xJust>" in enviado
    assert [x[0] for x in amb["avisos"]] == ["nfe.cancelada"]
    _, ev, xml = amb["em"].evento_xml(amb["u"]["id"], amb["e"]["id"], amb["nota"]["id"], r["evento"]["id"])
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?><procEventoNFe') and "<retEvento" in xml


def test_cancelar_de_novo_nao_vai_a_sefaz(amb):
    SefazEventos.roteiro_eventos = [reg()]
    _cancelar(amb)
    r = _cancelar(amb)
    assert r["nota"]["status"] == "cancelada" and len(SefazEventos.eventos) == 1


def test_fora_do_prazo_aceito_pela_sefaz_tambem_cancela(amb):
    SefazEventos.roteiro_eventos = [reg("155")]
    assert _cancelar(amb)["nota"]["status"] == "cancelada"


def test_prazo_vencido_e_recusado_com_dica_e_a_nota_continua_emitida(amb):
    SefazEventos.roteiro_eventos = [nfe.RetornoEvento(True, cstat="501", motivo="Rejeição: prazo de cancelamento superior "
                                                                                 "ao previsto na legislação", lote_cstat="128")]
    r = _cancelar(amb)
    assert r["nota"]["status"] == "emitida" and r["evento"]["status"] == "recusado"
    assert r["evento"]["erros"][0]["codigo"] == "501" and "contador" in r["evento"]["erros"][0]["dica"]
    assert amb["avisos"] == []


def test_sem_resposta_fica_desconhecido_e_a_proxima_chamada_consulta_antes(amb):
    SefazEventos.roteiro_eventos = [nfe.RetornoEvento(False)]
    r = _cancelar(amb)
    assert r["evento"]["status"] == "desconhecido" and r["nota"]["status"] == "emitida"
    SefazEventos.canceladas.add(amb["nota"]["chave"])  # o evento tinha chegado: a SEFAZ já cancelou
    r = _cancelar(amb)
    assert r["nota"]["status"] == "cancelada" and len(SefazEventos.eventos) == 1  # não mandou outro evento


def test_sem_resposta_e_a_sefaz_sem_o_evento_manda_de_novo(amb):
    SefazEventos.roteiro_eventos = [nfe.RetornoEvento(False), reg()]
    _cancelar(amb)
    r = _cancelar(amb)
    assert r["nota"]["status"] == "cancelada" and len(SefazEventos.eventos) == 2


def test_motivo_curto_e_nota_de_outra_empresa(amb):
    with pytest.raises(Erro) as e:
        _cancelar(amb, "curto")
    assert e.value.codigo == "motivo_curto"
    with pytest.raises(Erro) as e:
        amb["em"].cancelar(amb["u"]["id"], amb["e"]["id"], "nfe_de_outro", motivo="Justificativa suficiente", mestra=MESTRA)
    assert e.value.status == 404


def test_cce_numera_em_sequencia_e_avisa_com_o_evento(amb):
    SefazEventos.roteiro_eventos = [reg(prot="143260000000801"), reg(prot="143260000000802")]
    r1 = _corrigir(amb, "Endereço de entrega: rua das Acácias, 120")
    r2 = _corrigir(amb, "Endereço de entrega: rua das Acácias, 120, fundos")
    assert (r1["evento"]["sequencia"], r2["evento"]["sequencia"]) == (1, 2)
    assert "<nSeqEvento>2</nSeqEvento>" in SefazEventos.eventos[1] and r2["nota"]["cartas_correcao"] == 2
    assert [x[0] for x in amb["avisos"]] == ["nfe.carta_correcao", "nfe.carta_correcao"]
    assert amb["avisos"][1][1]["evento"]["sequencia"] == 2
    eventos = amb["em"].eventos(amb["u"]["id"], amb["e"]["id"], amb["nota"]["id"])
    assert [e["tipo"] for e in eventos] == ["carta_correcao", "carta_correcao"]


def test_cce_recusada_reaproveita_a_sequencia(amb):
    SefazEventos.roteiro_eventos = [nfe.RetornoEvento(True, cstat="489", motivo="Rejeição: CNPJ inválido", lote_cstat="128"),
                                    reg()]
    assert _corrigir(amb, "Texto de correção qualquer aqui")["evento"]["status"] == "recusado"
    r = _corrigir(amb, "Texto de correção corrigido aqui")
    assert r["evento"]["sequencia"] == 1 and r["evento"]["status"] == "registrado"


def test_cce_sem_resposta_reenvia_a_mesma_e_573_vale_como_registrada(amb):
    SefazEventos.roteiro_eventos = [nfe.RetornoEvento(False),
                                    nfe.RetornoEvento(True, cstat="573", motivo="Duplicidade de evento", lote_cstat="128"),
                                    reg(prot="143260000000802")]
    assert _corrigir(amb, "Primeira correção do endereço")["evento"]["status"] == "desconhecido"
    r = _corrigir(amb, "Segunda correção, com tudo junto")
    assert SefazEventos.eventos[0] == SefazEventos.eventos[1]  # reenviou o mesmo XML da primeira
    assert r["evento"]["sequencia"] == 2 and r["evento"]["status"] == "registrado"


def test_cce_em_nota_cancelada_e_limite_de_20(amb):
    amb["c"].bd.execute("update nfe_notas set status = 'cancelada' where id = ?", (amb["nota"]["id"],))
    with pytest.raises(Erro) as e:
        _corrigir(amb, "Correção que não pode mais")
    assert e.value.codigo == "nota_nao_corrigivel"
    amb["c"].bd.execute("update nfe_notas set status = 'emitida' where id = ?", (amb["nota"]["id"],))
    for seq in range(1, 21):
        amb["c"].bd.execute("insert into nfe_eventos (id, nota_id, tipo, sequencia, status, texto, criado, atualizado) "
                            "values (?, ?, '110110', ?, 'registrado', 'x', '', '')", (f"evt_{seq}", amb["nota"]["id"], seq))
    with pytest.raises(Erro) as e:
        _corrigir(amb, "A vigésima primeira carta")
    assert e.value.codigo == "limite_cce"


# ---------------------------------------------------------------- rotas e MCP


def test_rotas_da_api_e_ferramentas_do_mcp(amb):
    conta = conta_web.Conta(amb["c"], base="https://teste", env={"NOTA_CHAVE_MESTRA": base64.b64encode(MESTRA).decode()},
                            planos=planos.Planos([{"id": "gratis", "nome": "Grátis", "preco_mes": 0, "notas_mes": None,
                                                   "empresas": None, "teste_dias": 0, "destaques": [], "link_pagar": ""}],
                                                 consultar=lambda e: []),
                            emissor_nfe=amb["em"], webhooks=webhooks.Webhooks(amb["c"], env={}))
    chave = amb["c"].criar_chave(amb["u"]["id"], "k")
    cab = {"authorization": f"Bearer {chave}"}
    base = f"/conta/empresas/{amb['e']['id']}/nfe/{amb['nota']['id']}"

    def chamar(metodo, caminho, corpo=None):
        r = conta.tratar(metodo, caminho, "", cab, json.dumps(corpo).encode() if corpo is not None else b"")
        return r.status, (r.corpo if r.bruto is None else r.bruto)

    def conta_mcp(metodo, caminho, corpo):
        return chamar(metodo, caminho, corpo)

    SefazEventos.roteiro_eventos = [reg(prot="143260000000801")]
    st, r = chamar("POST", base + "/carta-correcao", {"correcao": "Placa do veículo de transporte: ABC1D23"})
    assert st == 200 and r["evento"]["status"] == "registrado"
    st, lista = chamar("GET", base + "/eventos")
    assert st == 200 and lista["eventos"][0]["tipo"] == "carta_correcao"
    st, xml = chamar("GET", base + f"/eventos/{lista['eventos'][0]['id']}/xml")
    assert st == 200 and b"<procEventoNFe" in xml
    st, pdf = chamar("GET", base + f"/eventos/{lista['eventos'][0]['id']}/pdf")
    assert st == 200 and pdf[:5] == b"%PDF-"
    with pytest.raises(mcp.ErroFerramenta):
        mcp.executar_conta("cancelar_nfe", {"empresa_id": amb["e"]["id"], "nota_id": amb["nota"]["id"],
                                            "motivo": "Venda desfeita pelo cliente"}, conta_mcp)
    SefazEventos.roteiro_eventos = [reg()]
    r = mcp.executar_conta("cancelar_nfe", {"empresa_id": amb["e"]["id"], "nota_id": amb["nota"]["id"],
                                            "motivo": "Venda desfeita pelo cliente", "confirmar": True}, conta_mcp)
    assert r["nota"]["status"] == "cancelada"
    st, r = chamar("POST", base + "/carta-correcao", {"correcao": "Correção depois de cancelada"})
    assert st == 409 and r["erro"]["codigo"] == "nota_nao_corrigivel"
