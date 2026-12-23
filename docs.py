"""Documentação da API e do MCP, gerada do código (página /docs e /llms.txt).

Nasceu de um pedido no X (21/11/2026): "tentei acessar o MCP e não deu. E onde está a documentação da API?". O /mcp só
responde a POST (JSON-RPC), então quem abria no navegador via {"erro": "não encontrado"}, e não havia página de API.

Uma fonte só: as ferramentas saem de `mcp.FERRAMENTAS` e `mcp.CONTA_FERRAMENTAS` (o que o servidor MCP de fato
expõe) e as rotas REST de `ROTAS` abaixo, que `tests/test_docs.py` confere contra o roteador de verdade. Documentação
escrita à mão envelhece em silêncio; esta quebra o teste.
"""
from __future__ import annotations

import html
import json

import mcp

# Cadastro de cada empresa, uma vez, por tipo de nota: (nota, o que é preciso, rota que grava). A página e o llms.txt
# mostram a mesma tabela; GET .../situacao diz, para uma empresa, o que ainda falta.
CADASTRO_DOC = [
    ("NFS-e (serviço)", "Empresa (`cnpj`, `razao`, `municipio_ibge`, `regime`) e o certificado A1. Opcionais: "
     "`inscricao_municipal` (se a prefeitura pede) e `regime_especial`.",
     "POST /conta/empresas · POST .../certificado · PATCH /conta/empresas/{empresa_id}"),
    ("NF-e (produto)", "Tudo da NFS-e e mais: `ie` (inscrição estadual, só números), endereço da empresa (`cep`, "
     "`logradouro`, `numero`, `bairro`, `municipio`; `complemento` opcional) e as séries (`serie_teste`, "
     "`serie_producao`, padrão 1). Quem já emite em outro sistema informa `proximo_producao` para continuar a numeração.",
     "PUT /conta/empresas/{empresa_id}/nfe/cadastro"),
    ("NFC-e (cupom)", "Tudo da NF-e (mesma IE e endereço) e mais: série própria e o CSC de cada ambiente, gerado no site da "
     "SEFAZ do estado: `csc_id_teste` + `csc_teste` e `csc_id_producao` + `csc_producao`. O CSC fica cifrado e não volta "
     "na resposta.", "PUT /conta/empresas/{empresa_id}/nfce/cadastro"),
]
ERRO_CADASTRO = ('{"erro": {"codigo": "cadastro_nfe_incompleto", "mensagem": "complete o cadastro da empresa antes da '
                 'primeira nota: falta ie, cep", "faltando": ["ie", "cep"], "completar": {"metodo": "PUT", "rota": '
                 '"/conta/empresas/emp_.../nfe/cadastro"}}}')

# (método, caminho, o que faz). Toda rota aceita `Authorization: Bearer na_...` (chave criada no painel).
ROTAS = [
    ("GET", "/conta/eu", "Sua conta: empresas, plano e chaves de API."),
    ("POST", "/conta/empresas", ("Cadastra uma empresa: cnpj, razao, municipio_ibge, regime (simples, mei ou normal), "
                                 "inscricao_municipal e regime_especial (opcionais).")),
    ("PATCH", "/conta/empresas/{empresa_id}", ("Edita razao, regime (simples, mei ou normal), inscricao_municipal e "
                                               "regime_especial. Vale para as próximas notas; CNPJ e município não mudam.")),
    ("GET", "/conta/empresas/{empresa_id}/situacao", (
        "O que falta para emitir cada tipo de nota desta empresa: `nfse`, `nfe` e `nfce`, cada um com `pronto`, "
        "`faltando` (nomes dos campos) e `completar` (método e rota que grava o que falta). Chame antes da primeira nota.")),
    ("POST", "/conta/empresas/{empresa_id}/certificado", "Sobe o certificado A1: pfx_base64 e senha. Fica cifrado."),
    ("DELETE", "/conta/empresas/{empresa_id}/certificado", "Apaga o certificado do cofre."),
    ("POST", "/conta/empresas/{empresa_id}/notas/conferir", ("Confere a NFS-e sem emitir: devolve pronto, "
                                                              "faltando e perguntar. Não gasta cota nem fala com o governo.")),
    ("POST", "/conta/empresas/{empresa_id}/notas", "Emite a NFS-e. Mesmo `ref` nunca gera segunda nota."),
    ("GET", "/conta/empresas/{empresa_id}/notas", "Lista as NFS-e com status, chave, erros explicados e tributos."),
    ("POST", "/conta/empresas/{empresa_id}/notas/{nota_id}/cancelar", "Cancela a NFS-e (evento 101101): motivo_codigo e motivo."),
    ("GET", "/conta/empresas/{empresa_id}/notas/{nota_id}/pdf", "PDF oficial da NFS-e (DANFSe da Receita)."),
    ("POST", "/conta/empresas/{empresa_id}/notas/{nota_id}/email", (
        "Manda o PDF e o XML da NFS-e ao cliente. Corpo opcional {\"para\": \"cliente@exemplo.com\"}; sem ele, vai "
        "para o e-mail do tomador informado na emissão. A resposta do cliente vai para o e-mail da conta.")),
    ("GET", "/conta/empresas/{empresa_id}/notas/{nota_id}/xml", "XML da NFS-e autorizada pela Sefin (emitida ou cancelada)."),
    ("GET", "/conta/empresas/{empresa_id}/nfe/cadastro", "Cadastro da empresa para NF-e de produto (IE, endereço)."),
    ("PUT", "/conta/empresas/{empresa_id}/nfe/cadastro", "Grava o cadastro de NF-e."),
    ("POST", "/conta/empresas/{empresa_id}/nfe", (
        "Emite a NF-e (modelo 55) de produto. `consumidor_final` (opcional): true quando o cliente compra para uso "
        "próprio, mesmo sendo empresa com IE (material de consumo, equipamento); false quando compra para revender. "
        "Sem o campo vale a IE: com IE, revenda (indFinal 0); sem IE, consumidor final (indFinal 1).")),
    ("GET", "/conta/empresas/{empresa_id}/nfe", "Lista as NF-e."),
    ("GET", "/conta/empresas/{empresa_id}/nfe/{chave}/xml", "XML autorizado da NF-e."),
    ("GET", "/conta/empresas/{empresa_id}/nfe/{chave}/pdf", "DANFE em PDF."),
    ("POST", "/conta/empresas/{empresa_id}/nfe/{nota_id}/email", (
        "Manda o DANFE e o XML da NF-e ao cliente. Corpo opcional {\"para\": \"...\"}; sem ele, vai para o e-mail do "
        "destinatário. Mesma rota em /nfce.")),
    ("POST", "/conta/empresas/{empresa_id}/nfe/{nota_id}/cancelar", ("Cancela a NF-e (evento 110111): `motivo` de 15 a 255 "
                                                                       "caracteres. Prazo da SEFAZ: 24 horas na regra geral.")),
    ("POST", "/conta/empresas/{empresa_id}/nfe/{nota_id}/carta-correcao", (
        "Carta de correção (evento 110110): `correcao` de 15 a 1000 caracteres. Cada carta substitui a anterior (até 20); "
        "não corrige valores, impostos, quantidade, remetente, destinatário nem datas.")),
    ("GET", "/conta/empresas/{empresa_id}/nfe/{nota_id}/eventos", "Cancelamento e cartas de correção da NF-e."),
    ("POST", "/conta/empresas/{empresa_id}/nfe/inutilizar", (
        "Inutiliza números da NF-e que nunca viraram nota: `serie`, `inicio`, `fim`, `justificativa` (15 a 255) e "
        "`ambiente` (teste ou producao). Recusa número de nota emitida, denegada ou cancelada.")),
    ("GET", "/conta/empresas/{empresa_id}/nfe/inutilizacoes", "Inutilizações feitas e os números pulados de cada série."),
    ("GET", "/conta/empresas/{empresa_id}/nfe/inutilizacoes/{id}/xml", "XML da inutilização homologada (ProcInutNFe)."),
    ("GET", "/conta/empresas/{empresa_id}/nfe/{nota_id}/eventos/{evento_id}/xml", "XML do evento registrado (procEventoNFe)."),
    ("GET", "/conta/empresas/{empresa_id}/nfe/{nota_id}/eventos/{evento_id}/pdf", "PDF da carta de correção (DACCE)."),
    ("GET", "/conta/empresas/{empresa_id}/nfce/cadastro", ("Cadastro da NFC-e: o mesmo IE e endereço da NF-e, série da "
                                                          "NFC-e, próximo número e qual ambiente ainda pede CSC.")),
    ("PUT", "/conta/empresas/{empresa_id}/nfce/cadastro", (
        "Grava série, próximo número e o CSC de cada ambiente (`csc_id_producao` + `csc_producao`, `csc_id_teste` + "
        "`csc_teste`), cifrado no cofre. Aceita também IE e endereço.")),
    ("POST", "/conta/empresas/{empresa_id}/nfce", (
        "Emite a NFC-e (modelo 65), venda presencial a consumidor final: itens, pagamentos e `destinatario` opcional "
        "(CPF ou CNPJ). Mesmo `ref` nunca gera segunda nota.")),
    ("GET", "/conta/empresas/{empresa_id}/nfce", "Lista as NFC-e."),
    ("GET", "/conta/empresas/{empresa_id}/nfce/{nota_id}/xml", "XML autorizado da NFC-e (nfeProc)."),
    ("GET", "/conta/empresas/{empresa_id}/nfce/{nota_id}/pdf", "DANFE NFC-e (cupom com QR-Code) em PDF."),
    ("POST", "/conta/empresas/{empresa_id}/nfce/{nota_id}/cancelar", (
        "Cancela a NFC-e (evento 110111): `motivo` de 15 a 255 caracteres. O prazo é o da SEFAZ da UF.")),
    ("POST", "/conta/empresas/{empresa_id}/nfce/inutilizar", "Inutiliza números da NFC-e que nunca viraram nota."),
    ("POST", "/conta/chaves", ("Cria uma chave de API: nome e empresa_id (opcional). Com empresa_id a chave só vale "
                               "para aquela empresa (chave por loja) e não cria empresas, chaves nem webhooks.")),
    ("DELETE", "/conta/chaves/{prefixo}", "Revoga a chave pelo prefixo (os 12 primeiros caracteres)."),
    ("GET", "/conta/uso", ("Uso da API da sua conta: chamadas e erros por dia, por chave e por operação, e notas do mês "
                           "por empresa. `?dias=7|30|90`.")),
    ("PUT", "/conta/webhook", "Cadastra a URL https:// pública do webhook. Devolve o segredo de assinatura uma vez."),
    ("GET", "/conta/webhook", "Mostra o webhook e as últimas entregas (sem o segredo)."),
    ("POST", "/conta/webhook/teste", "Envia um evento `teste` agora e diz se o seu sistema respondeu 2xx."),
    ("DELETE", "/conta/webhook", "Apaga o webhook e cancela as entregas pendentes."),
]

EVENTOS_DOC = ("nfse.emitida, nfse.recusada, nfse.cancelada, nfe.emitida, nfe.recusada, nfe.denegada, nfe.cancelada, nfe.carta_correcao, nfe.inutilizada, nfce.emitida, nfce.recusada, nfce.denegada, nfce.cancelada, nfce.inutilizada "
               "e teste")
VERIFICAR_PY = """import hashlib, hmac
# ts = cabeçalho X-Nota-Timestamp; corpo = bytes crus do POST; assinatura = cabeçalho X-Nota-Assinatura
esperado = "sha256=" + hmac.new(SEGREDO.encode(), ts.encode() + b"." + corpo, hashlib.sha256).hexdigest()
assert hmac.compare_digest(esperado, assinatura)"""
VERIFICAR_JS = """import crypto from "node:crypto";
// Express: app.post("/webhook", express.raw({ type: "application/json" }), handler)
const ts = req.header("X-Nota-Timestamp");
const esperado = "sha256=" + crypto.createHmac("sha256", process.env.SEGREDO)
  .update(ts + ".").update(req.body).digest("hex");
const ok = crypto.timingSafeEqual(Buffer.from(esperado), Buffer.from(req.header("X-Nota-Assinatura") ?? ""))
  && Math.abs(Date.now() / 1000 - Number(ts)) < 300;"""

CALCULADORA = [
    ("POST", "/api/calculadora/regime-geral", "Calcula CBS, IBS e IS de uma operação no motor oficial da Receita."),
    ("GET", "/api/calculadora/dados-abertos/...", "Tabelas oficiais: classificações, alíquotas de referência, versão."),
    ("GET", "/api/calculadora/nfse/situacoes-classificacoes-tributarias?nbs=...&data=...",
     "Classificação CBS/IBS de um NBS (código de serviço)."),
    ("GET", "/api/swagger-ui.html", "Swagger do motor oficial, com todas as rotas de cálculo e exemplos."),
]


def _parametros(schema: dict) -> list[tuple[str, str, bool]]:
    props, obrig = schema.get("properties", {}) or {}, set(schema.get("required", []) or [])
    out = []
    for nome, p in props.items():
        tipo = p.get("type") or ("oneOf" if "oneOf" in p else "")
        desc = p.get("description", "")
        if p.get("enum"):
            desc = (desc + " " if desc else "") + "Valores: " + ", ".join(map(str, p["enum"])) + "."
        out.append((nome, f"{tipo}. {desc}".strip(". ").strip() if desc else str(tipo), nome in obrig))
    return out


def ferramentas() -> list[dict]:
    """Cada ferramenta do MCP com o que a página precisa: precisa de chave? escreve?"""
    out = []
    for f, de_conta in [(f, False) for f in mcp.FERRAMENTAS] + [(f, True) for f in mcp.CONTA_FERRAMENTAS]:
        out.append({"nome": f["name"], "descricao": f.get("description", ""), "chave": de_conta,
                    "escreve": not (f.get("annotations") or {}).get("readOnlyHint", False),
                    "parametros": _parametros(f.get("inputSchema") or {})})
    return out


def _config_json(base: str) -> str:
    return json.dumps({"mcpServers": {"nota-aberta": {"type": "http", "url": f"{base}/mcp",
                                                      "headers": {"Authorization": "Bearer na_SUA_CHAVE"}}}},
                      indent=2, ensure_ascii=False)


def _codigo(texto: str) -> str:
    """`assim` vira <code>assim</code> (o resto escapado): a tabela de cadastro tem nomes de campo no meio da frase."""
    partes = texto.split("`")
    return "".join(f"<code>{html.escape(p)}</code>" if i % 2 else html.escape(p) for i, p in enumerate(partes))


def markdown(base: str) -> str:
    """/llms.txt: a mesma documentação em texto, para agentes de IA lerem."""
    linhas = [
        "# Nota Aberta: API e MCP", "",
        "> Emissor grátis de NFS-e nacional e NF-e (produto), com CBS e IBS da Reforma pelo motor oficial da Receita.",
        "", f"Base: {base}", "", "## MCP", "",
        f"- URL: {base}/mcp (Streamable HTTP: POST com JSON-RPC 2.0; abrir no navegador mostra esta documentação)",
        ("- Ferramentas de cálculo funcionam sem chave. As de conta pedem `Authorization: Bearer na_...`, criada no "
         f"painel ({base}/painel.html, em Chaves de API)."),
        (f"- Claude Code: `claude mcp add --transport http nota-aberta {base}/mcp --header \"Authorization: Bearer "
         "na_SUA_CHAVE\"`"), "",
        "### Ferramentas", ""]
    for f in ferramentas():
        tags = ("precisa de chave" if f["chave"] else "sem chave") + (", escreve" if f["escreve"] else ", só leitura")
        linhas.append(f"- `{f['nome']}` ({tags}): {f['descricao']}")
        for nome, desc, obrig in f["parametros"]:
            linhas.append(f"  - `{nome}`{' (obrigatório)' if obrig else ''}: {desc}")
    linhas += ["", "## API REST (conta)", "", ("Autenticação: `Authorization: Bearer na_...`. Erro: "
               "`{\"erro\": {\"codigo\": ..., \"mensagem\": ...}}`. Nota recusada traz `erros` com `mensagem` e `dica`."), ""]
    linhas += ["### Cadastro de cada empresa (uma vez, antes da primeira nota)", ""]
    linhas += [f"- **{n}**: {o} Rota: `{r}`." for n, o, r in CADASTRO_DOC]
    linhas += ["", ("Emitir sem o cadastro completo dá 409 com o que falta e a rota que completa (o código é "
                    "`cadastro_nfe_incompleto` ou `csc_faltando`):"), "", "```json", ERRO_CADASTRO, "```", "",
               "### Rotas", ""]
    linhas += [f"- `{m} {c}`: {d}" for m, c, d in ROTAS]
    linhas += ["", "## Webhook", "",
               f"Eventos: {EVENTOS_DOC}. POST JSON `{{\"id\", \"evento\", \"criado\", \"dados\": {{\"empresa_id\", \"nota\"}}}}`.",
               ("Cabeçalhos: `X-Nota-Timestamp`, `X-Nota-Assinatura: sha256=<hex>` (HMAC-SHA256 do segredo sobre "
                "`timestamp + \".\" + corpo`), `X-Nota-Evento`, `X-Nota-Id`. Responda 2xx; senão há nova tentativa após "
                "30 s e 5 min. Redirecionamento não é seguido. Use `X-Nota-Id` para ignorar repetidos."),
               "", "```python", VERIFICAR_PY, "```"]
    linhas += ["", "## Calculadora (motor oficial, sem chave)", ""]
    linhas += [f"- `{m} {c}`: {d}" for m, c, d in CALCULADORA]
    return "\n".join(linhas) + "\n"


def pagina(base: str) -> str:
    e = html.escape
    fs = ferramentas()

    def ferramenta(f: dict) -> str:
        params = "".join(f"<li><code>{e(n)}</code>{' <em>obrigatório</em>' if o else ''} {e(d)}</li>"
                         for n, d, o in f["parametros"]) or "<li>sem parâmetros</li>"
        etiquetas = (f'<span class="etiqueta">{"precisa de chave" if f["chave"] else "sem chave"}</span> '
                     f'<span class="etiqueta">{"escreve" if f["escreve"] else "só leitura"}</span>')
        return (f'<details class="ferramenta" id="f-{e(f["nome"])}"><summary><code>{e(f["nome"])}</code> {etiquetas}'
                f'</summary><p>{e(f["descricao"])}</p><ul>{params}</ul></details>')

    def tabela(rotas) -> str:
        return ("<table class=\"rotas\"><thead><tr><th>Método</th><th>Caminho</th><th>O que faz</th></tr></thead><tbody>"
                + "".join(f"<tr><td><code>{e(m)}</code></td><td><code>{e(c)}</code></td><td>{e(d)}</td></tr>"
                          for m, c, d in rotas) + "</tbody></table>")

    curl_conferir = (f"curl -X POST {base}/conta/empresas/EMPRESA_ID/notas/conferir \\\n"
                     "  -H \"Authorization: Bearer na_SUA_CHAVE\" -H \"Content-Type: application/json\" \\\n"
                     "  -d '{\"codigo_servico\":\"010101\",\"descricao\":\"Site\",\"valor\":\"1500,00\"}'")
    curl_emitir = (f"curl -X POST {base}/conta/empresas/EMPRESA_ID/notas \\\n"
                   "  -H \"Authorization: Bearer na_SUA_CHAVE\" -H \"Content-Type: application/json\" \\\n"
                   "  -d '{\"codigo_servico\":\"010101\",\"descricao\":\"Site\",\"valor\":\"1500,00\",\n"
                   "       \"ambiente\":\"teste\",\"ref\":\"pedido-42\",\n"
                   "       \"tomador\":{\"documento\":\"11222333000181\",\"nome\":\"Cliente Ltda\"}}'")
    return f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>API e MCP · Nota Aberta</title>
<meta name="description" content="Documentação da API e do MCP da Nota Aberta: emitir NFS-e e NF-e e calcular CBS e IBS por código ou por agente de IA.">
<meta name="robots" content="index, follow">
<link rel="canonical" href="{e(base)}/docs">
<meta property="og:title" content="API e MCP da Nota Aberta">
<meta property="og:description" content="Emita NFS-e e NF-e e calcule CBS e IBS por código ou por agente de IA. Grátis.">
<meta property="og:image" content="{e(base)}/img/oficina-1920.webp">
<meta name="twitter:card" content="summary_large_image">
<link rel="stylesheet" href="estilo.css">
<link rel="stylesheet" href="docs.css">
</head>
<body>
<main class="docs">
  <p><a href="/">Nota Aberta</a> · <a href="/painel.html">Painel</a> · <a href="/llms.txt">llms.txt</a></p>
  <h1>API e MCP</h1>
  <p>Tudo o que a tela faz, um sistema ou um agente de IA também faz: emitir, conferir, listar e cancelar NFS-e, emitir
  NF-e e calcular CBS e IBS no motor oficial da Receita. Grátis.</p>

  <h2 id="comecar">Começar em 3 passos</h2>
  <ol>
    <li>Entre no <a href="/painel.html">painel</a> com o Google, cadastre a empresa e suba o certificado A1.</li>
    <li>No painel, em <strong>Chaves de API</strong>, crie uma chave (começa com <code>na_</code>). Guarde: ela não aparece de novo.</li>
    <li>Use a chave no cabeçalho <code>Authorization: Bearer na_...</code>, na API ou no MCP.</li>
  </ol>

  <h2 id="mcp">MCP (agentes de IA)</h2>
  <p>Endereço: <code>{e(base)}/mcp</code>. Transporte <em>Streamable HTTP</em>: o agente faz <strong>POST</strong> com
  JSON-RPC 2.0. Abrir o endereço no navegador traz você para esta página; isso é normal.</p>
  <p>As ferramentas de cálculo funcionam sem chave; as de conta (emitir, listar, cancelar) pedem a chave.</p>
  <h3>Claude Code</h3>
  <pre><code>claude mcp add --transport http nota-aberta {e(base)}/mcp \\
  --header "Authorization: Bearer na_SUA_CHAVE"</code></pre>
  <h3>Cursor, Claude Desktop e outros (JSON)</h3>
  <pre><code>{e(_config_json(base))}</code></pre>
  <h3>Teste rápido</h3>
  <pre><code>curl -X POST {e(base)}/mcp -H "Content-Type: application/json" \\
  -d '{{"jsonrpc":"2.0","id":1,"method":"tools/list"}}'</code></pre>

  <h3 id="ferramentas">Ferramentas ({len(fs)})</h3>
  {"".join(ferramenta(f) for f in fs)}

  <h2 id="api">API REST</h2>
  <p>Base <code>{e(base)}</code>. Corpo e resposta em JSON. Erro vem como
  <code>{{"erro": {{"codigo": "...", "mensagem": "..."}}}}</code>; nota recusada traz <code>erros</code> com
  <code>mensagem</code> (o que aconteceu) e <code>dica</code> (o que fazer).</p>
  <h3 id="cadastro">Cadastro de cada empresa (uma vez)</h3>
  <p>Cada tipo de nota pede um pouco mais da empresa. Faça uma vez, pelo painel (Empresas) ou pela API. Para saber o que
  falta numa empresa: <code>GET /conta/empresas/{{empresa_id}}/situacao</code>.</p>
  <div class="rolar"><table><thead><tr><th>Nota</th><th>O que é preciso</th><th>Rota que grava</th></tr></thead><tbody>
  {"".join(f"<tr><td>{e(n)}</td><td>{_codigo(o)}</td><td><code>{e(r)}</code></td></tr>" for n, o, r in CADASTRO_DOC)}
  </tbody></table></div>
  <p>Emitir sem o cadastro completo responde <strong>409</strong> dizendo o que falta e qual rota completa
  (<code>cadastro_nfe_incompleto</code> ou <code>csc_faltando</code>):</p>
  <pre><code>{e(ERRO_CADASTRO)}</code></pre>
  <h3>Conferir antes de emitir</h3>
  <pre><code>{e(curl_conferir)}</code></pre>
  <h3>Emitir</h3>
  <pre><code>{e(curl_emitir)}</code></pre>
  <p>Resposta: <code>201</code> com <code>status: "emitida"</code>, <code>chave</code> e <code>numero_nfse</code>;
  <code>202</code> com <code>status: "recusada"</code> (com <code>erros</code>) ou <code>"desconhecida"</code> (o governo
  não respondeu: chame de novo com o mesmo <code>ref</code>, que ele consulta antes de reenviar).</p>
  <h3>Rotas</h3>
  <div class="rolar">{tabela(ROTAS)}</div>

  <h3 id="chave-por-empresa">Chave por empresa (SaaS com várias lojas)</h3>
  <p>Cada cliente do seu sistema vira uma empresa na sua conta. Crie uma chave só dela com
  <code>POST /conta/chaves</code> e <code>{{"nome": "Loja Centro", "empresa_id": "emp_..."}}</code>: ela emite, lista,
  cancela e baixa PDF daquela empresa e recebe <code>403 chave_restrita</code> em qualquer outra coisa.</p>

  <h2 id="webhook">Webhook</h2>
  <p>Cadastre com <code>PUT /conta/webhook</code> e <code>{{"url": "https://seu-sistema/ganchos/nota"}}</code>. A resposta
  traz o <code>segredo</code> uma única vez. Eventos: {e(EVENTOS_DOC)}.</p>
  <pre><code>{e(json.dumps({"id": "evt_...", "evento": "nfse.emitida", "criado": "2026-11-30T14:00:00+00:00",
                     "dados": {"empresa_id": "emp_...", "nota": {"id": "...", "ref": "os-1", "status": "emitida",
                                                             "chave": "...", "numero_nfse": "1"}}}, indent=2,
                    ensure_ascii=False))}</code></pre>
  <p>Cabeçalhos: <code>X-Nota-Timestamp</code>, <code>X-Nota-Assinatura: sha256=&lt;hex&gt;</code>,
  <code>X-Nota-Evento</code> e <code>X-Nota-Id</code>. A assinatura é o HMAC-SHA256 do segredo sobre
  <code>timestamp + "." + corpo</code>. Responda 2xx; senão tentamos de novo após 30 s e 5 min. Redirecionamento não é
  seguido. Uma entrega pode chegar mais de uma vez: use <code>X-Nota-Id</code> para ignorar repetidos.</p>
  <h3>Conferir a assinatura (Python)</h3>
  <pre><code>{e(VERIFICAR_PY)}</code></pre>
  <h3>Conferir a assinatura (Node.js)</h3>
  <pre><code>{e(VERIFICAR_JS)}</code></pre>

  <h2 id="calculadora">Calculadora da Reforma (sem chave)</h2>
  <p>O motor oficial da Receita Federal (MIT), sem alteração, atrás de um teto de pedidos por IP.</p>
  <div class="rolar">{tabela(CALCULADORA)}</div>

  <p class="rodape-docs">Esta página é gerada do código do servidor: a lista de ferramentas é a mesma que o MCP expõe.
  <!-- Volta quando o repositório for público: Código aberto (MIT): <a href="https://github.com/pablomagalhaes/notaaberta">github.com/pablomagalhaes/notaaberta</a>. --></p>
</main>
</body>
</html>
"""
