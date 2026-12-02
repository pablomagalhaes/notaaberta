"""Contas com e-mail e senha, uso da API por conta/chave/empresa e painel do admin (/admin), pela porta HTTP."""
from __future__ import annotations

import base64
import http.client
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_contas import CNPJ, MESTRA, SENHA, fazer_pfx
from test_emissor import SefinFalsa, ok
from test_servidor import _subir

import admin
import admin_web
import conta_web
import contas
import emissor
import planos
import servidor
import webhooks
from contas import Erro

ENV = {"NOTA_CHAVE_MESTRA": base64.b64encode(MESTRA).decode(), "NOTA_WEBHOOK_LOCAL": "1"}
LISTA = [{"id": "gratis", "nome": "Grátis", "preco_mes": 0, "notas_mes": None, "empresas": None, "teste_dias": 0,
          "destaques": [], "link_pagar": ""}]
BOA = "cavalo-bateria-grampo"


@pytest.fixture()
def app(tmp_path, monkeypatch):
    SefinFalsa.roteiro, SefinFalsa.emitidas, SefinFalsa.enviadas = [], {}, []
    c = contas.Contas(tmp_path / "n.db", b"s" * 32)
    wh = webhooks.Webhooks(c, env=ENV)
    conta = conta_web.Conta(c, base="https://teste", env=ENV, webhooks=wh,
                            planos=planos.Planos(LISTA, consultar=lambda email: []),
                            emissor=emissor.Emissor(c, producao=False, fabrica_sefin=SefinFalsa,
                                                    classificar=lambda *a: {"cst": "000", "cclass_trib": "000001",
                                                                            "cind_op": "100301"}))
    monkeypatch.setattr(servidor, "CONTA", conta)
    monkeypatch.setattr(servidor, "ADMIN", admin_web.Admin(c, wh))
    monkeypatch.setattr(servidor, "TETO", servidor.Teto(10_000))
    srv = _subir(servidor.Porta)
    yield {"url": f"http://127.0.0.1:{srv.server_port}", "c": c, "conta": conta}
    srv.shutdown()


def _http(app, metodo, caminho, corpo=None, cab=None):
    """Sem seguir redirecionamento, com acesso ao Set-Cookie."""
    u = urlparse(app["url"])
    con = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    dados = json.dumps(corpo).encode() if corpo is not None else None
    con.request(metodo, caminho, body=dados, headers={"Content-Type": "application/json", **(cab or {})})
    r = con.getresponse()
    bruto = r.read()
    cookies = [v for k, v in r.getheaders() if k.lower() == "set-cookie"]
    con.close()
    try:
        corpo_r = json.loads(bruto or b"null")
    except ValueError:
        corpo_r = bruto.decode("utf-8", "replace")
    return r.status, corpo_r, cookies


def _cookie(cookies, nome):
    for c in cookies:
        if c.startswith(nome + "="):
            return c.split(";")[0]
    raise AssertionError(f"sem cookie {nome}: {cookies}")


X = {"X-Nota": "1"}


# ---------------------------------------------------------------- cadastro e login com senha


def test_cadastro_entra_e_painel_reconhece_a_sessao(app):
    st, corpo, ck = _http(app, "POST", "/entrar/cadastro", {"email": "Dono@Loja.com", "senha": BOA, "nome": "Dono"}, X)
    assert st == 201 and corpo["usuario"]["email"] == "dono@loja.com"
    st, eu, _ = _http(app, "GET", "/conta/eu", cab={"Cookie": _cookie(ck, "na_sessao")})
    assert st == 200 and eu["usuario"]["via"] == "senha"
    st, corpo, ck = _http(app, "POST", "/entrar/senha", {"email": "dono@loja.com", "senha": BOA}, X)
    assert st == 200 and _cookie(ck, "na_sessao")


def test_cadastro_recusa_senha_fraca_email_ruim_repetido_e_sem_csrf(app):
    assert _http(app, "POST", "/entrar/cadastro", {"email": "a@b.co", "senha": "curta"}, X)[1]["erro"]["codigo"] == "senha_fraca"
    assert _http(app, "POST", "/entrar/cadastro", {"email": "a@b.co", "senha": "aaaaaaaaaaaa"}, X)[1]["erro"]["codigo"] == "senha_fraca"
    assert _http(app, "POST", "/entrar/cadastro", {"email": "nao-e-email", "senha": BOA}, X)[1]["erro"]["codigo"] == "email_invalido"
    assert _http(app, "POST", "/entrar/cadastro", {"email": "a@b.co", "senha": BOA})[0] == 403  # sem X-Nota
    assert _http(app, "POST", "/entrar/cadastro", {"email": "a@b.co", "senha": BOA}, X)[0] == 201
    assert _http(app, "POST", "/entrar/cadastro", {"email": "A@B.co", "senha": BOA}, X)[1]["erro"]["codigo"] == "email_ja_cadastrado"


def test_senha_errada_trava_depois_de_5_e_mesma_mensagem_para_email_inexistente(app):
    app["c"].cadastrar_com_senha("x@loja.com", BOA)
    r_inexistente = _http(app, "POST", "/entrar/senha", {"email": "ninguem@loja.com", "senha": BOA}, X)
    r_errada = _http(app, "POST", "/entrar/senha", {"email": "x@loja.com", "senha": "errada-errada"}, X)
    assert r_inexistente[:2] == r_errada[:2] == (401, {"erro": {"codigo": "login_invalido", "mensagem": "e-mail ou senha incorretos"}})
    for _ in range(4):
        _http(app, "POST", "/entrar/senha", {"email": "x@loja.com", "senha": "errada-errada"}, X)
    st, corpo, _ = _http(app, "POST", "/entrar/senha", {"email": "x@loja.com", "senha": BOA}, X)
    assert st == 429 and corpo["erro"]["codigo"] == "conta_travada"  # nem a senha certa entra durante a trava


def test_trava_libera_depois_de_15_minutos():
    c = contas.Contas(":memory:", b"s" * 32)
    c.cadastrar_com_senha("y@loja.com", BOA)
    for _ in range(5):
        with pytest.raises(Erro):
            c.entrar_com_senha("y@loja.com", "errada-errada", agora=1000)
    with pytest.raises(Erro) as e:
        c.entrar_com_senha("y@loja.com", BOA, agora=1000 + 60)
    assert e.value.codigo == "conta_travada"
    assert c.entrar_com_senha("y@loja.com", BOA, agora=1000 + 15 * 60 + 1)["email"] == "y@loja.com"


def test_limite_de_tentativas_por_ip(app):
    app["conta"].limite_login = conta_web.Limite(3, 60)
    for _ in range(3):
        _http(app, "POST", "/entrar/senha", {"email": "z@loja.com", "senha": "qualquer-coisa"}, X)
    st, corpo, _ = _http(app, "POST", "/entrar/senha", {"email": "z@loja.com", "senha": "qualquer-coisa"}, X)
    assert st == 429 and corpo["erro"]["codigo"] == "muitas_tentativas"
    # o cabeçalho que o cliente mandar não troca o IP: o servidor sobrescreve x-ip-cliente
    st, _, _ = _http(app, "POST", "/entrar/senha", {"email": "z@loja.com", "senha": "qualquer"}, X | {"X-Ip-Cliente": "9.9.9.9"})
    assert st == 429


def test_senha_guardada_em_scrypt_nunca_em_claro(app):
    app["c"].cadastrar_com_senha("h@loja.com", BOA)
    h = app["c"].bd.execute("select hash from senhas").fetchone()[0]
    assert h.startswith("scrypt$16384$8$1$") and BOA not in h


def test_cadastro_com_senha_nao_se_junta_a_conta_google_do_mesmo_email(app):
    g = app["c"].entrar_google({"sub": "g1", "email": "ana@loja.com", "verificado": True})
    s = app["c"].cadastrar_com_senha("ana@loja.com", BOA)
    assert g["id"] != s["id"]


def test_trocar_senha(app):
    u = app["c"].cadastrar_com_senha("t@loja.com", BOA)
    ck = {"Cookie": f"na_sessao={app['c'].emitir_sessao(u['id'])}"} | X
    assert _http(app, "POST", "/conta/senha", {"atual": "errada-errada", "nova": "outra-senha-boa"}, ck)[0] == 401
    assert _http(app, "POST", "/conta/senha", {"atual": BOA, "nova": "outra-senha-boa"}, ck)[0] == 200
    assert app["c"].entrar_com_senha("t@loja.com", "outra-senha-boa")["id"] == u["id"]


# ---------------------------------------------------------------- uso da API


def _conta_com_loja(app):
    u = app["c"].cadastrar_com_senha("saas@exemplo.com", BOA)
    chave = app["c"].criar_chave(u["id"], "SparkAuto")
    emp = app["c"].cadastrar_empresa(u["id"], CNPJ, "Lava Jato A", 3301009)
    app["c"].guardar_certificado(u["id"], emp["id"], fazer_pfx(), SENHA, MESTRA)
    loja = app["c"].criar_chave(u["id"], "Loja A", emp["id"])
    return u, chave, loja, emp


def test_uso_conta_por_chave_empresa_e_rota_e_cliente_ve_o_proprio(app):
    u, chave, loja, emp = _conta_com_loja(app)
    SefinFalsa.roteiro = [ok()]
    bl = {"Authorization": f"Bearer {loja}"}
    assert _http(app, "POST", f"/conta/empresas/{emp['id']}/notas",
                 {"codigo_servico": "010101", "descricao": "Lavagem", "valor": "80,00", "ref": "os-1"}, bl)[0] == 201
    _http(app, "GET", f"/conta/empresas/{emp['id']}/notas", cab=bl)
    _http(app, "GET", "/conta/empresas/emp_naoexiste/notas", cab={"Authorization": f"Bearer {chave}"})  # 404 conta erro
    st, uso, _ = _http(app, "GET", "/conta/uso", cab={"Authorization": f"Bearer {chave}"})
    assert st == 200
    rotas = {r["rota"]: r for r in uso["por_rota"]}
    assert rotas["nfse.emitir"]["chamadas"] == 1 and rotas["nfse.listar"]["chamadas"] == 2 and rotas["nfse.listar"]["erros"] == 1
    chaves = {k["chave"]: k for k in uso["por_chave"]}
    assert chaves[loja[:12]]["nome"] == "Loja A" and chaves[loja[:12]]["empresa_id"] == emp["id"]
    assert chaves[loja[:12]]["chamadas"] == 2
    [notas] = uso["notas_do_mes"]
    assert (notas["teste"], notas["producao"]) == (1, 0)
    assert [k for k in app["c"].chaves(u["id"]) if k["prefixo"] == loja[:12]][0]["ultimo_uso"]
    # chave de loja não vê o relatório da conta inteira
    assert _http(app, "GET", "/conta/uso", cab=bl)[1]["erro"]["codigo"] == "chave_restrita"


@pytest.mark.parametrize("metodo,caminho,rota", [
    ("POST", "/conta/empresas/emp_x/notas", "nfse.emitir"), ("GET", "/conta/empresas/emp_x/notas", "nfse.listar"),
    ("POST", "/conta/empresas/emp_x/notas/n1/cancelar", "nfse.cancelar"), ("GET", "/conta/empresas/emp_x/notas/n1/pdf", "nfse.pdf"),
    ("POST", "/conta/empresas/emp_x/notas/conferir", "nfse.conferir"), ("POST", "/conta/empresas", "empresa.criar"),
    ("POST", "/conta/empresas/emp_x/certificado", "certificado.post"), ("POST", "/conta/empresas/emp_x/nfe", "nfe.emitir"),
    ("PUT", "/conta/webhook", "webhook.put"), ("POST", "/conta/chaves", "chaves.post")])
def test_nome_da_rota_no_uso(metodo, caminho, rota):
    assert conta_web.rota_de_uso(metodo, caminho) == rota


# ---------------------------------------------------------------- admin


def _entrar_admin(app):
    app["c"].salvar_admin("pablo", BOA)
    st, _, ck = _http(app, "POST", "/admin/entrar", {"usuario": "pablo", "senha": BOA}, X)
    assert st == 200
    c = _cookie(ck, "na_admin")
    assert any("SameSite=Strict" in x and "HttpOnly" in x for x in ck)
    return {"Cookie": c}


def test_admin_ve_contas_uso_e_detalhe(app):
    u, chave, loja, emp = _conta_com_loja(app)
    SefinFalsa.roteiro = [ok()]
    _http(app, "POST", f"/conta/empresas/{emp['id']}/notas",
          {"codigo_servico": "010101", "descricao": "Lavagem", "valor": "80,00", "ref": "os-1"}, {"Authorization": f"Bearer {loja}"})
    ck = _entrar_admin(app)
    st, resumo, _ = _http(app, "GET", "/admin/api/resumo", cab=ck)
    assert st == 200 and resumo["contas"] == 1 and resumo["empresas_com_certificado"] == 1
    assert resumo["chamadas_hoje"] >= 1 and resumo["notas_mes"]["emitidas_teste"] == 1
    st, lista, _ = _http(app, "GET", "/admin/api/contas", cab=ck)
    [c] = lista["contas"]
    assert c["email"] == "saas@exemplo.com" and c["via"] == "senha" and c["empresas"] == 1 and c["chaves"] == 2
    assert c["notas_teste_mes"] == 1 and c["chamadas_7d"] >= 1
    st, det, _ = _http(app, "GET", f"/admin/api/contas/{u['id']}", cab=ck)
    assert st == 200 and det["empresas"][0]["cnpj"] == CNPJ and det["ultimas_notas"][0]["ref"] == "os-1"
    texto = json.dumps(det)
    assert SENHA not in texto and "hash" not in texto and "pfx" not in texto and BOA not in texto


def test_admin_lista_as_empresas_de_todas_as_contas_com_certificado_e_notas(app):
    u, chave, loja, emp = _conta_com_loja(app)
    SefinFalsa.roteiro = [ok()]
    _http(app, "POST", f"/conta/empresas/{emp['id']}/notas",
          {"codigo_servico": "010101", "descricao": "Lavagem", "valor": "80,00", "ref": "os-2"}, {"Authorization": f"Bearer {loja}"})
    ck = _entrar_admin(app)
    st, r, _ = _http(app, "GET", "/admin/api/empresas", cab=ck)
    assert st == 200
    [e] = r["empresas"]
    assert e["cnpj"] == CNPJ and e["conta_email"] == "saas@exemplo.com" and e["usuario_id"] == u["id"]
    assert e["certificado_ate"] and e["chaves"] == 1 and e["chamadas_7d"] >= 1 and e["nfse_teste_mes"] == 1
    assert "pfx" not in json.dumps(r) and _http(app, "GET", "/admin/api/empresas")[0] == 401


def test_admin_suspende_e_a_chave_e_o_login_param(app):
    u, chave, loja, emp = _conta_com_loja(app)
    ck = _entrar_admin(app)
    assert _http(app, "POST", f"/admin/api/contas/{u['id']}/suspender", {"bloqueado": True}, ck)[0] == 403  # sem X-Nota
    st, r, _ = _http(app, "POST", f"/admin/api/contas/{u['id']}/suspender", {"bloqueado": True}, ck | X)
    assert st == 200 and r["usuario"]["bloqueado"] is True
    assert _http(app, "GET", "/conta/eu", cab={"Authorization": f"Bearer {chave}"})[1]["erro"]["codigo"] == "conta_suspensa"
    assert _http(app, "GET", f"/conta/empresas/{emp['id']}/notas", cab={"Authorization": f"Bearer {loja}"})[0] == 403
    assert _http(app, "POST", "/entrar/senha", {"email": "saas@exemplo.com", "senha": BOA}, X)[0] == 403
    _http(app, "POST", f"/admin/api/contas/{u['id']}/suspender", {"bloqueado": False}, ck | X)
    assert _http(app, "GET", "/conta/eu", cab={"Authorization": f"Bearer {chave}"})[0] == 200


def test_admin_sem_sessao_cookie_de_cliente_ou_senha_errada_nao_entra(app):
    app["c"].salvar_admin("pablo", BOA)
    assert _http(app, "GET", "/admin/api/resumo")[0] == 401
    u = app["c"].cadastrar_com_senha("cli@loja.com", BOA)
    sessao_cliente = app["c"].emitir_sessao(u["id"])
    assert _http(app, "GET", "/admin/api/resumo", cab={"Cookie": f"na_admin={sessao_cliente}"})[0] == 401
    assert _http(app, "POST", "/admin/entrar", {"usuario": "pablo", "senha": "errada-errada"}, X)[0] == 401
    # chave de API de cliente também não abre o admin
    chave = app["c"].criar_chave(u["id"], "k")
    assert _http(app, "GET", "/admin/api/resumo", cab={"Authorization": f"Bearer {chave}"})[0] == 401


def test_admin_removido_perde_a_sessao(app):
    ck = _entrar_admin(app)
    assert _http(app, "GET", "/admin/api/eu", cab=ck)[1] == {"admin": "pablo"}
    app["c"].remover_admin("pablo")
    assert _http(app, "GET", "/admin/api/eu", cab=ck)[0] == 401


def test_pagina_do_admin_abre_sem_login_mas_sem_dados(app):
    st, html, _ = _http(app, "GET", "/admin")
    assert st == 200 and "admin.js" in html


def test_admin_cli_cria_troca_lista_e_remove(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("NOTA_DB", str(tmp_path / "a.db"))
    monkeypatch.setenv("NOTA_SEGREDO_SESSAO", "s" * 40)
    senhas = iter([BOA, BOA, "nova-senha-boa", "nova-senha-boa"])
    monkeypatch.setattr(admin.getpass, "getpass", lambda prompt="": next(senhas))
    assert admin.main(["criar", "Pablo"]) == 0
    with pytest.raises(SystemExit):
        admin.main(["criar", "pablo"])
    assert admin.main(["senha", "pablo"]) == 0
    c = contas.Contas(tmp_path / "a.db", b"s" * 40)
    assert c.entrar_admin("pablo", "nova-senha-boa")
    assert admin.main(["listar"]) == 0 and "pablo" in capsys.readouterr().out
    assert admin.main(["remover", "pablo"]) == 0 and c.admins() == []
    assert admin.main([]) == 2


# ---------------------------------------------------------------- cadastro de cliente pelo admin

EMPRESA = {"cnpj": CNPJ, "razao": "Lava Jato do Cliente", "municipio_ibge": 3301009, "regime": "simples"}


def test_admin_cadastra_cliente_com_empresa_e_senha_temporaria_obriga_troca(app):
    ck = _entrar_admin(app) | X
    st, r, _ = _http(app, "POST", "/admin/api/contas", {"email": "Cliente@Loja.com", "nome": "Cliente", "empresa": EMPRESA}, ck)
    assert st == 201 and r["usuario"]["email"] == "cliente@loja.com" and r["empresa"]["cnpj"] == CNPJ
    temporaria = r["senha_temporaria"]
    assert len(temporaria) == 16 and r["usuario"]["trocar_senha"] is True
    # o cliente entra com a temporária: só /conta/eu e a troca funcionam
    st, _, cks = _http(app, "POST", "/entrar/senha", {"email": "cliente@loja.com", "senha": temporaria}, X)
    sess = {"Cookie": _cookie(cks, "na_sessao")}
    st, eu, _ = _http(app, "GET", "/conta/eu", cab=sess)
    assert st == 200 and eu["usuario"]["trocar_senha"] is True
    st, corpo, _ = _http(app, "GET", f"/conta/empresas/{r['empresa']['id']}", cab=sess)
    assert st == 403 and corpo["erro"]["codigo"] == "trocar_senha"
    assert _http(app, "POST", "/conta/senha", {"atual": temporaria, "nova": temporaria}, sess | X)[1]["erro"]["codigo"] == "senha_repetida"
    assert _http(app, "POST", "/conta/senha", {"atual": temporaria, "nova": BOA}, sess | X)[0] == 200
    assert _http(app, "GET", f"/conta/empresas/{r['empresa']['id']}", cab=sess)[0] == 200
    # a temporária não vale mais; a nova sim
    assert _http(app, "POST", "/entrar/senha", {"email": "cliente@loja.com", "senha": temporaria}, X)[0] == 401
    assert _http(app, "POST", "/entrar/senha", {"email": "cliente@loja.com", "senha": BOA}, X)[0] == 200


def test_admin_cadastra_cliente_sem_empresa(app):
    ck = _entrar_admin(app) | X
    st, r, _ = _http(app, "POST", "/admin/api/contas", {"email": "so@conta.com"}, ck)
    assert st == 201 and r["empresa"] is None and app["c"].empresas(r["usuario"]["id"]) == []


@pytest.mark.parametrize("empresa,codigo", [
    (EMPRESA | {"cnpj": "123"}, "cnpj_invalido"), (EMPRESA | {"razao": " "}, "razao_vazia"),
    (EMPRESA | {"municipio_ibge": "abc"}, "municipio_invalido"), (EMPRESA | {"regime": "lucro"}, "regime_invalido"),
])
def test_empresa_invalida_nao_deixa_conta_pela_metade(app, empresa, codigo):
    ck = _entrar_admin(app) | X
    st, r, _ = _http(app, "POST", "/admin/api/contas", {"email": "x@y.com", "empresa": empresa}, ck)
    assert st == 422 and r["erro"]["codigo"] == codigo
    assert app["c"].bd.execute("select count(*) from usuarios").fetchone()[0] == 0


def test_cnpj_de_outra_conta_ou_email_repetido_nao_cria_nada(app):
    dono = app["c"].cadastrar_com_senha("dono@cnpj.com", BOA)
    app["c"].cadastrar_empresa(dono["id"], CNPJ, "Dono", 3301009)
    ck = _entrar_admin(app) | X
    st, r, _ = _http(app, "POST", "/admin/api/contas", {"email": "novo@y.com", "empresa": EMPRESA}, ck)
    assert st == 409 and r["erro"]["codigo"] == "cnpj_de_outra_conta"
    st, r, _ = _http(app, "POST", "/admin/api/contas", {"email": "DONO@cnpj.com"}, ck)
    assert st == 409 and r["erro"]["codigo"] == "email_ja_cadastrado"
    assert app["c"].bd.execute("select count(*) from usuarios").fetchone()[0] == 1


def test_nova_senha_pelo_admin_destrava_exige_troca_e_nao_derruba_as_chaves(app):
    u = app["c"].cadastrar_com_senha("esqueceu@loja.com", BOA)
    chave = app["c"].criar_chave(u["id"], "sistema")
    for _ in range(5):  # travou de tanto errar
        _http(app, "POST", "/entrar/senha", {"email": "esqueceu@loja.com", "senha": "errada-errada"}, X)
    ck = _entrar_admin(app) | X
    st, r, _ = _http(app, "POST", f"/admin/api/contas/{u['id']}/senha", None, ck)
    assert st == 200 and len(r["senha_temporaria"]) == 16
    assert _http(app, "POST", "/entrar/senha", {"email": "esqueceu@loja.com", "senha": BOA}, X)[0] == 401
    assert _http(app, "POST", "/entrar/senha", {"email": "esqueceu@loja.com", "senha": r["senha_temporaria"]}, X)[0] == 200
    assert _http(app, "GET", "/conta/empresas", cab={"Authorization": f"Bearer {chave}"})[0] != 403  # integração segue


def test_nova_senha_em_conta_google_e_rotas_sem_admin(app):
    g = app["c"].entrar_google({"sub": "g7", "email": "g@g.com", "verificado": True})
    ck = _entrar_admin(app) | X
    assert _http(app, "POST", f"/admin/api/contas/{g['id']}/senha", None, ck)[1]["erro"]["codigo"] == "conta_google"
    assert _http(app, "POST", "/admin/api/contas/usu_naoexiste/senha", None, ck)[0] == 404
    assert _http(app, "POST", "/admin/api/contas", {"email": "a@b.com"}, X)[0] == 401  # sem sessão de admin
    assert _http(app, "POST", "/admin/api/contas", {"email": "a@b.com"}, _entrar_admin(app))[0] == 403  # sem X-Nota
