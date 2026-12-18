"""NFC-e modelo 65: XML (QR-Code v2 com CSC e v3 sem CSC, consumidor opcional, homologação), mapa das 27 UFs, e o
emissor (tabelas e numeração próprias, CSC cifrado, sem carta de correção) com a SEFAZ falsa da NF-e."""
from __future__ import annotations

import hashlib
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

lxml = pytest.importorskip("lxml.etree")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_contas import CNPJ, MESTRA, SENHA, fazer_pfx
from test_nfe import CADASTRO, END_E, END_SC, N, QUANDO, SefazFalsa, aut, arvore

import contas
import emissor_nfce
import nfe

CSC = "ABCDEF1234567890ABCDEF1234567890"


def venda(**kw) -> nfe.Venda:
    base = {"emitente": nfe.Emitente(CNPJ, "LAVA JATO LTDA", "16445924", "simples", END_E), "destinatario": None,
            "itens": [nfe.Item("CERA1", "Cera automotiva", "34052000", D(1), D("45.00"))],
            "pagamentos": [nfe.Pagamento("pix", D("45.00"))], "serie": 1, "numero": 7, "producao": True,
            "emitida_em": QUANDO, "cnf": "12345678", "modelo": "65", "csc_id": "000001", "csc": CSC}
    base.update(kw)
    return nfe.Venda(**base)


def test_nfce_sai_modelo_65_presencial_cupom_e_sem_destinatario():
    chave, xml = nfe.montar(venda())
    r = arvore(xml)
    assert chave[20:22] == "65" and nfe.dv_mod11(chave[:43]) == chave[-1]
    ide = r.find("n:infNFe/n:ide", N)
    assert [ide.findtext(f"n:{t}", namespaces=N) for t in ("mod", "tpImp", "indFinal", "indPres", "idDest")] == \
        ["65", "4", "1", "1", "1"]
    assert ide.find("n:indIntermed", N) is None and r.find("n:infNFe/n:dest", N) is None
    assert r.findtext("n:infNFe/n:transp/n:modFrete", namespaces=N) == "9"
    assert r.findtext(".//n:detPag/n:card/n:tpIntegra", namespaces=N) == "2"  # PIX leva o grupo card


def test_qrcode_v2_em_producao_tem_o_hash_sha1_do_csc_e_fica_fora_do_infnfe_antes_da_assinatura():
    chave, xml = nfe.montar(venda())
    assert xml.index("</infNFe><infNFeSupl>") > 0 and xml.endswith("</infNFeSupl></NFe>")
    qr = arvore(xml).findtext("n:infNFeSupl/n:qrCode", namespaces=N)
    pre = f"{chave}|2|1|1"
    assert qr.endswith(f"?p={pre}|{hashlib.sha1((pre + CSC).encode()).hexdigest().upper()}")
    assert qr.startswith(nfe.SERVIDORES_NFCE["qrcode"]["RJ"]["producao"]["url"])
    assert arvore(xml).findtext("n:infNFeSupl/n:urlChave", namespaces=N) == nfe.SERVIDORES_NFCE["url_chave"]["RJ"]["producao"]
    from cryptography.hazmat.primitives.serialization import pkcs12
    chave_priv, cert, _ = pkcs12.load_key_and_certificates(fazer_pfx(), SENHA.encode())
    assinado = nfe.assinar(xml, chave_priv, cert)
    assert lxml.QName(arvore(assinado)[2]).localname == "Signature"  # infNFe, infNFeSupl, Signature


def test_qrcode_v3_em_homologacao_dispensa_csc_e_troca_descricao_e_nome():
    dest = nfe.Destinatario("11144477735", "Ana", None)
    chave, xml = nfe.montar(venda(producao=False, csc_id="", csc="", destinatario=dest))
    r = arvore(xml)
    assert r.findtext("n:infNFeSupl/n:qrCode", namespaces=N).endswith(f"?p={chave}|3|2")
    assert r.findtext(".//n:det/n:prod/n:xProd", namespaces=N) == nfe.XPROD_HOMOLOGACAO
    assert r.findtext("n:infNFe/n:dest/n:CPF", namespaces=N) == "11144477735"
    assert r.findtext("n:infNFe/n:dest/n:xNome", namespaces=N) == nfe.XNOME_HOMOLOGACAO
    assert r.find("n:infNFe/n:dest/n:enderDest", N) is None
    assert r.findtext("n:infNFe/n:dest/n:indIEDest", namespaces=N) == "9"


def test_producao_sem_csc_onde_a_uf_pede_v2_e_recusada_antes_da_sefaz():
    with pytest.raises(nfe.NfeInvalida, match="CSC"):
        nfe.montar(venda(csc_id="", csc=""))


def test_nfce_recusa_venda_fora_da_uf_cfop_6_e_contribuinte():
    with pytest.raises(nfe.NfeInvalida, match="dentro da UF"):
        nfe.montar(venda(destinatario=nfe.Destinatario("07954480000179", "Cliente", END_SC)))
    with pytest.raises(nfe.NfeInvalida, match="CFOP"):
        nfe.montar(venda(itens=[nfe.Item("A", "Cera", "34052000", D(1), D("45.00"), cfop="6102")]))
    with pytest.raises(nfe.NfeInvalida, match="inscrição estadual"):
        nfe.montar(venda(destinatario=nfe.Destinatario("07954480000179", "Cliente", None, ie="123456")))


def test_toda_uf_tem_autorizadora_qrcode_e_url_de_consulta_nos_dois_ambientes():
    for uf in nfe.CUF:
        for producao in (True, False):
            for servico in ("status", "autorizacao", "consulta", "evento", "inutilizacao"):
                assert nfe.url(uf, producao, servico, "65").startswith("https://")
            amb = "producao" if producao else "homologacao"
            assert nfe.SERVIDORES_NFCE["qrcode"][uf][amb]["versao"] in ("2", "3")
            assert nfe.SERVIDORES_NFCE["url_chave"][uf][amb].startswith("http")
    assert nfe.autorizadora("RJ", "65") == "SVRS" and "nfce" in nfe.url("RJ", True, "autorizacao", "65")


def test_inutilizacao_da_nfce_leva_o_modelo_65_no_id():
    xml = nfe.montar_inutilizacao(nfe.Inutilizacao(uf="RJ", cnpj=CNPJ, producao=False, serie=1, inicio=3, fim=4,
                                                   justificativa="numero pulado por falha", quando=QUANDO, modelo="65"))
    assert f"{CNPJ}65001000000003000000004" in xml and "<mod>65</mod>" in xml


# --------------------------------------------------------------------------------------------- emissor

PEDIDO = {"ref": "venda-1", "itens": [{"codigo": "CERA1", "descricao": "Cera", "ncm": "34052000", "quantidade": "1",
                                       "valor_unitario": "45,00"}], "forma_pagamento": "debito"}


@pytest.fixture()
def amb(tmp_path):
    SefazFalsa.roteiro, SefazFalsa.enviadas, SefazFalsa.consultas, SefazFalsa.autorizadas = [], [], [], {}
    c = contas.Contas(tmp_path / "n.db", b"s" * 32)
    u = c.entrar_google({"sub": "g", "email": "a@b.com", "verificado": True})
    e = c.cadastrar_empresa(u["id"], CNPJ, "Empresa", 3304557, "simples")
    c.guardar_certificado(u["id"], e["id"], fazer_pfx(), SENHA, MESTRA)
    em = emissor_nfce.EmissorNfce(c, producao=True, fabrica_sefaz=SefazFalsa)
    return c, em, u["id"], e["id"]


def test_cadastro_diz_onde_falta_csc_e_guarda_o_csc_cifrado_sem_devolver(amb):
    c, em, u, e = amb
    cad = em.salvar_cadastro(u, e, CADASTRO)
    assert cad["pronto"] and cad["csc_faltando"] == ["producao"] and cad["uf"] == "RJ"
    cad = em.salvar_cadastro(u, e, {"csc_id_producao": "000001", "csc_producao": CSC}, mestra=MESTRA)
    assert cad["csc_faltando"] == [] and cad["csc_id_producao"] == "000001" and CSC not in str(cad)
    assert CSC.encode() not in b"".join(bytes(r[0]) for r in c.bd.execute("select cifrado from nfce_csc"))
    with pytest.raises(contas.Erro, match="CSC"):
        em.salvar_cadastro(u, e, {"csc_id_producao": "x", "csc_producao": "curto"}, mestra=MESTRA)


def test_emite_em_producao_com_qrcode_do_csc_e_numeracao_separada_da_nfe(amb):
    c, em, u, e = amb
    em.salvar_cadastro(u, e, CADASTRO | {"csc_id_producao": "1", "csc_producao": CSC}, mestra=MESTRA)
    SefazFalsa.roteiro = [aut("555")]
    n = em.emitir(u, e, PEDIDO | {"ambiente": "producao"}, limite_mes=None, mestra=MESTRA)
    assert n["status"] == "emitida" and n["numero"] == 1 and n["chave"][20:22] == "65"
    enviado = SefazFalsa.enviadas[0]
    assert "<tPag>04</tPag><vPag>45.00</vPag><card><tpIntegra>2</tpIntegra></card>" in enviado and "|2|1|1|" in enviado
    assert c.bd.execute("select count(*) from nfce_notas").fetchone()[0] == 1
    import emissor_nfe
    assert emissor_nfe.EmissorNfe(c, producao=True, fabrica_sefaz=SefazFalsa).notas(u, e) == []  # a NF-e não vê a NFC-e
    assert em.emitir(u, e, PEDIDO | {"ambiente": "producao"}, limite_mes=None, mestra=MESTRA)["id"] == n["id"]


def test_teste_emite_sem_csc_com_qrcode_v3(amb):
    _, em, u, e = amb
    em.salvar_cadastro(u, e, CADASTRO)
    SefazFalsa.roteiro = [aut()]
    n = em.emitir(u, e, PEDIDO | {"destinatario": {"documento": "111.444.777-35"}}, limite_mes=None, mestra=MESTRA)
    assert n["status"] == "emitida" and "|3|2" in SefazFalsa.enviadas[0] and "<CPF>11144477735</CPF>" in SefazFalsa.enviadas[0]


def test_producao_sem_csc_vira_recusa_explicada_e_devolve_o_numero(amb):
    _, em, u, e = amb
    em.salvar_cadastro(u, e, CADASTRO)
    with pytest.raises(contas.Erro) as erro:
        em.emitir(u, e, PEDIDO | {"ambiente": "producao"}, limite_mes=None, mestra=MESTRA)
    # 409 antes de criar nota: diz o que falta e onde gravar (integração por API sabe o que pedir ao cliente)
    assert erro.value.status == 409 and erro.value.codigo == "csc_faltando" and "CSC" in erro.value.mensagem
    assert erro.value.detalhes["faltando"] == ["csc_id_producao", "csc_producao"]
    assert erro.value.detalhes["completar"]["rota"].endswith("/nfce/cadastro")
    assert SefazFalsa.enviadas == [] and em.cadastro(u, e)["proximo_producao"] == 1 and em.notas(u, e) == []


def test_nfce_nao_tem_carta_de_correcao(amb):
    _, em, u, e = amb
    with pytest.raises(contas.Erro, match="carta de correção"):
        em.corrigir(u, e, "x", correcao="qualquer coisa aqui", mestra=MESTRA)
