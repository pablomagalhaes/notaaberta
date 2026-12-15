"""Clientes salvos: cadastro por documento, nota emitida salva o tomador, consulta de CNPJ (BrasilAPI falsa)."""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_conta_web import _api, app  # noqa: F401  (fixture)
from test_contas import CNPJ, SENHA, fazer_pfx
from test_emissor import SefinFalsa, ok

import clientes
from contas import Erro

RECEITA = {"cnpj": "01280003000199", "razao_social": "AGUAS DO PARAIBA SA", "descricao_tipo_de_logradouro": "RUA",
           "logradouro": "JOSE ALVES DE AZEVEDO", "numero": "233", "complemento": "", "bairro": "PARQUE ROSARIO",
           "cep": "28025496", "municipio": "CAMPOS DOS GOYTACAZES", "uf": "RJ", "codigo_municipio_ibge": 3301009,
           "email": "Contato@Aguas.com.br", "ddd_telefone_1": "2127379500", "descricao_situacao_cadastral": "ATIVA"}


def test_consulta_de_cnpj_vira_cliente_com_endereco_e_ibge():
    d = clientes.consultar_cnpj("01.280.003/0001-99", buscar=lambda c: RECEITA)
    assert d["nome"] == "AGUAS DO PARAIBA SA" and d["logradouro"] == "RUA JOSE ALVES DE AZEVEDO"
    assert (d["cep"], d["municipio_ibge"], d["uf"], d["email"]) == ("28025496", "3301009", "RJ", "contato@aguas.com.br")


def test_cnpj_com_digito_errado_nem_consulta():
    with pytest.raises(Erro) as e:
        clientes.consultar_cnpj("01280003000198", buscar=lambda c: pytest.fail("não devia consultar"))
    assert e.value.codigo == "cnpj_invalido"


def test_cadastro_por_cpf_ou_cnpj_atualiza_sem_apagar_o_que_ja_tinha(app):
    st, c = _api(app, "PUT", "/conta/clientes", {"documento": "123.456.789-09", "nome": "Maria", "email": "m@x.com"})
    assert st == 200 and c["documento"] == "12345678909"
    st, c2 = _api(app, "PUT", "/conta/clientes", {"documento": "12345678909", "nome": "Maria Silva", "email": ""})
    assert c2["id"] == c["id"] and c2["nome"] == "Maria Silva" and c2["email"] == "m@x.com"
    st, corpo = _api(app, "PUT", "/conta/clientes", {"documento": "123", "nome": "X"})
    assert st == 422
    _, lista = _api(app, "GET", "/conta/clientes")
    assert [x["nome"] for x in lista["clientes"]] == ["Maria Silva"]
    assert _api(app, "DELETE", f"/conta/clientes/{c['id']}")[0] == 200
    assert _api(app, "DELETE", f"/conta/clientes/{c['id']}")[0] == 404


def test_nota_emitida_salva_o_tomador_e_recusada_nao(app):
    _, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Lava Rápido", "municipio_ibge": 4205407})
    _api(app, "POST", f"/conta/empresas/{emp['id']}/certificado", {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    tomador = {"documento": "01280003000199", "nome": "AGUAS DO PARAIBA SA", "email": "nf@aguas.com.br", "cep": "28025496",
               "municipio_ibge": "3301009", "logradouro": "Rua José Alves de Azevedo", "numero": "233", "bairro": "Parque Rosário"}
    SefinFalsa.roteiro = [ok()]
    _, nota = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas",
                   {"codigo_servico": "140501", "descricao": "Lavagem", "valor": "100,00", "tomador": tomador})
    assert nota["status"] == "emitida"
    _, lista = _api(app, "GET", "/conta/clientes")
    assert [(c["documento"], c["bairro"]) for c in lista["clientes"]] == [("01280003000199", "Parque Rosário")]


def test_rota_de_cnpj_usa_a_receita(app, monkeypatch):
    monkeypatch.setattr(clientes, "_brasilapi", lambda c: RECEITA)
    st, d = _api(app, "GET", "/conta/cnpj/01280003000199")
    assert st == 200 and d["nome"] == "AGUAS DO PARAIBA SA"
