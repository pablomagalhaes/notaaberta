"""Chave por loja (empresa) e webhooks assinados: rotas pela porta HTTP de verdade, entrega num receptor local de verdade."""
from __future__ import annotations

import base64
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AQUI))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_conta_web import _req
from test_contas import CNPJ, MESTRA, SENHA, fazer_pfx
from test_emissor import SefinFalsa, ok
from test_servidor import _subir

import conta_web
import contas
import emissor
import planos
import sefin
import servidor
import webhooks
from contas import Erro

ENV = {"NOTA_CHAVE_MESTRA": base64.b64encode(MESTRA).decode(), "NOTA_WEBHOOK_LOCAL": "1"}
LISTA = [{"id": "gratis", "nome": "Grátis", "preco_mes": 0, "notas_mes": None, "empresas": None, "teste_dias": 0,
          "destaques": [], "link_pagar": ""}]
OUTRO_CNPJ = "11222333000181"


class Receptor(BaseHTTPRequestHandler):
    recebidos: list = []
    respostas: list = []  # status a devolver, em ordem; vazio = 200

    def do_POST(self):
        corpo = self.rfile.read(int(self.headers["Content-Length"]))
        Receptor.recebidos.append({"cab": {k.lower(): v for k, v in self.headers.items()}, "corpo": corpo})
        status = Receptor.respostas.pop(0) if Receptor.respostas else 200
        self.send_response(status)
        if status in (301, 302):
            self.send_header("Location", "http://127.0.0.1:1/")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_):
        pass


@pytest.fixture()
def receptor():
    Receptor.recebidos, Receptor.respostas = [], []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Receptor)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/ganchos/nota"
    srv.shutdown()


@pytest.fixture()
def app(tmp_path, monkeypatch):
    SefinFalsa.roteiro, SefinFalsa.emitidas, SefinFalsa.enviadas = [], {}, []
    relogio = {"t": 1_800_000_000.0}
    c = contas.Contas(tmp_path / "n.db", b"s" * 32)
    wh = webhooks.Webhooks(c, env=ENV, relogio=lambda: relogio["t"])
    conta = conta_web.Conta(c, base="https://teste", env=ENV, webhooks=wh,
                            planos=planos.Planos(LISTA, consultar=lambda email: []),
                            emissor=emissor.Emissor(c, producao=False, fabrica_sefin=SefinFalsa,
                                                    classificar=lambda *a: {"cst": "000", "cclass_trib": "000001",
                                                                            "cind_op": "100301"}))
    monkeypatch.setattr(servidor, "CONTA", conta)
    monkeypatch.setattr(servidor, "TETO", servidor.Teto(1000))
    srv = _subir(servidor.Porta)
    u = c.entrar_google({"sub": "g1", "email": "ana@exemplo.com", "verificado": True})
    yield {"url": f"http://127.0.0.1:{srv.server_port}", "c": c, "u": u, "chave": c.criar_chave(u["id"], "conta"),
           "wh": wh, "relogio": relogio}
    srv.shutdown()


def _api(app, metodo, caminho, corpo=None, chave=None):
    return _req(app["url"] + caminho, metodo, corpo, {"Authorization": f"Bearer {chave or app['chave']}"})[:2]


def _empresa_com_certificado(app):
    _, emp = _api(app, "POST", "/conta/empresas", {"cnpj": CNPJ, "razao": "Lava Jato A", "municipio_ibge": 3301009})
    _api(app, "POST", f"/conta/empresas/{emp['id']}/certificado",
         {"pfx_base64": base64.b64encode(fazer_pfx()).decode(), "senha": SENHA})
    return emp


NOTA = {"codigo_servico": "010101", "descricao": "Lavagem completa", "valor": "80,00", "ref": "os-1"}


# ------------------------------------------------------------------ chave por loja


def test_chave_da_loja_so_enxerga_a_propria_empresa(app):
    a = _empresa_com_certificado(app)
    _, b = _api(app, "POST", "/conta/empresas", {"cnpj": OUTRO_CNPJ, "razao": "Lava Jato B", "municipio_ibge": 3301009})
    st, criada = _api(app, "POST", "/conta/chaves", {"nome": "loja A", "empresa_id": a["id"]})
    assert st == 201 and criada["empresa_id"] == a["id"]
    loja = criada["chave"]

    st, eu = _api(app, "GET", "/conta/eu", chave=loja)
    assert st == 200 and [e["id"] for e in eu["empresas"]] == [a["id"]] and "chaves" not in eu
    SefinFalsa.roteiro = [ok()]
    st, nota = _api(app, "POST", f"/conta/empresas/{a['id']}/notas", NOTA, chave=loja)
    assert st == 201 and nota["status"] == "emitida"

    for metodo, caminho, corpo in (("GET", f"/conta/empresas/{b['id']}", None),
                                   ("POST", f"/conta/empresas/{b['id']}/notas", NOTA),
                                   ("POST", "/conta/empresas", {"cnpj": "00000000000191", "razao": "X", "municipio_ibge": 3301009}),
                                   ("POST", "/conta/chaves", {"nome": "outra"}),
                                   ("PUT", "/conta/webhook", {"url": "https://exemplo.com/x"}),
                                   ("GET", "/conta/webhook", None)):
        st, corpo_r = _api(app, metodo, caminho, corpo, chave=loja)
        assert st == 403 and corpo_r["erro"]["codigo"] == "chave_restrita", (metodo, caminho)


def test_chave_de_loja_para_empresa_de_outra_conta_e_404(app):
    outra = app["c"].entrar_google({"sub": "g2", "email": "bia@exemplo.com", "verificado": True})
    emp = app["c"].cadastrar_empresa(outra["id"], OUTRO_CNPJ, "Da Bia", 3301009)
    st, corpo = _api(app, "POST", "/conta/chaves", {"nome": "x", "empresa_id": emp["id"]})
    assert st == 404 and corpo["erro"]["codigo"] == "empresa_nao_encontrada"


def test_apagar_empresa_nao_deixa_chave_de_loja_orfa_viva(app):
    emp = _empresa_com_certificado(app)
    _, criada = _api(app, "POST", "/conta/chaves", {"nome": "loja", "empresa_id": emp["id"]})
    app["c"].bd.execute("delete from empresas where id = ?", (emp["id"],))
    assert _api(app, "GET", "/conta/eu", chave=criada["chave"])[0] == 401


# ------------------------------------------------------------------ webhook


def test_cadastrar_mostra_segredo_uma_vez_e_banco_nao_guarda_em_claro(app, receptor):
    st, w = _api(app, "PUT", "/conta/webhook", {"url": receptor})
    assert st == 200 and w["segredo"].startswith("whsec_") and "nfse.emitida" in w["eventos"]
    st, visto = _api(app, "GET", "/conta/webhook")
    assert st == 200 and visto["webhook"]["url"] == receptor and w["segredo"] not in json.dumps(visto)
    linha = app["c"].bd.execute("select * from webhooks").fetchone()
    assert w["segredo"].encode() not in b"".join(v if isinstance(v, bytes) else str(v).encode() for v in tuple(linha))


def test_emitir_nota_entrega_evento_assinado_que_o_cliente_confere(app, receptor):
    _, w = _api(app, "PUT", "/conta/webhook", {"url": receptor})
    emp = _empresa_com_certificado(app)
    SefinFalsa.roteiro = [ok()]
    _api(app, "POST", f"/conta/empresas/{emp['id']}/notas", NOTA)
    assert app["wh"].processar_pendentes() == 1
    [r] = Receptor.recebidos
    evento = json.loads(r["corpo"])
    assert evento["evento"] == "nfse.emitida" and r["cab"]["x-nota-evento"] == "nfse.emitida"
    assert evento["dados"]["empresa_id"] == emp["id"] and evento["dados"]["nota"]["ref"] == "os-1"
    assert evento["dados"]["nota"]["status"] == "emitida" and r["cab"]["x-nota-id"] == evento["id"]
    ts = r["cab"]["x-nota-timestamp"]
    assert webhooks.verificar(w["segredo"], ts, r["corpo"], r["cab"]["x-nota-assinatura"], agora=float(ts))
    assert not webhooks.verificar("whsec_errado", ts, r["corpo"], r["cab"]["x-nota-assinatura"], agora=float(ts))
    assert not webhooks.verificar(w["segredo"], ts, r["corpo"] + b" ", r["cab"]["x-nota-assinatura"], agora=float(ts))
    # receita do Python da documentação, ao pé da letra
    import hashlib
    import hmac
    esperado = "sha256=" + hmac.new(w["segredo"].encode(), ts.encode() + b"." + r["corpo"], hashlib.sha256).hexdigest()
    assert hmac.compare_digest(esperado, r["cab"]["x-nota-assinatura"])


def test_cancelar_e_recusa_tambem_avisam(app, receptor):
    _api(app, "PUT", "/conta/webhook", {"url": receptor})
    emp = _empresa_com_certificado(app)
    SefinFalsa.roteiro = [ok()]
    _, nota = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas", NOTA)
    st, c = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas/{nota['id']}/cancelar",
                 {"motivo": "Serviço não foi prestado"})
    assert st == 200 and c["status"] == "cancelada"
    SefinFalsa.roteiro = [sefin.Resposta(True, 400, {"erros": [{"Codigo": "E0312", "Descricao": "código inválido"}]})]
    st, r = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas", NOTA | {"ref": "os-2"})
    assert r["status"] == "recusada"
    app["wh"].processar_pendentes()
    eventos = [json.loads(r["corpo"])["evento"] for r in Receptor.recebidos]
    assert eventos == ["nfse.emitida", "nfse.cancelada", "nfse.recusada"]


def test_falha_tenta_de_novo_em_30s_e_5min_e_para(app, receptor):
    _api(app, "PUT", "/conta/webhook", {"url": receptor})
    Receptor.respostas = [500, 503, 500, 500]
    app["wh"].disparar(app["u"]["id"], "nfse.emitida", {"empresa_id": "emp_x", "nota": {}})
    rel = app["relogio"]
    assert app["wh"].processar_pendentes() == 1
    rel["t"] += 29
    assert app["wh"].processar_pendentes() == 0
    rel["t"] += 1
    assert app["wh"].processar_pendentes() == 1
    rel["t"] += 299
    assert app["wh"].processar_pendentes() == 0
    rel["t"] += 1
    assert app["wh"].processar_pendentes() == 1
    rel["t"] += 10_000
    assert app["wh"].processar_pendentes() == 0
    [e] = app["wh"].ver(app["u"]["id"])["entregas"]
    assert (e["tentativas"], e["ok"], e["pendente"], e["status_http"]) == (3, False, False, 500)
    assert len(Receptor.recebidos) == 3


def test_segunda_tentativa_com_2xx_encerra(app, receptor):
    _api(app, "PUT", "/conta/webhook", {"url": receptor})
    Receptor.respostas = [500]
    app["wh"].disparar(app["u"]["id"], "nfse.recusada", {"empresa_id": "emp_x", "nota": {}})
    app["wh"].processar_pendentes()
    app["relogio"]["t"] += 30
    app["wh"].processar_pendentes()
    [e] = app["wh"].ver(app["u"]["id"])["entregas"]
    assert (e["tentativas"], e["ok"], e["pendente"]) == (2, True, False)


def test_redirecionamento_nao_e_seguido(app, receptor):
    _api(app, "PUT", "/conta/webhook", {"url": receptor})
    Receptor.respostas = [302]
    st, r = _api(app, "POST", "/conta/webhook/teste")
    assert st == 200 and r["ok"] is False and r["status_http"] == 302 and len(Receptor.recebidos) == 1


def test_teste_responde_na_hora(app, receptor):
    assert _api(app, "POST", "/conta/webhook/teste")[0] == 404
    _api(app, "PUT", "/conta/webhook", {"url": receptor})
    st, r = _api(app, "POST", "/conta/webhook/teste")
    assert st == 200 and r["ok"] is True and json.loads(Receptor.recebidos[0]["corpo"])["evento"] == "teste"


def test_apagar_webhook_cancela_pendentes(app, receptor):
    _api(app, "PUT", "/conta/webhook", {"url": receptor})
    app["wh"].disparar(app["u"]["id"], "nfse.emitida", {"nota": {}})
    assert _api(app, "DELETE", "/conta/webhook") == (200, {"apagado": True})
    assert app["wh"].processar_pendentes() == 0 and Receptor.recebidos == []
    assert app["wh"].disparar(app["u"]["id"], "nfse.emitida", {"nota": {}}) is None


def test_sem_webhook_emitir_continua_normal(app):
    emp = _empresa_com_certificado(app)
    SefinFalsa.roteiro = [ok()]
    st, nota = _api(app, "POST", f"/conta/empresas/{emp['id']}/notas", NOTA)
    assert st == 201 and app["c"].bd.execute("select count(*) from webhook_entregas").fetchone()[0] == 0


# ------------------------------------------------------------------ URL (SSRF)


def _resolver(ip):
    return lambda host, porta, proto=0: [(2, 1, 6, "", (ip, porta))]


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "172.16.0.1", "::1",
                                "fd00::1", "0.0.0.0", "::ffff:127.0.0.1"])
def test_url_que_resolve_para_rede_interna_e_recusada(ip):
    with pytest.raises(Erro) as e:
        webhooks.validar_url("https://interno.exemplo.com/x", {}, resolver=_resolver(ip))
    assert e.value.codigo == "webhook_host_privado"


@pytest.mark.parametrize("url", ["http://exemplo.com/x", "ftp://exemplo.com", "https://user:senha@exemplo.com/",
                                 "https:///x", "javascript:alert(1)"])
def test_url_que_nao_e_https_publica_e_recusada(url):
    with pytest.raises(Erro):
        webhooks.validar_url(url, {}, resolver=_resolver("93.184.216.34"))


def test_url_https_publica_passa():
    assert webhooks.validar_url("https://api.sparkauto.com.br/ganchos", {}, resolver=_resolver("93.184.216.34")).hostname


def test_assinatura_velha_e_recusada_na_verificacao():
    corpo, ts = b'{"a":1}', "1800000000"
    sig = webhooks.assinar("s", ts, corpo)
    assert webhooks.verificar("s", ts, corpo, sig, agora=1_800_000_100)
    assert not webhooks.verificar("s", ts, corpo, sig, agora=1_800_001_000)
