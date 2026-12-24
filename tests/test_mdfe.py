"""MDF-e: o XML passa no leiaute oficial (quando MDFE_XSD aponta para os esquemas), a assinatura confere e o ciclo
emitir, encerrar e cancelar funciona contra uma SEFAZ de mentira."""
import base64, datetime as dt, gzip, os, re
from decimal import Decimal

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID

import mdfe
import nfe
from contas import Contas, Erro
from emissor_mdfe import EmissorMdfe
from emissor_nfe import EmissorNfe

XSD = os.environ.get("MDFE_XSD")
CNPJ = "26606153000170"


def certificado():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"TESTE:{CNPJ}")])
    agora = dt.datetime.now(dt.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1)
         .not_valid_before(agora - dt.timedelta(days=1)).not_valid_after(agora + dt.timedelta(days=30)).sign(k, hashes.SHA256()))
    return k, c


def chave_nfe(n):
    base = f"332612{CNPJ}55003{n:09d}1{n:08d}"
    return base + nfe.dv_mod11(base)


def manifesto(**extra):
    d = dict(cnpj=CNPJ, razao="E DOS SANTOS", ie="87265595", serie=1, numero=1, codigo="12345678",
             endereco=nfe.Endereco("Rua A", "10", "Centro", "3301009", "Campos dos Goytacazes", "RJ", "28010000"),
             documentos=[mdfe.Documento(chave_nfe(1), "3205309", "Vitória", "ES", Decimal("2929.00"), "29010000")],
             peso_kg=Decimal("45"), produto="Ar condicionado", placa="abc1d23", tara_kg=1100,
             condutor_nome="Rodrigo Silva", condutor_cpf="52998224725")
    d.update(extra)
    return mdfe.Manifesto(**d)


def validar(xml, esquema):
    if not XSD:
        return
    from lxml import etree
    s = etree.XMLSchema(etree.parse(f"{XSD}/{esquema}"))
    s.assertValid(etree.fromstring(xml.encode()))


def test_xml_no_leiaute_e_assinatura():
    k, c = certificado()
    for extra in ({}, {"documentos": [mdfe.Documento(chave_nfe(i), "3550308", "São Paulo", "SP", Decimal("10")) for i in (1, 2)],
                       "informacoes": "Entrega <urgente> & frágil", "renavam": "12345678901", "capacidade_kg": 650}):
        chave, xml = mdfe.montar(manifesto(**extra))
        assert len(chave) == 44 and chave[20:22] == "58"
        assinado = mdfe.assinar(xml, k, c)
        validar(assinado, "mdfe_v3.00.xsd")
        validar(re.search(r"<rodo>.*</rodo>", assinado).group(0).replace("<rodo>", f'<rodo xmlns="{mdfe.NS}">'),
                "mdfeModalRodoviario_v3.00.xsd")
    if XSD:  # assinatura conferida com o C14N do lxml
        from lxml import etree
        ds = "{http://www.w3.org/2000/09/xmldsig#}"
        r = etree.fromstring(assinado.encode())
        # o c14n do lxml sobre um subelemento repete xmlns=""; reler o pedaço como documento próprio evita isso
        c14n = lambda el: etree.tostring(etree.fromstring(etree.tostring(el)), method="c14n")
        si = c14n(r.find(f"{ds}Signature/{ds}SignedInfo"))
        k.public_key().verify(base64.b64decode(r.findtext(f"{ds}Signature/{ds}SignatureValue")), si, padding.PKCS1v15(), hashes.SHA1())
        h = hashes.Hash(hashes.SHA1()); h.update(c14n(r.find(f"{{{mdfe.NS}}}infMDFe")))
        assert base64.b64encode(h.finalize()).decode() == r.findtext(f"{ds}Signature/{ds}SignedInfo/{ds}Reference/{ds}DigestValue")


def test_percurso():
    assert mdfe.percurso("RJ", "ES") == []
    assert mdfe.percurso("RJ", "BA") in (["ES"], ["MG"])
    assert mdfe.percurso("ES", "SP") in (["RJ"], ["MG"])


@pytest.mark.parametrize("extra", [{"placa": "xx"}, {"condutor_cpf": "11111111111"}, {"tara_kg": 0}, {"peso_kg": Decimal(0)},
                                   {"documentos": []}])
def test_recusas_antes_da_sefaz(extra):
    with pytest.raises(mdfe.MdfeInvalido):
        mdfe.montar(manifesto(**extra))


class SefazDeMentira:
    def __init__(self):
        self.situacao, self.recusa, self.mudo, self.eventos = {}, None, False, []

    def transporte(self, url, corpo, cab):
        if self.mudo:
            return None
        t = corpo.decode()
        dados = re.search(r"<mdfeDadosMsg[^>]*>(.*)</mdfeDadosMsg>", t, re.S).group(1)
        ns = f'xmlns="{mdfe.NS}"'
        if "RecepcaoSinc" in url:
            xml = gzip.decompress(base64.b64decode(dados)).decode()
            validar(xml, "mdfe_v3.00.xsd")
            chave = re.search(r'Id="MDFe(\d{44})"', xml).group(1)
            if self.recusa:
                r = f"<retMDFe {ns}><cStat>{self.recusa}</cStat><xMotivo>Rejeicao</xMotivo></retMDFe>"
            else:
                self.situacao[chave] = "100"
                r = (f"<retMDFe {ns}><cStat>104</cStat><protMDFe versao='3.00'><infProt><chMDFe>{chave}</chMDFe>"
                     "<nProt>933260000000001</nProt><cStat>100</cStat><xMotivo>Autorizado</xMotivo></infProt></protMDFe></retMDFe>")
        elif "Evento" in url:
            validar(dados, "eventoMDFe_v3.00.xsd")
            det = re.search(r"<(ev\w+MDFe)>.*</\1>", dados)
            validar(det.group(0).replace(f"<{det.group(1)}>", f'<{det.group(1)} {ns}>'),
                    f"ev{'Enc' if 'Enc' in det.group(1) else 'Canc'}MDFe_v3.00.xsd")
            chave = re.search(r"<chMDFe>(\d+)</chMDFe>", dados).group(1)
            self.situacao[chave] = "132" if "110112" in dados else "101"
            r = f"<retEventoMDFe {ns}><infEvento><cStat>135</cStat><xMotivo>ok</xMotivo><nProt>933260000000002</nProt></infEvento></retEventoMDFe>"
        else:
            chave = re.search(r"<chMDFe>(\d+)</chMDFe>", dados).group(1)
            r = f"<retConsSitMDFe {ns}><cStat>{self.situacao.get(chave, '217')}</cStat><xMotivo>x</xMotivo></retConsSitMDFe>"
        return f'<soap:Envelope xmlns:soap="{nfe.SOAP12}"><soap:Body>{r}</soap:Body></soap:Envelope>'.encode()


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    c = Contas(tmp_path / "bd.sqlite", b"s" * 32)
    k, cert = certificado()
    pfx = serialization.pkcs12.serialize_key_and_certificates(b"t", k, cert, None, serialization.BestAvailableEncryption(b"x"))
    emp = {"id": "emp_1", "cnpj": CNPJ, "razao": "E DOS SANTOS", "regime": "normal", "municipio_ibge": "3301009"}
    monkeypatch.setattr(c, "empresa", lambda u, e: emp)
    monkeypatch.setattr(c, "abrir_certificado", lambda u, e, m: (pfx, "x"))
    c.bd.execute("pragma foreign_keys = off")
    en = EmissorNfe(c, producao=True)
    monkeypatch.setattr(en, "cadastro", lambda u, e: {"pronto": True, "ie": "87265595", "uf": "RJ", "logradouro": "Rua A",
                        "numero": "10", "bairro": "Centro", "cep": "28010000", "municipio": "Campos dos Goytacazes"})
    sefaz = SefazDeMentira()
    em = EmissorMdfe(c, en, producao=True, fabrica_sefaz=lambda **kw: mdfe.Sefaz(transporte=sefaz.transporte, **kw))
    return c, em, sefaz


def pedido(**extra):
    d = {"ref": "m1", "ambiente": "producao", "peso_kg": "45,5", "produto": "Ar condicionado",
         "veiculo": {"placa": "ABC1D23", "tara_kg": 1100}, "motorista": {"nome": "Rodrigo Silva", "cpf": "529.982.247-25"},
         "notas": [{"chave": chave_nfe(1), "municipio_ibge": "3205309", "municipio": "Vitória", "uf": "ES", "valor": "2929"}]}
    d.update(extra)
    return d


def test_emitir_encerrar_cancelar(ambiente):
    _, em, sefaz = ambiente
    r = em.emitir("u", "emp_1", pedido(), mestra=b"")
    assert (r["status"], r["numero"], r["uf_destino"], r["valor"]) == ("autorizado", 1, "ES", "2929.00")
    assert em.emitir("u", "emp_1", pedido(), mestra=b"")["id"] == r["id"]
    assert em.encerrar("u", "emp_1", r["id"], mestra=b"")["status"] == "encerrado"
    with pytest.raises(Erro):
        em.cancelar("u", "emp_1", r["id"], justificativa="viagem não aconteceu", mestra=b"")
    r2 = em.emitir("u", "emp_1", pedido(ref="m2"), mestra=b"")
    assert r2["numero"] == 2
    assert em.cancelar("u", "emp_1", r2["id"], justificativa="viagem não aconteceu", mestra=b"")["status"] == "cancelado"


def test_recusado_tenta_de_novo_no_mesmo_numero(ambiente):
    _, em, sefaz = ambiente
    sefaz.recusa = "611"
    r = em.emitir("u", "emp_1", pedido(), mestra=b"")
    assert r["status"] == "recusado" and "encerre" in r["erros"][0]["dica"]
    sefaz.recusa = None
    r2 = em.emitir("u", "emp_1", pedido(), mestra=b"")
    assert (r2["status"], r2["id"], r2["numero"]) == ("autorizado", r["id"], 1)


def test_sem_resposta_nao_duplica(ambiente):
    _, em, sefaz = ambiente
    sefaz.mudo = True
    r = em.emitir("u", "emp_1", pedido(), mestra=b"")
    assert r["status"] == "desconhecida"
    sefaz.mudo = False
    r2 = em.emitir("u", "emp_1", pedido(), mestra=b"")
    assert (r2["status"], r2["id"], r2["numero"]) == ("autorizado", r["id"], 1)


def test_damdfe(ambiente):
    pytest.importorskip("brazilfiscalreport")
    from conta_web import damdfe
    _, em, _ = ambiente
    r = em.emitir("u", "emp_1", pedido(), mestra=b"")
    pdf = damdfe(em.xml("u", "emp_1", r["id"])[1])
    assert pdf[:4] == b"%PDF"
    open(os.environ.get("PDF_SAIDA", os.devnull), "wb").write(pdf)


def test_sai_de_outro_estado():
    """Buscar mercadoria no ES e trazer para o RJ: carrega no ES, mas a chave continua da UF da empresa."""
    k, c = certificado()
    chave, xml = mdfe.montar(manifesto(carregamento=nfe.Endereco("", "", "", "3205200", "Vila Velha", "ES", "29100000"),
                                       documentos=[mdfe.Documento(chave_nfe(1), "3301009", "Campos", "RJ", Decimal("10"), "28010000")]))
    assert chave.startswith("33") and "<UFIni>ES</UFIni><UFFim>RJ</UFFim>" in xml and "<xMunCarrega>Vila Velha</xMunCarrega>" in xml
    validar(mdfe.assinar(xml, k, c), "mdfe_v3.00.xsd")


def test_veiculo_em_nome_de_outra_empresa():
    k, c = certificado()
    dono = mdfe.Proprietario("54.608.650/0001-43", "Empresa Dona do Carro Ltda", "12345678", "RJ")
    chave, xml = mdfe.montar(manifesto(proprietario=dono))
    assert "<prop><CNPJ>54608650000143</CNPJ><RNTRC>12345678</RNTRC>" in xml and "<tpProp>2</tpProp></prop><condutor>" in xml
    validar(mdfe.assinar(xml, k, c), "mdfe_v3.00.xsd")
    with pytest.raises(mdfe.MdfeInvalido, match="RNTRC"):
        mdfe.montar(manifesto(proprietario=mdfe.Proprietario("54608650000143", "Dona do Carro", "")))
