"""Integração por API: a empresa diz o que falta para cada tipo de nota, e emitir sem cadastro diz o que completar."""
from __future__ import annotations

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_conta_web import _api, app  # noqa: F401  (fixture)
from test_contas import CNPJ, SENHA, fazer_pfx
from test_nfe import CADASTRO, PEDIDO


def _empresa(app, municipio=3304557):  # Rio de Janeiro: NFC-e pede CSC (QR-Code v2)
    _, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Loja", "municipio_ibge": municipio})
    return emp["id"]


def test_situacao_de_empresa_nova_lista_o_que_falta_e_a_rota(app):
    eid = _empresa(app)
    st, s = _api(app, "GET", f"/conta/empresas/{eid}/situacao")
    assert st == 200 and s["certificado"] is False
    assert s["nfse"] == {"pronto": False, "faltando": ["certificado"],
                         "completar": {"metodo": "POST", "rota": f"/conta/empresas/{eid}/certificado"}}
    assert s["nfe"]["faltando"][:2] == ["certificado", "ie"] and s["nfe"]["completar"]["rota"].endswith("/nfe/cadastro")
    # RJ: o teste da NFC-e usa QR-Code v3 (sem CSC); só a de valor fiscal pede o CSC
    assert {"csc_id_producao", "csc_producao"} <= set(s["nfce"]["faltando"]) and "csc_teste" not in s["nfce"]["faltando"]


def test_situacao_fica_pronta_conforme_o_cadastro_avanca(app):
    eid = _empresa(app)
    _api(app, "POST", f"/conta/empresas/{eid}/certificado", {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    _api(app, "PUT", f"/conta/empresas/{eid}/nfe/cadastro", CADASTRO)
    s = _api(app, "GET", f"/conta/empresas/{eid}/situacao")[1]
    assert s["nfse"]["pronto"] and s["nfe"] == {"pronto": True, "faltando": [], "completar": None}
    assert not s["nfce"]["pronto"] and s["nfce"]["completar"]["rota"].endswith("/nfce/cadastro")


def test_emitir_nfe_sem_cadastro_responde_o_que_falta_e_onde_completar(app):
    eid = _empresa(app)
    _api(app, "POST", f"/conta/empresas/{eid}/certificado", {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    st, r = _api(app, "POST", f"/conta/empresas/{eid}/nfe", PEDIDO)
    assert st == 409 and r["erro"]["codigo"] == "cadastro_nfe_incompleto"
    assert "ie" in r["erro"]["faltando"] and r["erro"]["completar"] == {"metodo": "PUT", "rota": f"/conta/empresas/{eid}/nfe/cadastro"}
