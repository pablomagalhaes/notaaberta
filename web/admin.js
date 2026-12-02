// Painel do admin. Sessão em cookie HttpOnly (na_admin); toda escrita leva X-Nota (CSRF).
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const n = (v) => Number(v || 0).toLocaleString("pt-BR");
const quando = (iso) => {
  if (!iso) return "nunca";
  const d = new Date(iso), s = (Date.now() - d) / 1000;
  if (s < 90) return "agora";
  if (s < 3600) return `há ${Math.round(s / 60)} min`;
  if (s < 86400) return `há ${Math.round(s / 3600)} h`;
  return d.toLocaleDateString("pt-BR");
};
const dataBr = (iso) => (iso ? new Date(iso).toLocaleDateString("pt-BR") : "-");

// A CSP (style-src 'self') bloqueia style="" no HTML; altura pelo CSSOM é permitida.
const alturas = (el) => el.querySelectorAll("[data-h]").forEach((s) => { s.style.height = `${s.dataset.h}%`; });

async function api(metodo, caminho, corpo) {
  const r = await fetch(caminho, { method: metodo, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Nota": "1" }, body: corpo ? JSON.stringify(corpo) : undefined });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(dados?.erro?.mensagem || `erro ${r.status}`), { status: r.status });
  return dados;
}

let CONTAS = [];
let EMPRESAS = [];

function kpis(r) {
  const itens = [
    ["Contas", n(r.contas), `${n(r.contas_ativas_7d)} usaram a API em 7 dias${r.contas_suspensas ? ` · ${n(r.contas_suspensas)} suspensa(s)` : ""}`],
    ["Empresas", n(r.empresas), `${n(r.empresas_com_certificado)} com certificado`],
    ["Chamadas hoje", n(r.chamadas_hoje), `${n(r.chamadas_7d)} em 7 dias`],
    ["Erros em 7 dias", n(r.erros_7d), r.chamadas_7d ? `${((r.erros_7d / r.chamadas_7d) * 100).toFixed(1)}% das chamadas` : "sem chamadas"],
    ["Notas no mês", n(r.notas_mes.emitidas_producao), `com valor fiscal · ${n(r.notas_mes.emitidas_teste)} de teste`],
    ["Recusadas no mês", n(r.notas_mes.recusadas), `${n(r.notas_mes.canceladas)} cancelada(s)`],
    ["Webhooks falhando", n(r.webhooks_falhando_7d), "entregas sem 2xx em 7 dias"],
    ["Certificados vencendo", n(r.certificados_vencendo_30d), "nos próximos 30 dias"],
  ];
  $("#kpis").innerHTML = itens.map(([t, v, s], i) =>
    `<div class="kpi${(i === 3 && r.erros_7d) || (i === 6 && r.webhooks_falhando_7d) || (i === 7 && r.certificados_vencendo_30d) ? " alerta" : ""}">
      <span class="kpi-t">${esc(t)}</span><strong>${esc(v)}</strong><span class="kpi-s">${esc(s)}</span></div>`).join("");
}

function grafico(dias) {
  // 30 barras, uma por dia; dia sem chamada aparece vazio (não some do eixo).
  const mapa = Object.fromEntries(dias.map((d) => [d.dia, d]));
  const serie = [];
  for (let i = 29; i >= 0; i--) {
    const d = new Date(Date.now() - i * 864e5).toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
    serie.push(mapa[d] || { dia: d, chamadas: 0, erros: 0, contas: 0 });
  }
  const max = Math.max(1, ...serie.map((d) => d.chamadas));
  $("#grafico").innerHTML = serie.map((d) => {
    const h = (d.chamadas / max) * 100, he = d.chamadas ? (d.erros / d.chamadas) * h : 0;
    return `<div class="barra-dia" title="${d.dia.split("-").reverse().join("/")}: ${n(d.chamadas)} chamada(s), ${n(d.erros)} erro(s), ${n(d.contas)} conta(s)">
      <span class="ok" data-h="${h - he}"></span><span class="er" data-h="${he}"></span></div>`;
  }).join("");
  alturas($("#grafico"));
  $("#grafico").setAttribute("aria-label", `Chamadas por dia nos últimos 30 dias; máximo ${n(max)}`);
  const total = serie.reduce((s, d) => s + d.chamadas, 0), erros = serie.reduce((s, d) => s + d.erros, 0);
  $("#grafico-legenda").innerHTML = `${n(total)} chamadas, <span class="leg-er">${n(erros)} com erro</span>. Passe o mouse para ver o dia.`;
}

function tabelaContas() {
  const q = $("#busca").value.trim().toLowerCase();
  const lista = CONTAS.filter((c) => !q || c.email.toLowerCase().includes(q) || (c.nome || "").toLowerCase().includes(q));
  $("#contas tbody").innerHTML = lista.map((c) => `<tr class="${c.bloqueado ? "suspensa" : ""}">
    <td><strong>${esc(c.email)}</strong>${c.nome ? `<br><span class="dica">${esc(c.nome)}</span>` : ""}${c.bloqueado ? ' <span class="selo-er">suspensa</span>' : ""}</td>
    <td>${c.via === "senha" ? "E-mail e senha" : "Google"}<br><span class="dica">desde ${dataBr(c.criado)}</span></td>
    <td class="num">${n(c.empresas)}</td><td class="num">${n(c.chaves)}</td>
    <td class="num">${n(c.chamadas_7d)}</td><td class="num${c.erros_7d ? " tem-erro" : ""}">${n(c.erros_7d)}</td>
    <td class="num">${n(c.notas_producao_mes)}<span class="dica"> + ${n(c.notas_teste_mes)} teste${c.recusadas_mes ? ` · ${n(c.recusadas_mes)} recusada(s)` : ""}</span></td>
    <td>${quando(c.ultimo_uso)}</td>
    <td><button type="button" class="secundario mini" data-id="${esc(c.id)}">Ver</button></td></tr>`).join("")
    || `<tr><td colspan="9" class="dica">${CONTAS.length ? "Nenhuma conta com esse filtro." : "Nenhuma conta ainda."}</td></tr>`;
  document.querySelectorAll("#contas [data-id]").forEach((b) => { b.onclick = () => detalhe(b.dataset.id); });
}

async function detalhe(id) {
  const d = await api("GET", `/admin/api/contas/${encodeURIComponent(id)}`);
  const u = d.usuario, uso = d.uso;
  const nomeChave = Object.fromEntries(d.chaves.map((k) => [k.prefixo, k]));
  const empresa = Object.fromEntries(d.empresas.map((e) => [e.id, e]));
  $("#detalhe-corpo").innerHTML = `
    <h2>${esc(u.email)}</h2>
    <p class="dica">${esc(u.nome || "")} · ${u.via === "senha" ? "e-mail e senha" : "Google"} · conta desde ${dataBr(u.criado)}</p>
    <div class="acoes"><button type="button" class="${u.bloqueado ? "" : "perigo"}" id="b-suspender">${u.bloqueado ? "Reativar conta" : "Suspender conta"}</button>
      ${u.via === "senha" ? '<button type="button" class="secundario" id="b-nova-senha">Gerar nova senha</button>' : ""}
      <span class="dica">${u.bloqueado ? "Suspensa: chaves, login e emissão parados." : "Suspender para as chaves e o login na hora. Nada é apagado."}</span></div>
    ${u.trocar_senha ? '<p class="dica">Ainda com a senha temporária: o cliente troca no primeiro acesso.</p>' : ""}
    <p id="nova-senha" class="faixa" hidden></p>

    <h3>Empresas (${d.empresas.length})</h3>
    <div class="rolar"><table class="tabela"><thead><tr><th>Empresa</th><th>CNPJ</th><th>Certificado</th><th class="num">Notas no mês</th></tr></thead><tbody>
      ${d.empresas.map((e) => `<tr><td>${esc(e.razao)}</td><td>${esc(e.cnpj)}</td>
        <td>${e.certificado ? `vence ${dataBr(e.certificado.valido_ate)}` : '<span class="tem-erro">sem certificado</span>'}</td>
        <td class="num">${n(e.notas_no_mes)}</td></tr>`).join("") || '<tr><td colspan="4" class="dica">Nenhuma.</td></tr>'}
    </tbody></table></div>

    <h3>Chaves de API (${d.chaves.length})</h3>
    <div class="rolar"><table class="tabela"><thead><tr><th>Chave</th><th>Vale para</th><th class="num">Chamadas 30d</th><th class="num">Erros</th><th>Último uso</th></tr></thead><tbody>
      ${uso.por_chave.map((k) => `<tr><td><code>${esc(k.chave === "painel" ? "painel" : k.chave + "…")}</code> ${esc(k.nome)}</td>
        <td>${k.empresa_id ? esc(empresa[k.empresa_id]?.razao || k.empresa_id) : (k.chave === "painel" ? "navegador" : "conta inteira")}</td>
        <td class="num">${n(k.chamadas)}</td><td class="num${k.erros ? " tem-erro" : ""}">${n(k.erros)}</td><td>${quando(k.ultimo)}</td></tr>`).join("")}
      ${d.chaves.filter((k) => !uso.por_chave.some((x) => x.chave === k.prefixo)).map((k) => `<tr><td><code>${esc(k.prefixo)}…</code> ${esc(k.nome)}</td>
        <td>${k.empresa_id ? esc(empresa[k.empresa_id]?.razao || k.empresa_id) : "conta inteira"}</td><td class="num">0</td><td class="num">0</td><td>nunca</td></tr>`).join("")}
    </tbody></table></div>

    <h3>Operações · 30 dias</h3>
    <div class="rolar"><table class="tabela"><thead><tr><th>Operação</th><th class="num">Chamadas</th><th class="num">Erros</th></tr></thead><tbody>
      ${uso.por_rota.map((r) => `<tr><td><code>${esc(r.rota)}</code></td><td class="num">${n(r.chamadas)}</td><td class="num${r.erros ? " tem-erro" : ""}">${n(r.erros)}</td></tr>`).join("") || '<tr><td colspan="3" class="dica">Sem uso.</td></tr>'}
    </tbody></table></div>

    <h3>Últimas notas</h3>
    <div class="rolar"><table class="tabela"><thead><tr><th>Quando</th><th>Empresa</th><th>Ref</th><th>Status</th><th>Erro</th></tr></thead><tbody>
      ${d.ultimas_notas.map((x) => `<tr><td>${quando(x.criada)}</td><td>${esc(x.razao)}</td><td><code>${esc(x.ref)}</code></td>
        <td>${esc(x.status)}${x.producao ? "" : ' <span class="dica">teste</span>'}</td>
        <td class="dica">${esc((x.erros[0] && (x.erros[0].codigo + " " + x.erros[0].mensagem)) || "")}</td></tr>`).join("") || '<tr><td colspan="5" class="dica">Nenhuma.</td></tr>'}
    </tbody></table></div>

    <h3>Webhook</h3>
    ${d.webhook?.webhook ? `<p><code>${esc(d.webhook.webhook.url)}</code></p>
      <div class="rolar"><table class="tabela"><thead><tr><th>Quando</th><th>Evento</th><th class="num">Tentativas</th><th>Resultado</th></tr></thead><tbody>
      ${d.webhook.entregas.map((e) => `<tr><td>${quando(e.criado)}</td><td><code>${esc(e.evento)}</code></td><td class="num">${n(e.tentativas)}</td>
        <td class="${e.ok ? "" : "tem-erro"}">${e.ok ? "entregue" : e.pendente ? "tentando de novo" : `falhou (HTTP ${e.status_http || "sem resposta"})`}</td></tr>`).join("") || '<tr><td colspan="4" class="dica">Nenhuma entrega ainda.</td></tr>'}
      </tbody></table></div>` : '<p class="dica">Sem webhook cadastrado.</p>'}`;
  const bNova = $("#b-nova-senha");
  if (bNova) bNova.onclick = async () => {
    if (!confirm(`Gerar uma senha temporária nova para ${u.email}? A senha atual deixa de valer na hora.`)) return;
    const r = await api("POST", `/admin/api/contas/${encodeURIComponent(id)}/senha`);
    const p = $("#nova-senha"); p.hidden = false;
    p.innerHTML = `Senha temporária: <code>${esc(r.senha_temporaria)}</code> <button type="button" class="secundario mini" data-copiar="${esc(r.senha_temporaria)}">Copiar</button><br><span class="dica">Repasse ao cliente; ela não aparece de novo e ele troca no primeiro acesso.</span>`;
    copiaveis(p);
  };
  $("#b-suspender").onclick = async () => {
    const vai = !u.bloqueado;
    if (vai && !confirm(`Suspender ${u.email}? As chaves e o login param na hora.`)) return;
    await api("POST", `/admin/api/contas/${encodeURIComponent(id)}/suspender`, { bloqueado: vai });
    $("#detalhe").close(); carregar();
  };
  $("#detalhe").showModal();
}

const cnpjFmt = (v) => String(v || "").replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, "$1.$2.$3/$4-$5");
const REGIME = { simples: "Simples", mei: "MEI", normal: "Regime normal" };

function certificado(ate) {
  if (!ate) return '<span class="selo-er">sem certificado</span>';
  const dia = String(ate).slice(0, 10);  // só a data: "2027-10-21" sem hora viraria o dia anterior no fuso de Brasília
  const dias = Math.ceil((new Date(`${dia}T23:59:59-03:00`) - Date.now()) / 86400000);
  const txt = `até ${dataBr(`${dia}T12:00:00-03:00`)}`;
  return dias < 0 ? `<span class="selo-er">vencido</span> <span class="dica">${txt}</span>`
    : dias <= 30 ? `${txt}<br><span class="tem-erro">vence em ${dias} dia(s)</span>` : txt;
}

function tabelaEmpresas() {
  const q = $("#busca-empresa").value.trim().toLowerCase();
  const qd = q.replace(/\D/g, "");
  const lista = EMPRESAS.filter((e) => !q || e.razao.toLowerCase().includes(q) || (qd && e.cnpj.includes(qd))
    || e.conta_email.toLowerCase().includes(q) || (e.conta_nome || "").toLowerCase().includes(q));
  $("#empresas tbody").innerHTML = lista.map((e) => {
    const outras = [e.nfe_producao_mes ? `${n(e.nfe_producao_mes)} NF-e` : "", e.nfce_producao_mes ? `${n(e.nfce_producao_mes)} NFC-e` : ""]
      .filter(Boolean).join(" · ");
    return `<tr class="${e.conta_bloqueada ? "suspensa" : ""}">
    <td><strong>${esc(e.razao)}</strong><br><span class="dica">${esc(cnpjFmt(e.cnpj))} · ${esc(REGIME[e.regime] || e.regime)} · IBGE ${esc(e.municipio_ibge)}</span></td>
    <td>${esc(e.conta_nome || e.conta_email)}<br><span class="dica">${esc(e.conta_email)}${e.chaves ? ` · ${n(e.chaves)} chave(s) só dela` : ""}</span></td>
    <td>${certificado(e.certificado_ate)}</td>
    <td class="num">${n(e.chamadas_7d)}</td><td class="num${e.erros_7d ? " tem-erro" : ""}">${n(e.erros_7d)}</td>
    <td class="num">${n(e.nfse_producao_mes)}<span class="dica"> NFS-e + ${n(e.nfse_teste_mes)} teste${e.nfse_recusadas_mes ? ` · ${n(e.nfse_recusadas_mes)} recusada(s)` : ""}${outras ? `<br>${outras}` : ""}</span></td>
    <td>${quando(e.ultimo_uso)}</td>
    <td><button type="button" class="secundario mini" data-conta="${esc(e.usuario_id)}">Conta</button></td></tr>`;
  }).join("") || `<tr><td colspan="8" class="dica">${EMPRESAS.length ? "Nenhuma empresa com esse filtro." : "Nenhuma empresa ainda."}</td></tr>`;
  document.querySelectorAll("#empresas [data-conta]").forEach((b) => { b.onclick = () => detalhe(b.dataset.conta); });
}

async function carregar() {
  let eu;
  try { eu = await api("GET", "/admin/api/eu"); } catch (e) {
    $("#fora").hidden = false; $("#dentro").hidden = true; $("#sair").hidden = true; $("#quem").textContent = "";
    return;
  }
  $("#fora").hidden = true; $("#dentro").hidden = false; $("#sair").hidden = false; $("#quem").textContent = eu.admin;
  const [resumo, contas, empresas] = await Promise.all([api("GET", "/admin/api/resumo"), api("GET", "/admin/api/contas"),
    api("GET", "/admin/api/empresas")]);
  CONTAS = contas.contas;
  EMPRESAS = empresas.empresas;
  kpis(resumo); grafico(resumo.por_dia); tabelaContas(); tabelaEmpresas();
  $("#rotas tbody").innerHTML = resumo.top_rotas_7d.map((r) => `<tr><td><code>${esc(r.rota)}</code></td><td class="num">${n(r.chamadas)}</td>
    <td class="num${r.erros ? " tem-erro" : ""}">${n(r.erros)}</td></tr>`).join("") || '<tr><td colspan="3" class="dica">Sem chamadas em 7 dias.</td></tr>';
}

$("#f-entrar").onsubmit = async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    await api("POST", "/admin/entrar", { usuario: f.usuario.value, senha: f.senha.value });
    f.reset(); $("#r-entrar").textContent = ""; carregar();
  } catch (e) { $("#r-entrar").textContent = e.message; }
};
$("#sair").onclick = async () => { await api("POST", "/admin/sair"); carregar(); };
$("#busca").oninput = tabelaContas;
$("#busca-empresa").oninput = tabelaEmpresas;

// ---------------------------------------------------------------- cadastrar cliente
function copiaveis(el) {
  el.querySelectorAll("[data-copiar]").forEach((b) => { b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.copiar); b.textContent = "Copiado"; } catch (e) { b.textContent = "Selecione e copie"; }
  }; });
}
const fCli = $("#f-cliente");
fCli.com_empresa.onchange = () => { $("#cliente-empresa").hidden = !fCli.com_empresa.checked; };
$("#b-novo-cliente").onclick = () => {
  fCli.reset(); fCli.hidden = false; $("#cliente-empresa").hidden = false; $("#cliente-pronto").hidden = true;
  $("#r-cliente").textContent = ""; fCli.municipio.disabled = true; $("#novo-cliente").showModal(); fCli.email.focus();
};
// UF e município das tabelas do motor da Receita (as mesmas do painel do cliente).
fetch("/api/calculadora/dados-abertos/ufs").then((r) => r.json()).then((ufs) => {
  fCli.uf.innerHTML = '<option value="">Escolha</option>' + ufs.sort((a, b) => a.sigla.localeCompare(b.sigla)).map((x) => `<option>${esc(x.sigla)}</option>`).join("");
  fCli.uf.onchange = async () => {
    fCli.municipio.disabled = true;
    const lista = await (await fetch(`/api/calculadora/dados-abertos/ufs/municipios?siglaUf=${encodeURIComponent(fCli.uf.value)}`)).json();
    fCli.municipio.innerHTML = lista.map((x) => `<option value="${x.codigo}">${esc(x.nome)}</option>`).join(""); fCli.municipio.disabled = false;
  };
}).catch(() => { fCli.uf.innerHTML = '<option value="">Motor fora do ar</option>'; });
fCli.onsubmit = async (ev) => {
  ev.preventDefault();
  const comEmpresa = fCli.com_empresa.checked;
  if (comEmpresa && (!fCli.cnpj.value.trim() || !fCli.razao.value.trim() || !fCli.municipio.value)) {
    $("#r-cliente").textContent = "Preencha CNPJ, razão social e município, ou desmarque a empresa."; return;
  }
  const corpo = { email: fCli.email.value.trim(), nome: fCli.nome.value.trim(),
    ...(comEmpresa ? { empresa: { cnpj: fCli.cnpj.value, razao: fCli.razao.value.trim(), municipio_ibge: Number(fCli.municipio.value), regime: fCli.regime.value } } : {}) };
  $("#r-cliente").textContent = "Cadastrando…";
  try {
    const r = await api("POST", "/admin/api/contas", corpo);
    fCli.hidden = true;
    const painel = `${location.origin}/painel.html`;
    const pronto = $("#cliente-pronto"); pronto.hidden = false;
    pronto.innerHTML = `<p><strong>Conta criada para ${esc(r.usuario.email)}</strong>${r.empresa ? `, com a empresa ${esc(r.empresa.razao)}` : ""}.</p>
      <p class="faixa">Senha temporária: <code>${esc(r.senha_temporaria)}</code> <button type="button" class="secundario mini" data-copiar="${esc(r.senha_temporaria)}">Copiar</button></p>
      <p>Envie ao cliente o endereço <code>${esc(painel)}</code>, o e-mail e a senha temporária. No primeiro acesso ele cria a senha dele.
        A senha temporária não aparece de novo aqui; se perder, use "Gerar nova senha" na conta.</p>
      <p><button type="button" class="secundario mini" data-copiar="${esc(`Acesso à Nota Aberta\nEndereço: ${painel}\nE-mail: ${r.usuario.email}\nSenha temporária: ${r.senha_temporaria}\nNo primeiro acesso você define a sua senha.`)}">Copiar mensagem para o cliente</button></p>`;
    copiaveis(pronto);
    carregar();
  } catch (e) { $("#r-cliente").textContent = e.message; }
};
carregar();
setInterval(() => { if (!$("#dentro").hidden && !$("#detalhe").open && document.visibilityState === "visible") carregar(); }, 60_000);
