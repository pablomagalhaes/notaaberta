"""Envio da nota por e-mail: validação do endereço, montagem da mensagem e a rota da conta (SMTP falso)."""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_conta_web import ENV, _api, app  # noqa: F401  (fixture)
from test_contas import CNPJ, SENHA, fazer_pfx
from test_emissor import SefinFalsa, ok

import conta_web
import email_nota
from contas import Erro


@pytest.mark.parametrize("ruim", ["", "sem-arroba", "a@b", "a@b.com, c@d.com", "a@b.com\r\nBcc: x@y.com", "a b@c.com"])
def test_email_invalido_ou_com_cabecalho_injetado_e_recusado(ruim):
    with pytest.raises(Erro) as e:
        email_nota.validar(ruim)
    assert e.value.codigo == "email_invalido"


def test_mensagem_tem_anexos_reply_to_e_assunto_sem_quebra_de_linha():
    msg = email_nota.montar(de="Oficina <nota@notaaberta.com.br>", para="cliente@exemplo.com", responder_para="dono@exemplo.com",
                            assunto="NFS-e nº 1\r\nBcc: x@y.com", texto="Olá",
                            anexos=[("n.pdf", b"%PDF", "application/pdf"), ("n.xml", b"<x/>", "application/xml")])
    assert msg["Reply-To"] == "dono@exemplo.com" and "\n" not in msg["Subject"] and msg["Bcc"] is None
    assert [a.get_filename() for a in msg.iter_attachments()] == ["n.pdf", "n.xml"]


def test_remetente_leva_o_nome_da_empresa_e_o_endereco_do_sistema():
    de = email_nota.remetente({"NOTA_EMAIL_DE": "Nota Aberta <nota@notaaberta.com.br>"}, 'Lava "Rápido" <LTDA>')
    assert de.endswith("<nota@notaaberta.com.br>") and "<LTDA>" not in de


def _empresa_com_nota(app):
    _, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Lava Rápido", "municipio_ibge": 4205407})
    _api(app, "POST", f"/conta/empresas/{emp['id']}/certificado", {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    SefinFalsa.roteiro = [ok()]
    _, nota = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas",
                   {"codigo_servico": "010101", "descricao": "Lavagem\nContrato: 1/2025", "valor": "350,00",
                    "tomador": {"documento": "11222333000181", "nome": "Cliente", "email": "cliente@exemplo.com"}})
    assert nota["status"] == "emitida"
    return emp, nota


def test_sem_smtp_configurado_o_envio_e_503_e_o_painel_esconde_o_botao(app):
    emp, nota = _empresa_com_nota(app)
    st, corpo = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas/{nota['id']}/email", {})
    assert st == 503 and corpo["erro"]["codigo"] == "email_desligado"
    assert _api(app, "GET", "/conta/eu")[1]["email_ativo"] is False


def test_envia_pdf_e_xml_ao_email_do_tomador_com_resposta_para_o_dono(app, monkeypatch):
    monkeypatch.setitem(ENV, "NOTA_SMTP_HOST", "smtp.falso")
    monkeypatch.setitem(ENV, "NOTA_EMAIL_DE", "Nota Aberta <nota@notaaberta.com.br>")
    enviados = []
    monkeypatch.setattr(email_nota, "enviar", lambda env, msg: enviados.append(msg))
    monkeypatch.setattr(conta_web, "danfse", lambda xml, env: b"%PDF-falso")
    emp, nota = _empresa_com_nota(app)
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas/{nota['id']}/email", {})
    assert st == 200 and r == {"enviado": True, "para": "cliente@exemplo.com"}
    msg = enviados[0]
    assert msg["To"] == "cliente@exemplo.com" and msg["Reply-To"] == "ana@exemplo.com"
    assert "Lava Rápido" in msg["From"] and "TESTE" in msg["Subject"]
    assert sorted(a.get_content_type() for a in msg.iter_attachments()) == ["application/pdf", "application/xml"]
    # Outro endereço, escolhido na hora
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas/{nota['id']}/email", {"para": "financeiro@cliente.com"})
    assert st == 200 and enviados[1]["To"] == "financeiro@cliente.com"


def test_nota_de_outra_empresa_ou_inexistente_nao_sai_por_email(app, monkeypatch):
    monkeypatch.setitem(ENV, "NOTA_SMTP_HOST", "smtp.falso")
    monkeypatch.setitem(ENV, "NOTA_EMAIL_DE", "nota@notaaberta.com.br")
    monkeypatch.setattr(email_nota, "enviar", lambda env, msg: pytest.fail("não devia enviar"))
    emp, _ = _empresa_com_nota(app)
    st, corpo = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas/nfs_nao_existe/email", {"para": "a@b.com"})
    assert st == 404


def test_nfe_sai_por_email_com_danfe_e_xml(app, monkeypatch):
    from test_nfe import CADASTRO, PEDIDO, SefazFalsa, aut
    monkeypatch.setitem(ENV, "NOTA_SMTP_HOST", "smtp.falso")
    monkeypatch.setitem(ENV, "NOTA_EMAIL_DE", "nota@notaaberta.com.br")
    enviados = []
    monkeypatch.setattr(email_nota, "enviar", lambda env, msg: enviados.append(msg))
    monkeypatch.setattr(conta_web, "danfe", lambda xml: b"%PDF-danfe")
    SefazFalsa.roteiro, SefazFalsa.enviadas, SefazFalsa.consultas, SefazFalsa.autorizadas = [aut("9")], [], [], {}
    _, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Loja", "municipio_ibge": 3304557})
    _api(app, "POST", f"/conta/empresas/{emp['id']}/certificado", {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    _api(app, "PUT", f"/conta/empresas/{emp['id']}/nfe/cadastro", CADASTRO)
    _, nota = _api(app, "POST", f"/conta/empresas/{emp['id']}/nfe", PEDIDO)
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/nfe/{nota['id']}/email", {"para": "compras@cliente.com"})
    assert st == 200 and enviados[0]["To"] == "compras@cliente.com" and "NF-e nº" in enviados[0]["Subject"]
    assert [a.get_filename() for a in enviados[0].iter_attachments()] == [f"{nota['chave']}-nfe.pdf", f"{nota['chave']}-nfe.xml"]
