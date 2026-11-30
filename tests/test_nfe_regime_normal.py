"""NF-e do regime normal (CRT 3): o XML inteiro contra o XSD oficial (nfe_v4.00) em cada CST aceito, as contas de base,
ICMS, FCP, PIS e Cofins item a item e no total, e as recusas antes da SEFAZ (ST na nota, diferimento, DIFAL)."""
from __future__ import annotations

import sys
from decimal import Decimal as D
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.serialization import pkcs12
from lxml import etree

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_contas import SENHA, fazer_pfx
from test_nfe import END_E, END_SC, venda

import nfe

NS = {"n": nfe.NS}
XSD = etree.XMLSchema(etree.parse(str(AQUI / "tests" / "xsd" / "nfe_v4" / "nfe_v4.00.xsd")))
END_RJ_CLIENTE = nfe.Endereco("Rua do Ouvidor", "50", "Centro", "3304557", "Rio de Janeiro", "RJ", "20040030")
CONTRIBUINTE_SC = nfe.Destinatario("07954480000179", "Cliente", END_SC, ie="255209487")


def _normal(**kw) -> nfe.Emitente:
    e = venda().emitente
    return nfe.Emitente(e.cnpj, e.razao, e.ie, "normal", e.endereco, **kw)


def item(cst="00", **kw) -> nfe.Item:
    base = {"codigo": "P1", "descricao": "Pastilha de freio", "ncm": "87083090", "quantidade": D(2),
            "valor_unitario": D("150.00"), "cst_icms": cst, "aliquota_icms": D("18") if cst in ("00", "20") else D(0),
            "cst_pis": "01", "aliquota_pis": D("0.65"), "cst_cofins": "01", "aliquota_cofins": D("3")}
    base.update(kw)
    return nfe.Item(**base)


def vn(**kw) -> nfe.Venda:
    """Venda do regime normal; por padrão para um contribuinte de outra UF (sem DIFAL)."""
    return venda(**({"emitente": _normal(), "destinatario": CONTRIBUINTE_SC,
                     "pagamentos": [nfe.Pagamento("pix", D("320.00"))]} | kw))


def montar_valido(v: nfe.Venda):
    k, cert, _ = pkcs12.load_key_and_certificates(fazer_pfx(), SENHA.encode())
    _, xml = nfe.montar(v)
    doc = etree.fromstring(nfe.assinar(xml, k, cert).encode())
    assert XSD.validate(doc), XSD.error_log
    return doc


def t(doc, caminho):
    return doc.findtext(caminho, namespaces=NS)


def test_nfe_do_simples_continua_valida_no_xsd():
    doc = montar_valido(venda())
    assert t(doc, ".//n:emit/n:CRT") == "1" and doc.find(".//n:ICMSSN102", NS) is not None


@pytest.mark.parametrize("cst,grupo", [("00", "ICMS00"), ("20", "ICMS20"), ("40", "ICMS40"), ("41", "ICMS40"),
                                       ("50", "ICMS40"), ("60", "ICMS60")])
def test_cada_cst_do_icms_gera_xml_valido(cst, grupo):
    extra = {"reducao_bc_icms": D("33.33")} if cst == "20" else {}
    v = vn(itens=[item(cst, **extra)])
    doc = montar_valido(v)
    assert t(doc, ".//n:emit/n:CRT") == "3" and doc.find(f".//n:{grupo}", NS) is not None
    assert t(doc, f".//n:{grupo}/n:CST") == cst
    assert "SIMPLES" not in (t(doc, ".//n:infCpl") or "")


def test_contas_do_icms_fcp_pis_cofins_com_frete_rateado():
    # 2 x 150,00 + 1 x 99,90 = 399,90 de produtos, frete 20,00 rateado pelo valor
    itens = [item("00", aliquota_fcp=D("2")),
             item("20", codigo="P2", descricao="Disco", quantidade=D(1), valor_unitario=D("99.90"),
                  reducao_bc_icms=D("33.33"), aliquota_icms=D("12"))]
    v = vn(itens=itens, frete=D("20.00"), pagamentos=[nfe.Pagamento("pix", D("419.90"))])
    doc = montar_valido(v)
    d1, d2_ = doc.findall(".//n:det", NS)
    frete1, frete2 = D(t(d1, ".//n:prod/n:vFrete")), D(t(d2_, ".//n:prod/n:vFrete"))
    assert frete1 + frete2 == D("20.00")
    op1, op2 = D("300.00") + frete1, D("99.90") + frete2
    assert D(t(d1, ".//n:ICMS00/n:vBC")) == op1
    assert D(t(d1, ".//n:ICMS00/n:vICMS")) == (op1 * D("0.18")).quantize(D("0.01"))
    assert D(t(d1, ".//n:ICMS00/n:vFCP")) == (op1 * D("0.02")).quantize(D("0.01"))
    bc2 = (op2 * (100 - D("33.33")) / 100).quantize(D("0.01"))
    assert D(t(d2_, ".//n:ICMS20/n:vBC")) == bc2 and t(d2_, ".//n:ICMS20/n:pRedBC") == "33.3300"
    assert D(t(d2_, ".//n:ICMS20/n:vICMS")) == (bc2 * D("0.12")).quantize(D("0.01"))
    assert D(t(d1, ".//n:PISAliq/n:vPIS")) == (op1 * D("0.0065")).quantize(D("0.01"))
    assert D(t(d2_, ".//n:COFINSAliq/n:vCOFINS")) == (op2 * D("0.03")).quantize(D("0.01"))
    tot = doc.find(".//n:ICMSTot", NS)
    soma = lambda tag: sum(D(x.text) for x in doc.iterfind(f".//n:det//n:{tag}", NS))  # noqa: E731
    for tag in ("vBC", "vICMS", "vFCP"):
        assert D(t(tot, f"n:{tag}")) == sum(D(x.text) for x in doc.iterfind(f".//n:det//n:ICMS/*/n:{tag}", NS))
    assert D(t(tot, "n:vPIS")) == soma("vPIS") and D(t(tot, "n:vCOFINS")) == soma("vCOFINS")
    assert D(t(tot, "n:vNF")) == D("419.90")  # ICMS e PIS/Cofins estão dentro do preço


def test_pis_cofins_sem_incidencia_e_outras():
    v = vn(itens=[item("40", cst_pis="06", aliquota_pis=D(0), cst_cofins="99", aliquota_cofins=D(0))])
    doc = montar_valido(v)
    assert t(doc, ".//n:PISNT/n:CST") == "06" and t(doc, ".//n:COFINSOutr/n:CST") == "99"
    assert t(doc, ".//n:ICMSTot/n:vPIS") == "0.00"


@pytest.mark.parametrize("campos,trecho", [
    ({"cst_icms": "10"}, "ST calculada"), ({"cst_icms": "51"}, "diferimento"), ({"cst_icms": "70"}, "ST"),
    ({"cst_icms": ""}, "cst_icms"), ({"aliquota_icms": D(0)}, "aliquota_icms"),
    ({"cst_icms": "20"}, "reducao_bc_icms"), ({"cst_pis": ""}, "cst_pis"), ({"aliquota_cofins": D(0)}, "aliquota_cofins"),
    ({"cst_icms": "40", "aliquota_icms": D(0), "aliquota_fcp": D("2")}, "aliquota_fcp"),
])
def test_tributacao_fora_do_escopo_ou_incompleta_e_recusada(campos, trecho):
    with pytest.raises(nfe.NfeInvalida) as e:
        nfe.montar(vn(itens=[item(**({"cst": campos.pop("cst_icms")} if "cst_icms" in campos else {}), **campos)]))
    assert trecho in str(e.value)


def test_interestadual_para_nao_contribuinte_pede_difal_e_e_recusada():
    dest = nfe.Destinatario("52998224725", "Consumidor", END_SC)  # CPF, outra UF (emitente no RJ)
    with pytest.raises(nfe.NfeInvalida) as e:
        nfe.montar(vn(destinatario=dest, itens=[item("00")]))
    assert "DIFAL" in str(e.value)
    # para contribuinte de outra UF (com IE) pode, com CFOP 6xxx
    montar_valido(vn(itens=[item("00", cfop="6102")]))
    assert END_E.uf == "RJ"


def test_consumidor_final_da_mesma_uf_pode():
    dest = nfe.Destinatario("52998224725", "Consumidor", END_RJ_CLIENTE)
    doc = montar_valido(vn(destinatario=dest, itens=[item("00")]))
    assert t(doc, ".//n:ide/n:indFinal") == "1" and t(doc, ".//n:ide/n:idDest") == "1"
