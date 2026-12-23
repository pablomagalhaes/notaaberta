// Painel da conta. Toda escrita leva o cabeçalho X-Nota (o servidor recusa sem ele: CSRF).
// O certificado vai em base64 direto para /conta/empresas/<id>/certificado e não fica em nenhum lugar do navegador.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const brl = (v) => Number(v).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const ESTADOS = { emitida: "Emitida", recusada: "Recusada", desconhecida: "Aguardando o governo", pendente: "Pendente", cancelada: "Cancelada" };

async function api(metodo, caminho, corpo) {
  const r = await fetch(caminho, { method: metodo, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-Nota": "1" }, body: corpo ? JSON.stringify(corpo) : undefined });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok && r.status !== 202) throw Object.assign(new Error(dados?.erro?.mensagem || `erro ${r.status}`), { status: r.status });
  return dados;
}

let EU = null;

function plano(eu, planos) {
  const p = eu.plano;
  const usadas = eu.empresas.reduce((s, e) => s + e.notas_no_mes, 0);
  const outros = planos.filter((x) => x.checkout && x.preco_mes > p.preco_mes);  // sobe de plano por empresas, não por notas
  const reais = (v) => Number(v).toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  $("#plano").innerHTML = `<h2>Plano ${esc(p.nome)}</h2>
    <p>${usadas} nota(s) neste mês${p.notas_mes == null ? " · notas ilimitadas" : ` de ${p.notas_mes}`} · ${p.empresas == null ? "empresas ilimitadas" : `até ${p.empresas} empresa(s)`}</p>
    <div class="acoes">${outros.map((o) => `<a class="botao" href="${esc(o.checkout)}">${esc(o.nome)}: R$ ${reais(o.preco_mes)}/mês${o.teste_dias ? `, ${o.teste_dias} dias grátis` : ""}</a>`).join("")}
    ${outros.length ? '<button type="button" class="secundario" id="ja-assinei">Já assinei: atualizar</button>' : ""}</div>
    ${p.whatsapp ? `<p><a class="botao" href="https://wa.me/${encodeURIComponent(p.whatsapp)}?text=${encodeURIComponent("Sou assinante do Suporte da Nota Aberta")}" rel="noopener">Falar com o suporte no WhatsApp</a></p>` : ""}
    <p class="dica">${outros.length ? "Assine com o mesmo e-mail do login: o plano muda sozinho." : "Planos pagos aparecem aqui quando a cobrança estiver ligada."}</p>`;
  const b = $("#ja-assinei");
  if (b) b.onclick = async () => { await api("POST", "/conta/plano/atualizar"); carregar(); };
}

const REGIMES = { simples: "Simples Nacional", mei: "MEI", normal: "Regime normal" };
const dataBr = (iso) => String(iso || "").split("-").reverse().join("/");
function empresas(eu) {
  const caixa = $("#empresas");
  caixa.innerHTML = eu.empresas.length ? eu.empresas.map((e) => `<div class="empresa-linha" data-eid="${esc(e.id)}">
      <div class="el-texto"><strong>${esc(e.razao)}</strong>
        <span class="dica">${esc(fmtDoc(e.cnpj))} · ${esc(REGIMES[e.regime] || e.regime)} · ${e.notas_no_mes} nota(s) no mês</span></div>
      <ul class="e-status" aria-label="Situação do cadastro"></ul>
      <button type="button" class="secundario mini el-config">Configurar</button></div>`).join("")
    : `<div class="vazio"><p>Nenhuma empresa ainda. Comece pela empresa que vai emitir as notas.</p>
        <button type="button" class="ir-nova-empresa">+ Adicionar a primeira empresa</button></div>`;
  for (const linha of caixa.querySelectorAll(".empresa-linha")) {
    $(".el-config", linha).onclick = () => {
      if (selAtual.value !== linha.dataset.eid) { selAtual.value = linha.dataset.eid; selAtual.dispatchEvent(new Event("change")); }
      $("#empresa-config").scrollIntoView({ behavior: "smooth", block: "start" });
    };
  }
  for (const b of caixa.querySelectorAll(".ir-nova-empresa")) b.onclick = abrirNovaEmpresa;
  $("#empresa-config").hidden = !eu.empresas.length;
  const sel = $("#f-emitir").empresa, atual = sel.value;
  sel.innerHTML = eu.empresas.length ? eu.empresas.map((e) => `<option value="${esc(e.id)}" data-regime="${esc(e.regime)}">${esc(e.razao)}</option>`).join("")
    : '<option value="">Cadastre uma empresa primeiro</option>';
  if (atual) sel.value = atual;
  campoSimples();
  if (sel.value) notas(sel.value);
}

async function notas(eid) {
  const { notas: lista } = await api("GET", `/conta/empresas/${eid}/notas`);
  if ($("#f-emitir").empresa.value !== eid) return;  // a tela já trocou de empresa: resposta atrasada não entra
  $("#notas").innerHTML = lista.length ? `<table><thead><tr><th>Quando</th><th>Tomador</th><th class="num">Valor</th><th>Situação</th></tr></thead><tbody>
    ${lista.map((n) => `<tr><td>${esc(n.criada.slice(0, 16).replace("T", " "))}</td><td>${esc(n.tomador || "—")}</td><td class="num">${brl(n.valor)}</td>
      <td>${n.producao ? "" : '<span class="etiqueta">teste</span> '}${esc(ESTADOS[n.status] || n.status)}${n.numero_nfse ? ` nº ${esc(n.numero_nfse)}` : ""}${n.status === "emitida" ? ` · <a href="/conta/empresas/${esc(eid)}/notas/${esc(n.id)}/pdf" target="_blank" rel="noopener">PDF</a> · ${EU?.email_ativo ? `<button type="button" class="secundario mini email-nota" data-n="${esc(n.id)}">Enviar por e-mail</button> ` : ""}<button type="button" class="secundario mini cancelar-nota" data-n="${esc(n.id)}" data-num="${esc(n.numero_nfse || "")}">Cancelar</button>` : ""}${["emitida", "recusada", "cancelada"].includes(n.status) ? ` · <button type="button" class="secundario mini repetir-nota" data-n="${esc(n.id)}">Repetir</button>` : ""}${errosHtml(n)}${tributosHtml(n)}</td></tr>`).join("")}
    </tbody></table>` : '<p class="dica">Nenhuma nota ainda.</p>';
  document.querySelectorAll("#notas .cancelar-nota").forEach((b) => { b.onclick = () => cancelar(eid, b.dataset.n, b.dataset.num); });
  document.querySelectorAll("#notas .repetir-nota").forEach((b) => { b.onclick = () => repetir(lista.find((x) => x.id === b.dataset.n)); });
  document.querySelectorAll("#notas .email-nota").forEach((b) => { b.onclick = () => {
    const n = lista.find((x) => x.id === b.dataset.n);
    enviarEmail(b, `/conta/empresas/${eid}/notas/${n.id}/email`, ((n.servico || {}).tomador || {}).email, `NFS-e nº ${n.numero_nfse || n.numero}`);
  }; });
  const vistos = new Map();
  for (const n of lista) { const sv = n.servico || {}; if (sv.codigo_servico && !vistos.has(sv.codigo_servico)) vistos.set(sv.codigo_servico, sv.descricao || ""); }
  $("#codigos-usados").innerHTML = [...vistos].map(([c, d]) => `<option value="${esc(c)}">${esc(d.slice(0, 60))}</option>`).join("");
}

// Envia PDF e XML da nota ao cliente. O e-mail do formulário vem sugerido; dá para trocar ou reenviar.
async function enviarEmail(botao, rota, sugerido, titulo) {
  const para = prompt(`Enviar a ${titulo} (PDF e XML) para qual e-mail?`, sugerido || "");
  if (para === null) return;
  if (!para.trim()) { alert("Informe o e-mail do cliente."); return; }
  const texto = botao.textContent;
  botao.disabled = true; botao.textContent = "Enviando…";
  try {
    const r = await api("POST", rota, { para: para.trim() });
    botao.textContent = "Enviado ✓"; botao.title = `Enviado para ${r.para}`;
    setTimeout(() => { botao.textContent = texto; botao.disabled = false; }, 4000);
  } catch (err) { alert(`Não enviou: ${err.message}`); botao.textContent = texto; botao.disabled = false; }
}

// O que a Sefin calculou na nota (não o que pedimos): CBS e IBS da Reforma, retenções e líquido.
// Erro da nota em linguagem de gente: o que aconteceu (mensagem já limpa pelo servidor) + o que fazer (dica), com o
// código do governo pequeno no fim, para o suporte. Só para recusada: em nota emitida o erro antigo não interessa.
function errosHtml(n) {
  if (!n.erros.length || n.status !== "recusada") return "";
  return `<div class="erro-nota" role="note">${n.erros.map((x) => `<p><strong>${esc(String(x.mensagem || "").replace(/^./, (c) => c.toUpperCase()))}</strong>${x.dica ? `<span>${esc(x.dica)}</span>` : ""}<small>${x.codigo === "entrada" ? "conferido aqui, antes de enviar" : `código do governo: ${esc(x.codigo)}`}</small></p>`).join("")}</div>`;
}
function tributosHtml(n) {
  const t = n.tributos || {}, r = (v) => brl(Number(v));
  const partes = [t.cbs && `CBS ${r(t.cbs)}`, t.ibs && `IBS ${r(t.ibs)}`, t.iss && `ISS ${r(t.iss)}`,
    t.retencoes && Number(t.retencoes) > 0 && `retido ${r(t.retencoes)}`, t.liquido && `líquido ${r(t.liquido)}`].filter(Boolean);
  return partes.length ? `<span class="tributos">${esc(partes.join(" · "))}</span>` : "";
}

// Contrato recorrente (licitação de prefeitura): mesma nota todo mês, muda só a competência. Preenche o formulário
// com a nota escolhida e deixa a competência para a pessoa conferir; nada é enviado sem clicar em Emitir.
function repetir(n) {
  mostrarAba("emitir", true);
  document.querySelector('input[name="tipo_nota"][value="servico"]').checked = true; mostrarTipo("servico");
  const f = $("#f-emitir"), s = n.servico || {}, t = s.tomador || {};
  f.codigo_servico.value = s.codigo_servico || ""; f.descricao.value = s.descricao || ""; f.nbs.value = s.nbs || "";
  f.valor.value = Number(n.valor).toFixed(2).replace(".", ",");
  if (s.aliquota_simples && !$("#l-simples").hidden) f.aliquota_simples.value = s.aliquota_simples.replace(".", ",");
  f.doc.value = t.documento || ""; f.nome.value = t.nome || ""; f.email.value = t.email || "";
  for (const k of CAMPOS_END) f[k].value = t[k] || "";
  f.cidade.value = t.municipio_ibge ? `IBGE ${t.municipio_ibge}` : "";
  $("#end-tomador").open = Boolean(t.cep);
  const ret = s.retencoes || {};
  for (const k of CAMPOS_RET) f[k].value = ret[k] ? (ret[k] / 100).toFixed(2).replace(".", ",") : "";
  f.aliquota_iss.value = ret.aliquota_iss || ""; f.iss_retido.checked = Boolean(ret.iss_retido);
  f.pis_cofins_retidos.checked = Boolean(ret.pis_cofins_retidos);
  $("#retencoes").open = Boolean(s.retencoes);
  f.sem_rtc.checked = Boolean(s.nbs) && !n.ibscbs;
  consultarRtc();
  f.ambiente.value = n.producao ? "producao" : "teste"; marcarAmbiente();
  const d = $("#dica-repetir"); d.hidden = false;
  d.textContent = `Copiado da nota de ${n.criada.slice(0, 10).split("-").reverse().join("/")}. Confira a competência antes de emitir.`;
  f.scrollIntoView({ behavior: "smooth", block: "start" }); f.competencia.focus();
}

// Endereço do tomador: vai inteiro ou não vai (o servidor recusa pela metade). O CEP preenche rua, bairro e o código IBGE.
const CAMPOS_END = ["cep", "logradouro", "numero", "complemento", "bairro", "municipio_ibge"];
function enderecoDoForm(f) {
  const end = Object.fromEntries(CAMPOS_END.map((k) => [k, f[k].value.trim()]).filter(([, v]) => v));
  if (end.cep) end.cep = end.cep.replace(/\D/g, "");
  return end;
}
async function buscarCep(f) {
  const cep = f.cep.value.replace(/\D/g, ""), saida = $("#r-cep");
  if (cep.length !== 8) return;
  saida.textContent = "Buscando o CEP…";
  try {
    const d = await (await fetch(`https://viacep.com.br/ws/${cep}/json/`)).json();
    if (d.erro) { saida.textContent = "CEP não encontrado: preencha à mão."; return; }
    f.logradouro.value ||= d.logradouro || ""; f.bairro.value ||= d.bairro || "";
    f.municipio_ibge.value = d.ibge || ""; f.cidade.value = d.localidade ? `${d.localidade}/${d.uf}` : "";
    saida.textContent = "Endereço preenchido pelo CEP. Confira e coloque o número.";
    f.numero.focus();
  } catch { saida.textContent = "Não consegui consultar o CEP agora."; }
}

// Retenções na fonte: em reais no formulário; o servidor confere e monta tribFed e o ISS retido.
const CAMPOS_RET = ["irrf", "csll", "inss", "pis", "cofins"];
// "1.500,00" e "1500,00" (brasileiro) e "1500.00" (ponto decimal) valem o mesmo.
const num = (v) => { const t = String(v || "").trim(); return Number(t.includes(",") ? t.replace(/\./g, "").replace(",", ".") : t) || 0; };
function retencoesDoForm(f) {
  const r = Object.fromEntries(CAMPOS_RET.map((k) => [k, num(f[k].value).toFixed(2)]));
  Object.assign(r, { iss_retido: f.iss_retido.checked, aliquota_iss: f.aliquota_iss.value.replace(",", ".").trim(),
    pis_cofins_retidos: f.pis_cofins_retidos.checked });
  return r.iss_retido || r.aliquota_iss || CAMPOS_RET.some((k) => Number(r[k]) > 0) ? r : undefined;
}
function totalRetido(f) {
  const federais = CAMPOS_RET.filter((k) => !["pis", "cofins"].includes(k) || f.pis_cofins_retidos.checked)
    .reduce((s, k) => s + num(f[k].value), 0);
  const iss = f.iss_retido.checked ? num(f.valor.value) * num(f.aliquota_iss.value) / 100 : 0;
  $("#r-liquido").textContent = federais + iss > 0 ? `Retido informado: ${brl(federais + iss)}. O valor oficial de cada retenção é o que sai na nota.` : "";
}

// IBS/CBS da Reforma: o motor oficial da Receita (o mesmo jar da calculadora) classifica o NBS; quem calcula o valor
// exato é a Sefin, dentro da nota. A prévia usa a base de cálculo e as alíquotas de referência do mesmo motor.
let RTC = null;
const pegar = (u) => fetch(u).then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))));
function dataRtc(f) { return f.competencia.value || new Date().toISOString().slice(0, 10); }
async function consultarRtc() {
  const f = $("#f-emitir"), nbs = f.nbs.value.replace(/\D/g, ""), classe = $("#rtc-classe"), escolha = $("#rtc-escolha");
  RTC = null; escolha.hidden = true; $("#rtc-previa").textContent = "";
  $("#rtc").hidden = nbs.length !== 9;
  if (nbs.length !== 9) return;
  classe.textContent = "Consultando o motor oficial…";
  const d = dataRtc(f);
  try {
    const [cls, ind] = await Promise.all([
      pegar(`/api/calculadora/nfse/situacoes-classificacoes-tributarias?nbs=${nbs}&data=${d}`),
      pegar(`/api/calculadora/nfse/indicador-operacao?dataOcorrenciaFatoGerador=${d}&nbs=${nbs}`)]);
    RTC = { cls, ind };
  } catch { classe.textContent = "O motor oficial não respondeu agora. Tente de novo ou marque “Emitir sem o grupo IBS/CBS”."; return; }
  if (!RTC.cls.length || !RTC.ind.length) {
    classe.textContent = "O motor oficial não tem classificação de IBS/CBS para este NBS nesta data. Confira o NBS."; RTC = null; return;
  }
  const opcoes = [];
  for (const c of RTC.cls) for (const i of RTC.ind) opcoes.push({ c, i });
  RTC.opcoes = opcoes;
  if (opcoes.length > 1) {
    escolha.hidden = false;
    f.classe_rtc.innerHTML = opcoes.map((o, k) => `<option value="${k}">CST ${esc(o.c.codigoSituacaoTributaria)} · ${esc(o.c.codigoClassificacaoTributaria)} ${esc(o.c.descricaoClassificacaoTributaria)} · operação ${esc(o.i.cIndOp)}</option>`).join("");
  }
  mostrarClasse(); previa();
}
function opcaoRtc() { return RTC && RTC.opcoes[RTC.opcoes.length > 1 ? Number($("#f-emitir").classe_rtc.value) : 0]; }
function mostrarClasse() {
  const o = opcaoRtc();
  if (!o) return;
  $("#rtc-classe").textContent = `CST ${o.c.codigoSituacaoTributaria} · cClassTrib ${o.c.codigoClassificacaoTributaria}: ${o.c.descricaoClassificacaoTributaria} ` +
    `Operação ${o.i.cIndOp} (${o.i.tipoOperacao}); incide em: ${o.i.localIncidencia}.`;
}
async function aliquotaRef(caminho) {
  try { return (await pegar(`/api/calculadora/dados-abertos/${caminho}`)).aliquotaReferencia; } catch { return null; }
}
async function previa() {
  const f = $("#f-emitir"), saida = $("#rtc-previa"), valor = num(f.valor.value);
  if (!RTC || !valor || f.sem_rtc.checked) { saida.textContent = ""; return; }
  const d = dataRtc(f), emp = (EU?.empresas || []).find((e) => e.id === f.empresa.value);
  const mun = String(f.municipio_ibge.value || emp?.municipio_ibge || "");
  const iss = f.aliquota_iss.value ? valor * num(f.aliquota_iss.value) / 100 : 0;
  try {
    const r = await fetch("/api/calculadora/nfse/base-calculo", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ anoFatoGerador: Number(d.slice(0, 4)), valorServico: valor, iss, pis: num(f.pis.value), cofins: num(f.cofins.value) }) });
    const { baseCalculo } = await r.json();
    const [cbs, uf, munic] = await Promise.all([aliquotaRef(`aliquota-uniao?data=${d}`),
      mun ? aliquotaRef(`aliquota-uf?codigoUf=${mun.slice(0, 2)}&data=${d}`) : null,
      mun ? aliquotaRef(`aliquota-municipio?codigoMunicipio=${mun}&data=${d}`) : null]);
    const pct = (a) => `${Number(a).toLocaleString("pt-BR", { maximumFractionDigits: 2 })}%`;
    const ibs = (Number(uf) || 0) + (Number(munic) || 0);
    saida.textContent = `Prévia: base ${brl(baseCalculo)}` + (cbs != null ? ` · CBS ${pct(cbs)} ≈ ${brl(baseCalculo * cbs / 100)}` : "") +
      (uf != null ? ` · IBS ${pct(ibs)} ≈ ${brl(baseCalculo * ibs / 100)}` : "") + ". O valor oficial é o que a Sefin calcula na nota.";
  } catch { saida.textContent = ""; }
}

// Cancelamento é evento no governo e não tem volta: pede motivo (o governo exige 15+ caracteres) e confirma.
async function cancelar(eid, nid, numero) {
  const codigo = prompt("Motivo do cancelamento:\n1 = erro na emissão\n2 = serviço não prestado\n9 = outro", "1");
  if (codigo === null) return;
  if (!["1", "2", "9"].includes(codigo.trim())) { alert("Digite 1, 2 ou 9."); return; }
  const motivo = prompt("Descreva o motivo (15 caracteres ou mais):", "");
  if (motivo === null) return;
  if (motivo.trim().length < 15) { alert("O motivo precisa ter 15 caracteres ou mais."); return; }
  if (!confirm(`Cancelar a NFS-e${numero ? ` nº ${numero}` : ""}? O cancelamento vai para o governo e não tem volta.`)) return;
  try {
    await api("POST", `/conta/empresas/${eid}/notas/${nid}/cancelar`, { motivo_codigo: codigo.trim(), motivo: motivo.trim() });
    alert("Nota cancelada no governo.");
  } catch (err) { alert(`Não cancelou: ${err.message}`); }
  notas(eid);
}

const quando = (iso) => {
  if (!iso) return "nunca";
  const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 90) return "agora";
  if (s < 3600) return `há ${Math.round(s / 60)} min`;
  if (s < 86400) return `há ${Math.round(s / 3600)} h`;
  return new Date(iso).toLocaleDateString("pt-BR");
};

function chaves(eu) {
  const razao = Object.fromEntries(eu.empresas.map((e) => [e.id, e.razao]));
  $("#chaves").innerHTML = eu.chaves.length ? `<ul class="lista">${eu.chaves.map((c) => `<li><code>${esc(c.prefixo)}…</code> ${esc(c.nome)}
    <span class="chave-escopo">· ${c.empresa_id ? `só ${esc(razao[c.empresa_id] || c.empresa_id)}` : "conta inteira"} · usada ${esc(quando(c.ultimo_uso))}</span>
    <button type="button" class="secundario mini" data-p="${esc(c.prefixo)}" data-n="${esc(c.nome)}">Revogar</button></li>`).join("")}</ul>` : "";
  document.querySelectorAll("#chaves [data-p]").forEach((b) => { b.onclick = async () => {
    if (!confirm(`Revogar a chave "${b.dataset.n}"? O sistema que usa esta chave para de funcionar na hora.`)) return;
    await api("DELETE", `/conta/chaves/${b.dataset.p}`); carregar(); }; });
  const sel = $("#f-chave").empresa_id, atual = sel.value;
  sel.innerHTML = '<option value="">Vale para a conta inteira</option>' + eu.empresas.map((e) => `<option value="${esc(e.id)}">Só ${esc(e.razao)}</option>`).join("");
  sel.value = atual;
}

async function uso() {
  let u;
  try { u = await api("GET", `/conta/uso?dias=${$("#uso-dias").value}`); } catch (e) { return; }
  const nn = (v) => Number(v || 0).toLocaleString("pt-BR");
  const total = u.por_dia.reduce((s, d) => s + d.chamadas, 0), erros = u.por_dia.reduce((s, d) => s + d.erros, 0);
  const emitidas = u.notas_do_mes.reduce((s, e) => s + e.producao, 0), teste = u.notas_do_mes.reduce((s, e) => s + e.teste, 0);
  $("#uso-kpis").innerHTML = `<div><strong>${nn(total)}</strong><span>chamadas em ${u.dias} dias</span></div>
    <div><strong class="${erros ? "tem-erro" : ""}">${nn(erros)}</strong><span>com erro${total ? ` (${((erros / total) * 100).toFixed(1)}%)` : ""}</span></div>
    <div><strong>${nn(emitidas)}</strong><span>notas com valor fiscal no mês</span></div>
    <div><strong>${nn(teste)}</strong><span>notas de teste no mês</span></div>`;
  const mapa = Object.fromEntries(u.por_dia.map((d) => [d.dia, d])), serie = [];
  for (let i = u.dias - 1; i >= 0; i--) {
    const d = new Date(Date.now() - i * 864e5).toLocaleDateString("sv-SE", { timeZone: "America/Sao_Paulo" });
    serie.push(mapa[d] || { dia: d, chamadas: 0, erros: 0 });
  }
  const max = Math.max(1, ...serie.map((d) => d.chamadas)), g = $("#uso-grafico");
  g.style.gridTemplateColumns = `repeat(${serie.length}, 1fr)`;  // CSSOM: a CSP permite
  g.innerHTML = serie.map((d) => { const h = (d.chamadas / max) * 100, he = d.chamadas ? (d.erros / d.chamadas) * h : 0;
    return `<div class="barra-dia" title="${d.dia.split("-").reverse().join("/")}: ${nn(d.chamadas)} chamada(s), ${nn(d.erros)} erro(s)"><span class="ok" data-h="${h - he}"></span><span class="er" data-h="${he}"></span></div>`; }).join("");
  g.querySelectorAll("[data-h]").forEach((x) => { x.style.height = `${x.dataset.h}%`; });  // CSP: sem style="" no HTML
  g.setAttribute("aria-label", `${nn(total)} chamadas em ${u.dias} dias`);
  $("#uso-chaves tbody").innerHTML = u.por_chave.map((k) => `<tr><td><code>${esc(k.chave === "painel" ? "painel" : k.chave + "…")}</code> ${esc(k.nome)}</td>
    <td class="num">${nn(k.chamadas)}</td><td class="num${k.erros ? " tem-erro" : ""}">${nn(k.erros)}</td><td>${esc(quando(k.ultimo))}</td></tr>`).join("")
    || '<tr><td colspan="4" class="dica">Nenhuma chamada no período.</td></tr>';
  $("#uso-rotas tbody").innerHTML = u.por_rota.map((r) => `<tr><td><code>${esc(r.rota)}</code></td><td class="num">${nn(r.chamadas)}</td>
    <td class="num${r.erros ? " tem-erro" : ""}">${nn(r.erros)}</td></tr>`).join("") || '<tr><td colspan="3" class="dica">Nenhuma chamada no período.</td></tr>';
  $("#uso-notas tbody").innerHTML = u.notas_do_mes.map((e) => `<tr><td>${esc(e.razao)}</td><td class="num">${nn(e.producao)}</td><td class="num">${nn(e.teste)}</td>
    <td class="num${e.recusadas ? " tem-erro" : ""}">${nn(e.recusadas)}</td><td class="num">${nn(e.canceladas)}</td></tr>`).join("")
    || '<tr><td colspan="5" class="dica">Nenhuma empresa ainda.</td></tr>';
  webhook(u.webhook);
}

function webhook(w) {
  const tem = Boolean(w && w.webhook), f = $("#f-webhook");
  if (tem && document.activeElement !== f.url) f.url.value = w.webhook.url;
  $("#b-wh-teste").hidden = !tem; $("#b-wh-apagar").hidden = !tem;
  const t = $("#wh-entregas"); t.hidden = !(tem && w.entregas.length);
  $("tbody", t).innerHTML = (w?.entregas || []).map((e) => `<tr><td>${esc(quando(e.criado))}</td><td><code>${esc(e.evento)}</code></td>
    <td class="num">${e.tentativas}</td><td class="${e.ok ? "" : "tem-erro"}">${e.ok ? `entregue (HTTP ${e.status_http})` : e.pendente ? "tentando de novo" : `falhou (${e.status_http ? "HTTP " + e.status_http : "sem resposta"})`}</td></tr>`).join("");
}

async function carregar() {
  try { EU = await api("GET", "/conta/eu"); } catch (e) {
    $("#fora").hidden = false; $("#dentro").hidden = true; $("#quem").textContent = "";
    document.body.classList.remove("logado");
    $("#link-sair").hidden = true;
    $("#fora-erro").textContent = e.status === 401 ? "" : e.message;
    api("GET", "/conta/planos").then((p) => { $("#google-caixa").hidden = !p.login_google; }).catch(() => {});
    return;
  }
  const { planos } = await api("GET", "/conta/planos");
  $("#fora").hidden = true; $("#dentro").hidden = false; $("#link-sair").hidden = false;
  document.body.classList.add("logado");
  $("#quem").textContent = EU.usuario.nome || EU.usuario.email;
  $("#quem").title = EU.usuario.email;
  const base = (EU.usuario.nome || EU.usuario.email.split("@")[0]).trim();
  $("#avatar").textContent = (base.split(/[\s._+-]+/).filter(Boolean).slice(0, 2).map((p) => p[0]).join("") || "?").toUpperCase();
  $("#senha-caixa").hidden = EU.usuario.via !== "senha";
  // Senha temporária (cadastro feito pelo admin ou senha nova): só a troca aparece até o cliente criar a dele.
  // Para antes de carregar empresas e NF-e, que o servidor recusa (403 trocar_senha) enquanto a senha for temporária.
  const temporaria = Boolean(EU.usuario.trocar_senha);
  $("#dentro").classList.toggle("so-senha", temporaria);
  document.body.classList.toggle("so-senha", temporaria);
  $("#senha-temporaria-aviso").hidden = !temporaria;
  $("#senha-caixa h2").textContent = temporaria ? "Crie a sua senha" : "Trocar senha";
  $("#f-senha button[type=submit]").textContent = temporaria ? "Criar senha" : "Trocar";
  $("#f-senha").atual.placeholder = temporaria ? "a senha temporária que você recebeu" : "";
  if (temporaria) { mostrarAba("conta"); return; }
  const amb = $("#ambiente");
  amb.hidden = false;
  amb.textContent = EU.producao ? "Escolha em cada nota: Teste (sem valor fiscal) ou Valor fiscal (nota de verdade)."
    : "Por enquanto dá para emitir só nota de teste, sem valor fiscal. A emissão de notas de verdade ainda não foi liberada neste servidor.";
  amb.classList.toggle("faixa-teste", !EU.producao);
  const fiscal = $('#f-emitir input[value="producao"]');
  fiscal.disabled = !EU.producao;
  if (!EU.producao) $('#f-emitir input[value="teste"]').checked = true;
  marcarAmbiente();
  plano(EU, planos); empresas(EU); chaves(EU); nfeEmpresas(EU); empresaAtual(EU); passos(EU); carregarClientes(); statusEmpresas();
  uso();
}

// Quadro "Comece por aqui": aparece até alguma empresa ter certificado (sem ele nem a nota de teste sai).
function passos(eu) {
  const comEmpresa = eu.empresas.length > 0, comCert = eu.empresas.some((e) => e.certificado);
  $("#passos").hidden = comCert;
  $("#passo-empresa").classList.toggle("feito", comEmpresa);
  $("#passo-cert").classList.toggle("feito", comCert);
  $("#ir-empresa").hidden = comEmpresa;
  $("#ir-cert").hidden = !comEmpresa || comCert;
  $(".empresa-barra").classList.toggle("sem-empresa", !comEmpresa);
  $("#dentro").classList.toggle("sem-certificado", !comCert);  // sem certificado nada sai: os formulários esperam
  for (const f of [$("#f-emitir"), fNfe]) for (const b of f.querySelectorAll('button[type="submit"]')) b.disabled = !comEmpresa || (f === fNfe && b.disabled);
  // Quem acabou de chegar cai em Empresas (o primeiro passo); depois, em Emitir.
  if (!ABA_ESCOLHIDA) { ABA_ESCOLHIDA = comEmpresa ? "emitir" : "empresas"; mostrarAba(ABA_ESCOLHIDA); }
}
function irParaEmpresa() {
  if (!EU?.empresas.length) { abrirNovaEmpresa(); return; }
  mostrarAba("empresas", true);
  $("#empresas-cartao").scrollIntoView({ behavior: "smooth", block: "start" });
}
$("#ir-empresa").onclick = irParaEmpresa;
for (const a of document.querySelectorAll(".ir-empresas")) a.onclick = (ev) => { ev.preventDefault(); irParaEmpresa(); };
$("#ir-cert").onclick = () => {
  mostrarAba("empresas");
  const f = $("#f-cert");
  $("#bloco-cert").open = true;
  f.scrollIntoView({ behavior: "smooth", block: "center" });
  f.pfx.focus({ preventScroll: true });
};

// Menu no celular: a lateral vira gaveta aberta pelo botão da barra de cima.
function menuCelular(aberto) {
  document.body.classList.toggle("menu-aberto", aberto);
  $("#abrir-menu").setAttribute("aria-expanded", String(aberto));
  $("#abrir-menu").setAttribute("aria-label", aberto ? "Fechar menu" : "Abrir menu");
}
$("#abrir-menu").onclick = () => menuCelular(!document.body.classList.contains("menu-aberto"));
$("#veu").onclick = () => menuCelular(false);
for (const a of document.querySelectorAll(".lateral a")) a.addEventListener("click", () => menuCelular(false));
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && document.body.classList.contains("menu-aberto")) { menuCelular(false); $("#abrir-menu").focus(); } });

// ---------------------------------------------------------------- abas do painel (o endereço guarda a aba: #notas)
const ABAS = ["emitir", "notas", "empresas", "clientes", "integracao", "conta"];
const TITULOS = {
  emitir: ["Emitir nota", "Nota de serviço ou de produto, de teste ou com valor fiscal."],
  notas: ["Notas emitidas", "PDF, XML, cancelamento e carta de correção."],
  empresas: ["Empresas", "Os CNPJs que emitem notas e os certificados de cada um."],
  clientes: ["Clientes", "Quem recebe as suas notas, salvo para não digitar de novo. CPF ou CNPJ."],
  integracao: ["Integração (API)", "Para o seu sistema emitir sozinho. Quem usa só a tela pode ignorar."],
  conta: ["Minha conta", "Plano e senha."],
};
let ABA_ESCOLHIDA = ABAS.includes(location.hash.slice(1)) ? location.hash.slice(1) : null;
function mostrarAba(aba, escolhida = false) {
  if (escolhida) ABA_ESCOLHIDA = aba;
  for (const el of document.querySelectorAll("#dentro > [data-aba]")) el.classList.toggle("fora-da-aba", !el.dataset.aba.split(" ").includes(aba));
  const [titulo, sub] = TITULOS[aba] || ["", ""];
  $("#titulo-aba").textContent = titulo; $("#sub-aba").textContent = sub;
  document.title = `${titulo} · Nota Aberta`;
  document.body.dataset.aba = aba;
  for (const a of document.querySelectorAll(".menu [data-ir]")) {
    const ativa = a.dataset.ir === aba;
    a.classList.toggle("ativa", ativa);
    if (ativa) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  if (escolhida && location.hash !== `#${aba}`) history.replaceState(null, "", `#${aba}`);
}
for (const a of document.querySelectorAll(".menu [data-ir]")) a.onclick = (ev) => { ev.preventDefault(); mostrarAba(a.dataset.ir, true); scrollTo(0, 0); };
addEventListener("hashchange", () => { const h = location.hash.slice(1); if (ABAS.includes(h)) mostrarAba(h, true); });
mostrarAba(ABA_ESCOLHIDA || "emitir");

// Serviço ou produto: um formulário por vez. A escolha fica lembrada neste navegador.
function mostrarTipo(tipo) {
  for (const el of document.querySelectorAll("[data-tipo]")) el.hidden = el.dataset.tipo !== tipo;
  try { localStorage.setItem("na_tipo_nota", tipo); } catch { /* sem armazenamento */ }
}
for (const r of document.querySelectorAll('input[name="tipo_nota"]')) r.onchange = () => mostrarTipo(r.value);
{
  let t = "servico";
  try { t = localStorage.getItem("na_tipo_nota") === "produto" ? "produto" : "servico"; } catch { /* sem armazenamento */ }
  document.querySelector(`input[name="tipo_nota"][value="${t}"]`).checked = true;
  mostrarTipo(t);
}

// ---------------------------------------------------------------- configurar a empresa escolhida (aba Empresas)
// Uma empresa por vez, em 4 etapas: certificado, nota de serviço, nota de produto, cupom. A etapa que falta abre sozinha.
function configurarEmpresa(eid) {
  const e = (EU?.empresas || []).find((x) => x.id === eid);
  for (const l of document.querySelectorAll(".empresa-linha")) {
    const ativa = l.dataset.eid === eid;
    l.classList.toggle("ativa", ativa); $(".el-config", l).textContent = ativa ? "Configurando" : "Configurar";
  }
  if (!e) return;
  const c = e.certificado;
  $("#cad-empresa-nome").textContent = e.razao;
  $("#config-info").textContent = `${fmtDoc(e.cnpj)} · ${REGIMES[e.regime] || e.regime}`;
  const ce = $("#cert-estado");
  ce.textContent = c ? `guardado · válido até ${dataBr(c.valido_ate)}` : "falta";
  ce.classList.toggle("ok", !!c); ce.classList.toggle("falta", !c);
  $("#apagar-cert").hidden = !c;
  $("#b-cert").textContent = c ? "Trocar certificado" : "Guardar certificado";
  const se = $("#servico-estado");
  se.textContent = c ? "pronta" : "precisa do certificado";
  se.classList.toggle("ok", !!c); se.classList.toggle("falta", !c);
  for (const f of [fDados, fFiscal, fCert]) f.dataset.eid = eid;
  fDados.razao.value = e.razao; fDados.regime.value = e.regime;
  $("#dados-estado").textContent = REGIMES[e.regime] || e.regime; $("#r-dados").textContent = "";
  fFiscal.inscricao_municipal.value = e.inscricao_municipal || "";
  fFiscal.regime_especial.value = e.regime_especial || "0";
  $("#r-cert").textContent = ""; $("#r-fiscal").textContent = "";
  $("#bloco-cert").open = !c;
}
const fCert = $("#f-cert"), fFiscal = $("#f-fiscal"), fDados = $("#f-dados");
// O formulário só grava na empresa que o preencheu, e só se ela ainda é a escolhida no alto da tela.
function donoDoForm(f, saida) {
  if (f.dataset.eid && f.dataset.eid === selAtual.value) return f.dataset.eid;
  saida.textContent = "A empresa da tela mudou. Confira os dados e salve de novo.";
  configurarEmpresa(selAtual.value);
  return null;
}
fDados.onsubmit = async (ev) => {
  ev.preventDefault();
  const eid = donoDoForm(fDados, $("#r-dados"));
  if (!eid) return;
  const e = EU.empresas.find((x) => x.id === eid);
  const mudouRegime = e && fDados.regime.value !== e.regime;
  if (mudouRegime && !confirm(`Trocar o regime de ${REGIMES[e.regime]} para ${REGIMES[fDados.regime.value]}? Vale para as próximas notas.`)) return;
  try {
    await api("PATCH", `/conta/empresas/${eid}`, { razao: fDados.razao.value.trim(), regime: fDados.regime.value });
    await carregar();
    if (mudouRegime) { campoSimples(); carregarNfe(eid); }
    $("#r-dados").textContent = mudouRegime ? "Salvo. Confira a nota de produto: o regime normal pede a tributação de cada item." : "Salvo.";
  } catch (err) { $("#r-dados").textContent = err.message; }
};
fCert.onsubmit = async (ev) => {
  ev.preventDefault();
  const saida = $("#r-cert"), arquivo = fCert.pfx.files[0], eid = donoDoForm(fCert, $("#r-cert"));
  if (!eid) return;
  if (!arquivo || arquivo.size > 64 * 1024) { saida.textContent = "Escolha o arquivo .pfx (até 64 KB)."; return; }
  const bytes = new Uint8Array(await arquivo.arrayBuffer());
  let bin = "";
  for (let i = 0; i < bytes.length; i += 8192) bin += String.fromCharCode(...bytes.subarray(i, i + 8192));
  try {
    const r = await api("POST", `/conta/empresas/${eid}/certificado`, { pfx_base64: btoa(bin), senha: fCert.senha.value });
    fCert.reset(); await carregar(); saida.textContent = `Guardado, válido até ${dataBr(r.valido_ate)}.`;
  } catch (err) { saida.textContent = err.message; }
};
$("#apagar-cert").onclick = async () => {
  if (!confirm("Apagar o certificado desta empresa? Ele some do cofre e as notas param até guardar outro.")) return;
  const eid = donoDoForm(fCert, $("#r-cert"));
  if (!eid) return;
  try { await api("DELETE", `/conta/empresas/${eid}/certificado`); carregar(); } catch (err) { $("#r-cert").textContent = err.message; }
};
fFiscal.onsubmit = async (ev) => {
  ev.preventDefault();
  try {
    const eid = donoDoForm(fFiscal, $("#r-fiscal"));
    if (!eid) return;
    const r = await api("PATCH", `/conta/empresas/${eid}`,
      { inscricao_municipal: fFiscal.inscricao_municipal.value.trim(), regime_especial: fFiscal.regime_especial.value });
    fFiscal.inscricao_municipal.value = r.inscricao_municipal; $("#r-fiscal").textContent = "Salvo: vale para as próximas notas.";
    const e = EU.empresas.find((x) => x.id === eid);
    if (e) { e.inscricao_municipal = r.inscricao_municipal; e.regime_especial = fFiscal.regime_especial.value; }
  } catch (err) { $("#r-fiscal").textContent = err.message; }
};

// Adicionar empresa: janela própria, fora do meio da lista.
const dlgEmpresa = $("#dlg-empresa");
function abrirNovaEmpresa() {
  mostrarAba("empresas", true);
  $("#r-empresa").textContent = "";
  dlgEmpresa.showModal();
  $("#f-empresa").cnpj.focus();
}
$("#abrir-nova-empresa").onclick = abrirNovaEmpresa;
$("#fechar-dlg-empresa").onclick = () => dlgEmpresa.close();
$("#fechar-nova-empresa").onclick = () => dlgEmpresa.close();
dlgEmpresa.addEventListener("click", (ev) => { if (ev.target === dlgEmpresa) dlgEmpresa.close(); });  // clique fora fecha

// Uma empresa escolhida vale para a tela toda: os dois formulários e as duas listas de notas.
const selAtual = $("#empresa-atual");
selAtual.onchange = () => {
  const eid = selAtual.value;
  try { localStorage.setItem("na_empresa", eid); } catch { /* sem armazenamento */ }
  const fs = $("#f-emitir").empresa;
  if (fs.value !== eid) { fs.value = eid; fs.dispatchEvent(new Event("change")); }
  if (selNfe.value !== eid) { selNfe.value = eid; selNfe.dispatchEvent(new Event("change")); }
  configurarEmpresa(eid);
};
function empresaAtual(eu) {
  const atual = selAtual.value || (() => { try { return localStorage.getItem("na_empresa") || ""; } catch { return ""; } })();
  selAtual.innerHTML = eu.empresas.length ? eu.empresas.map((e) => `<option value="${esc(e.id)}">${esc(e.razao)} · ${esc(e.cnpj)}</option>`).join("")
    : '<option value="">Nenhuma empresa cadastrada</option>';
  selAtual.disabled = !eu.empresas.length;
  if (eu.empresas.some((e) => e.id === atual)) selAtual.value = atual;
  const eid = selAtual.value;
  if (eid && $("#f-emitir").empresa.value !== eid) { $("#f-emitir").empresa.value = eid; campoSimples(); notas(eid); lembrarServico(); }
  if (eid && selNfe.value !== eid) { selNfe.value = eid; carregarNfe(eid); }
  configurarEmpresa(eid);
}

// O último serviço emitido por empresa fica lembrado (código, NBS, descrição), porque quase sempre se repete.
const chaveServico = (eid) => `na_servico_${eid}`;
function lembrarServico() {
  const f = $("#f-emitir"); let s = null;
  try { s = JSON.parse(localStorage.getItem(chaveServico(f.empresa.value)) || "null"); } catch { /* sem armazenamento */ }
  if (!s) return;
  if (!f.codigo_servico.value) f.codigo_servico.value = s.codigo_servico || "";
  if (!f.nbs.value && s.nbs) { f.nbs.value = s.nbs; consultarRtc(); }
  if (!f.descricao.value) f.descricao.value = s.descricao || "";
}
function guardarServico(f) {
  try { localStorage.setItem(chaveServico(f.empresa.value), JSON.stringify({ codigo_servico: f.codigo_servico.value, nbs: f.nbs.value, descricao: f.descricao.value })); } catch { /* sem armazenamento */ }
}

$("#f-emitir").onsubmit = async (ev) => {
  ev.preventDefault();
  const f = ev.target, saida = $("#r-emitir");
  const tomador = f.doc.value.trim() ? { documento: f.doc.value, nome: f.nome.value, email: f.email.value, ...enderecoDoForm(f) } : undefined;
  saida.textContent = "Enviando ao governo…";
  try {
    const ambiente = f.ambiente.value;
    if (ambiente === "producao" && !confirm("Emitir NOTA COM VALOR FISCAL? Ela vale para a Receita e para a prefeitura.")) { saida.textContent = ""; return; }
    const n = await api("POST", `/conta/empresas/${f.empresa.value}/notas`, { codigo_servico: f.codigo_servico.value, descricao: f.descricao.value,
      valor: f.valor.value, tomador, ambiente, competencia: f.competencia.value, nbs: f.nbs.value.replace(/\D/g, ""),
      retencoes: retencoesDoForm(f), ibscbs: ibscbsDoForm(f), aliquota_simples: aliquotaSimplesDoForm(f), ref: `painel-${Date.now()}` });
    if (n.status === "emitida") guardarServico(f);
    saida.textContent = n.status === "emitida" ? `Nota emitida${n.numero_nfse ? ` nº ${n.numero_nfse}` : ""}. O PDF está em Notas emitidas.`
      : n.status === "desconhecida" ? "O governo não respondeu. Ela aparece na lista assim que confirmar." : `Recusada: ${n.erros.map((x) => x.dica || x.mensagem).join("; ")}`;
    carregar();
  } catch (err) { saida.textContent = err.message; }
};
$("#f-emitir").empresa.onchange = (ev) => { campoSimples(); notas(ev.target.value); previa(); };
// Alíquota do Simples (pTotTribSN): só ME/EPP optante informa; MEI e regime normal o governo recusa (E0710 a E0713).
// A última usada fica lembrada neste navegador, por empresa, porque muda pouco de uma nota para outra.
const chaveSimples = (eid) => `na_simples_${eid}`;
function campoSimples() {
  const f = $("#f-emitir"), op = f.empresa.selectedOptions[0], simples = Boolean(op) && op.dataset.regime === "simples";
  $("#l-simples").hidden = !simples;
  if (!simples) { f.aliquota_simples.value = ""; return; }
  try { f.aliquota_simples.value = localStorage.getItem(chaveSimples(f.empresa.value)) || ""; } catch { /* sem armazenamento */ }
}
function aliquotaSimplesDoForm(f) {
  if ($("#l-simples").hidden) return undefined;
  const v = f.aliquota_simples.value.trim();
  try { localStorage.setItem(chaveSimples(f.empresa.value), v); } catch { /* sem armazenamento */ }
  return v || undefined;
}
// Sem escolha explícita o servidor pergunta ao mesmo motor; a escolha só vai quando o NBS tem mais de uma opção.
function ibscbsDoForm(f) {
  if (f.sem_rtc.checked) return false;
  const o = RTC && RTC.opcoes.length > 1 ? opcaoRtc() : null;
  return o ? { cst: o.c.codigoSituacaoTributaria, cclass_trib: o.c.codigoClassificacaoTributaria, cind_op: o.i.cIndOp } : undefined;
}
{
  const f = $("#f-emitir");
  f.nbs.addEventListener("change", consultarRtc);
  f.competencia.addEventListener("change", consultarRtc);
  f.classe_rtc.addEventListener("change", () => { mostrarClasse(); previa(); });
  f.sem_rtc.addEventListener("change", previa);
  for (const k of ["valor", "aliquota_iss", "pis", "cofins", "irrf", "csll", "inss"]) f[k].addEventListener("input", () => { previa(); totalRetido(f); });
  for (const k of ["iss_retido", "pis_cofins_retidos"]) f[k].addEventListener("change", () => totalRetido(f));
  // E0237: ISS retido pelo tomador exige o endereço dele. Abre a seção na hora para ninguém esquecer.
  f.iss_retido.addEventListener("change", () => {
    if (f.iss_retido.checked && !f.cep.value.trim()) {
      $("#end-tomador").open = true;
      $("#r-cep").textContent = "Com ISS retido, o endereço do cliente é obrigatório: preencha CEP, número e bairro.";
    }
  });
}
$("#f-emitir").cep.addEventListener("blur", () => buscarCep($("#f-emitir")));
// Contador da descrição: o PDF mostra até uns 1.300 caracteres; a nota guarda até 2.000.
{
  const d = $("#f-emitir").descricao, conta = () => { const n = d.value.length; $("#desc-conta").textContent = n ? `${n}/2000` : ""; };
  d.addEventListener("input", conta);
}
// Competência começa em hoje (horário de Brasília pelo relógio da pessoa) e fica aberta: serviço de outubro emitido em novembro.
$("#f-emitir").competencia.value = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);

// O botão diz o que vai sair: "nota de teste" ou "nota com valor fiscal" (vermelho), para ninguém emitir fiscal sem ver.
function marcarAmbiente() {
  const fiscal = $("#f-emitir").ambiente.value === "producao", b = $("#b-emitir");
  b.textContent = fiscal ? "Emitir nota com valor fiscal" : "Emitir nota de teste";
  b.classList.toggle("botao-fiscal", fiscal);
}
document.querySelectorAll('#f-emitir input[name="ambiente"]').forEach((r) => { r.onchange = marcarAmbiente; });

$("#f-empresa").onsubmit = async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  try {
    const nova = await api("POST", "/conta/empresas", { cnpj: f.cnpj.value, razao: f.razao.value, municipio_ibge: Number(f.municipio.value), regime: f.regime.value });
    f.reset(); f.municipio.innerHTML = '<option value="">Escolha a UF</option>'; f.municipio.disabled = true;
    dlgEmpresa.close();
    $("#r-empresa").textContent = "";
    try { localStorage.setItem("na_empresa", nova.id); } catch { /* sem armazenamento */ }
    selAtual.value = "";  // empresaAtual() escolhe a nova
    await carregar();
    $("#bloco-cert").open = true; $("#empresa-config").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) { $("#r-empresa").textContent = err.message; }
};

$("#f-chave").onsubmit = async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const r = await api("POST", "/conta/chaves", { nome: f.nome.value, empresa_id: f.empresa_id.value || undefined });
  const p = $("#chave-nova"); p.hidden = false; p.textContent = `Sua chave: ${r.chave} (${r.aviso})`;
  f.nome.value = ""; carregar();
};

// ---------------------------------------------------------------- entrar / criar conta
function modoLogin(modo) {
  const f = $("#f-login");
  f.dataset.modo = modo;
  document.querySelectorAll("#fora .aba").forEach((a) => { const on = a.dataset.aba === modo; a.classList.toggle("ativa", on); a.setAttribute("aria-selected", on); });
  f.querySelectorAll(".so-cadastro").forEach((x) => { x.hidden = modo !== "cadastro"; });
  f.senha.autocomplete = modo === "cadastro" ? "new-password" : "current-password";
  $("#b-login").textContent = modo === "cadastro" ? "Criar conta" : "Entrar";
  $("#r-login").textContent = "";
}
document.querySelectorAll("#fora .aba").forEach((a) => { a.onclick = () => modoLogin(a.dataset.aba); });
if (location.hash === "#criar-conta") modoLogin("cadastro");
$("#f-login").onsubmit = async (ev) => {
  ev.preventDefault();
  const f = ev.target, cadastro = f.dataset.modo === "cadastro";
  $("#r-login").textContent = cadastro ? "Criando…" : "Entrando…";
  try {
    await api("POST", cadastro ? "/entrar/cadastro" : "/entrar/senha", { email: f.email.value, senha: f.senha.value, nome: f.nome.value });
    f.reset(); $("#r-login").textContent = ""; carregar();
  } catch (e) { $("#r-login").textContent = e.message; }
};

// ---------------------------------------------------------------- uso, webhook e senha
$("#uso-dias").onchange = uso;
$("#f-webhook").onsubmit = async (ev) => {
  ev.preventDefault();
  try {
    const r = await api("PUT", "/conta/webhook", { url: ev.target.url.value });
    const p = $("#wh-segredo"); p.hidden = false;
    p.textContent = `Segredo da assinatura: ${r.segredo} (guarde agora: ele não aparece de novo)`;
    $("#r-webhook").textContent = "URL salva."; uso();
  } catch (e) { $("#r-webhook").textContent = e.message; }
};
$("#b-wh-teste").onclick = async () => {
  $("#r-webhook").textContent = "Enviando…";
  try {
    const r = await api("POST", "/conta/webhook/teste");
    $("#r-webhook").textContent = r.ok ? `Seu sistema respondeu ${r.status_http}.` : `Seu sistema não respondeu 2xx (${r.status_http ? "HTTP " + r.status_http : r.resposta}).`;
    uso();
  } catch (e) { $("#r-webhook").textContent = e.message; }
};
$("#b-wh-apagar").onclick = async () => {
  if (!confirm("Apagar o webhook? Seu sistema deixa de receber os avisos.")) return;
  await api("DELETE", "/conta/webhook"); $("#f-webhook").reset(); $("#wh-segredo").hidden = true; uso();
};
$("#f-senha").onsubmit = async (ev) => {
  ev.preventDefault();
  try { await api("POST", "/conta/senha", { atual: ev.target.atual.value, nova: ev.target.nova.value });
    ev.target.reset(); $("#r-senha").textContent = "Senha trocada.";
    if ($("#dentro").classList.contains("so-senha")) carregar();
  } catch (e) { $("#r-senha").textContent = e.message; }
};

// UF e município vêm das tabelas da própria calculadora (motor da Receita).
fetch("/api/calculadora/dados-abertos/ufs").then((r) => r.json()).then((ufs) => {
  const sel = $("#f-empresa").uf;
  sel.innerHTML = '<option value="">Escolha</option>' + ufs.sort((a, b) => a.sigla.localeCompare(b.sigla)).map((u) => `<option>${esc(u.sigla)}</option>`).join("");
  sel.onchange = async () => {
    const m = $("#f-empresa").municipio;
    m.disabled = true;
    const lista = await (await fetch(`/api/calculadora/dados-abertos/ufs/municipios?siglaUf=${encodeURIComponent(sel.value)}`)).json();
    m.innerHTML = lista.map((x) => `<option value="${x.codigo}">${esc(x.nome)}</option>`).join(""); m.disabled = false;
  };
}).catch(() => {});

// ---------------------------------------------------------------- NF-e de produto (modelo 55)
// O servidor monta, assina e manda à SEFAZ da UF da empresa; aqui só se junta o pedido e se mostra o que voltou.
const ESTADOS_NFE = { ...ESTADOS, denegada: "Denegada" };
const fNfe = $("#f-nfe"), fCad = $("#f-nfe-cadastro"), selNfe = $("#nfe-empresa");

function nfeEmpresas(eu) {
  const atual = selNfe.value;
  selNfe.innerHTML = eu.empresas.length ? eu.empresas.map((e) => `<option value="${esc(e.id)}">${esc(e.razao)}</option>`).join("")
    : '<option value="">Cadastre uma empresa primeiro</option>';
  if (atual) selNfe.value = atual;
  const fiscal = fNfe.querySelector('input[value="producao"]');
  fiscal.disabled = !eu.producao;
  if (!eu.producao) fNfe.querySelector('input[value="teste"]').checked = true;
  marcarAmbienteNfe();
  if (!$("#nfe-itens").children.length) linhaItem();
  if (selNfe.value) carregarNfe(selNfe.value);
}

let NFE_PRONTO = false;
const fNfce = $("#f-nfce-cadastro");
async function carregarNfce(eid) {
  let cad;
  try { cad = await api("GET", `/conta/empresas/${eid}/nfce/cadastro`); } catch { return; }
  if (selNfe.value !== eid) return;
  fNfce.dataset.eid = eid;
  for (const k of ["serie_teste", "serie_producao", "csc_id_teste", "csc_id_producao"]) fNfce[k].value = cad[k] || "";
  fNfce.proximo_producao.value = ""; fNfce.proximo_producao.placeholder = String(cad.proximo_producao);
  fNfce.csc_teste.value = ""; fNfce.csc_producao.value = "";
  for (const amb of ["teste", "producao"]) {
    const id = cad[`csc_id_${amb}`];
    $(`#csc-${amb}-estado`).textContent = id ? `· guardado (ID ${id})` : cad.qrcode_versao?.[amb] === "2" ? "· falta"
      : cad.qrcode_versao?.[amb] === "3" ? `· não precisa em ${cad.uf}` : "";
  }
  const faltaCsc = cad.csc_faltando || [];
  const est = $("#nfce-cadastro-resumo");
  est.textContent = !NFE_PRONTO ? "complete a NF-e primeiro"
    : faltaCsc.length ? `falta o CSC de ${faltaCsc.map((a) => (a === "producao" ? "valor fiscal" : "teste")).join(" e de ")}`
    : `pronto · série ${cad.serie_producao}, próxima nº ${cad.proximo_producao}`;
  est.classList.toggle("ok", NFE_PRONTO && !faltaCsc.length); est.classList.toggle("falta", NFE_PRONTO && faltaCsc.length > 0);
  for (const el of fNfce.elements) el.disabled = !NFE_PRONTO;
}
fNfce.onsubmit = async (ev) => {
  ev.preventDefault();
  const d = {}, saida = $("#r-nfce-cadastro");
  for (const k of ["serie_teste", "serie_producao", "proximo_producao", "csc_id_teste", "csc_teste", "csc_id_producao", "csc_producao"]) {
    const v = fNfce[k].value.trim();
    if (v) d[k] = v;
  }
  // ID sem o código (ou o contrário) só vale se o outro já está guardado: o servidor pede os dois juntos.
  for (const amb of ["teste", "producao"]) if (!d[`csc_${amb}`]) delete d[`csc_id_${amb}`];
  const eid = confereEmpresaDoForm(fNfce, saida);
  if (!eid) return;
  try { await api("PUT", `/conta/empresas/${eid}/nfce/cadastro`, d); saida.textContent = "NFC-e salva."; carregarNfce(eid); statusEmpresas(); }
  catch (err) { saida.textContent = err.message; }
};
function irCadastroProduto(eid) {
  mostrarAba("empresas", true);
  if (eid && selAtual.value !== eid) { selAtual.value = eid; selAtual.dispatchEvent(new Event("change")); }
  const sec = $("#empresa-config");
  $(NFE_PRONTO ? "#nfce-cadastro-caixa" : "#nfe-cadastro-caixa").open = true;
  sec.scrollIntoView({ behavior: "smooth", block: "start" });
}
for (const a of document.querySelectorAll(".ir-cad-produto")) a.onclick = (ev) => { ev.preventDefault(); irCadastroProduto(); };

// Em cada empresa: o que está pronto e o que falta (certificado, NF-e, NFC-e), com atalho para completar.
async function statusEmpresas() {
  for (const art of document.querySelectorAll("#empresas .empresa-linha[data-eid]")) {
    const eid = art.dataset.eid, emp = EU.empresas.find((x) => x.id === eid), ul = $(".e-status", art);
    if (!emp) continue;
    let nfe = null, nfce = null;
    try { [nfe, nfce] = await Promise.all([api("GET", `/conta/empresas/${eid}/nfe/cadastro`), api("GET", `/conta/empresas/${eid}/nfce/cadastro`)]); } catch { /* sem NF-e */ }
    const temNfe = nfe && ["simples", "mei", "normal"].includes(nfe.regime);
    const itens = [
      [!!emp.certificado, "Certificado", emp.certificado ? "guardado" : "falta"],
      [!!emp.certificado, "Serviço", emp.certificado ? "pronta" : "após o certificado"],
    ];
    if (temNfe) {
      itens.push([nfe.pronto, "Produto", nfe.pronto ? "pronta" : "falta IE e endereço"]);
      const falta = (nfce?.csc_faltando || []).length;
      itens.push([nfe.pronto && !falta, "Cupom", !nfe.pronto ? "após a NF-e" : falta ? "falta o CSC" : "pronto"]);
    }
    ul.innerHTML = itens.map(([ok, nome, txt]) => `<li class="${ok ? "ok" : "falta"}" title="${esc(nome)}: ${esc(txt)}"><span class="marca-st" aria-hidden="true">${ok ? "✓" : "!"}</span>${esc(nome)}${ok ? "" : `: ${esc(txt)}`}</li>`).join("");
  }
}

// Os formulários de cadastro levam a marca da empresa que preencheu (dataset.eid). Ao trocar de empresa eles ficam
// vazios e travados até a resposta dela chegar; resposta atrasada de outra empresa é descartada; salvar confere a marca.
// (Bug de 23/12/2026: ao abrir o painel, a resposta da 1ª empresa chegava depois e enchia o formulário da escolhida.)
function travarCadastro(f, eid) {
  if (f.dataset.eid === eid) return;
  delete f.dataset.eid;
  for (const el of f.elements) { if (el.name && el.type !== "submit" && el.type !== "button") el.value = ""; el.disabled = true; }
}
function confereEmpresaDoForm(f, saida) {
  const eid = f.dataset.eid;
  if (eid && eid === selAtual.value && eid === selNfe.value) return eid;
  saida.textContent = "A empresa da tela mudou. Confira os dados da empresa escolhida e salve de novo.";
  if (selAtual.value) carregarNfe(selAtual.value);
  return null;
}
async function carregarNfe(eid) {
  travarCadastro(fCad, eid); travarCadastro(fNfce, eid);
  const cad = await api("GET", `/conta/empresas/${eid}/nfe/cadastro`);
  if (selNfe.value !== eid) return;
  for (const el of fCad.elements) el.disabled = false;
  fCad.dataset.eid = eid;
  for (const k of ["ie", "fantasia", "telefone", "cep", "logradouro", "numero", "complemento", "bairro", "municipio", "serie_teste", "serie_producao"]) fCad[k].value = cad[k] || "";
  fCad.proximo_producao.placeholder = String(cad.proximo_producao);
  const regimeOk = ["simples", "mei", "normal"].includes(cad.regime);
  if (REGIME_NFE !== cad.regime) {  // tributação dos itens muda com o regime: recomeça a tabela
    REGIME_NFE = cad.regime;
    $("#th-trib").textContent = cad.regime === "normal" ? "Tributação" : "CSOSN";
    $("#nfe-itens").innerHTML = ""; linhaItem();
  }
  const emp = (EU?.empresas || []).find((x) => x.id === eid);
  $("#cad-empresa-nome").textContent = emp ? emp.razao : "";
  const est = $("#nfe-cadastro-resumo");
  est.textContent = !regimeOk ? "regime sem NF-e por aqui"
    : cad.pronto ? `pronto · ${cad.uf}, série ${cad.serie_producao || 1}, próxima nº ${cad.proximo_producao}` : "falta inscrição estadual e endereço";
  est.classList.toggle("ok", regimeOk && cad.pronto); est.classList.toggle("falta", regimeOk && !cad.pronto);
  NFE_PRONTO = regimeOk && cad.pronto;
  carregarNfce(eid);
  $("#b-nfe").disabled = !(regimeOk && cad.pronto);
  fNfe.classList.toggle("escondido", !(regimeOk && cad.pronto));
  $("#nfe-falta-cadastro").hidden = !regimeOk || cad.pronto;
  if (!$("#f-inut").serie.value) $("#f-inut").serie.value = cad.serie_teste || 1;
  notasNfe(eid);
  inutilizacoes(eid);
}

// Inutilização: mostra os números pulados (o servidor calcula) e um clique preenche o formulário.
async function inutilizacoes(eid) {
  let r;
  try { r = await api("GET", `/conta/empresas/${eid}/nfe/inutilizacoes`); } catch (e) { return; }
  if (selNfe.value !== eid) return;
  const faixa = (x) => (x.inicio === x.fim ? `nº ${x.inicio}` : `nº ${x.inicio} a ${x.fim}`);
  $("#nfe-pulados").innerHTML = r.numeros_pulados.length
    ? `<p><strong>Números pulados:</strong> ${r.numeros_pulados.map((x) => `<button type="button" class="secundario mini" data-pul='${esc(JSON.stringify(x))}'>${x.producao ? "" : "teste · "}série ${esc(x.serie)} · ${esc(faixa(x))}</button>`).join(" ")}</p>`
    : '<p class="dica">Nenhum número pulado nas séries desta empresa.</p>';
  document.querySelectorAll("#nfe-pulados [data-pul]").forEach((b) => { b.onclick = () => {
    const x = JSON.parse(b.dataset.pul), f = $("#f-inut");
    f.serie.value = x.serie; f.inicio.value = x.inicio; f.fim.value = x.fim;
    f.querySelector(`input[name=ambiente][value=${x.producao ? "producao" : "teste"}]`).checked = true; f.justificativa.focus();
  }; });
  const base = `/conta/empresas/${esc(eid)}/nfe/inutilizacoes`;
  $("#nfe-inuts").innerHTML = r.inutilizacoes.length ? `<ul class="lista">${r.inutilizacoes.map((i) => `<li>${i.producao ? "" : '<span class="etiqueta">teste</span> '}série ${esc(i.serie)} · ${esc(faixa(i))} · ${esc({ registrada: "inutilizada na SEFAZ", desconhecida: "sem resposta da SEFAZ", recusada: "recusada" }[i.status] || i.status)}${i.tem_xml ? ` · <a href="${base}/${esc(i.id)}/xml">XML</a>` : ""}${i.erros.length ? `<br><span class="dica">${esc(i.erros[0].codigo)} ${esc(i.erros[0].mensagem)}${i.erros[0].dica ? ` · ${esc(i.erros[0].dica)}` : ""}</span>` : ""}</li>`).join("")}</ul>` : "";
}
$("#f-inut").onsubmit = async (ev) => {
  ev.preventDefault();
  const f = ev.target, eid = selNfe.value, saida = $("#r-inut");
  const pedido = { serie: Number(f.serie.value), inicio: Number(f.inicio.value), fim: Number(f.fim.value), justificativa: f.justificativa.value.trim(), ambiente: f.ambiente.value };
  if (!confirm(`Inutilizar ${pedido.inicio === pedido.fim ? `o número ${pedido.inicio}` : `os números ${pedido.inicio} a ${pedido.fim}`} da série ${pedido.serie}${pedido.ambiente === "producao" ? " (VALOR FISCAL)" : " (teste)"}? Não dá para desfazer.`)) return;
  saida.textContent = "Enviando à SEFAZ…";
  try {
    const r = await api("POST", `/conta/empresas/${eid}/nfe/inutilizar`, pedido);
    saida.textContent = r.status === "registrada" ? "Inutilização homologada na SEFAZ." : r.status === "desconhecida" ? "A SEFAZ não respondeu. Envie de novo em alguns minutos." : `Recusada: ${(r.erros[0] || {}).mensagem || ""}`;
    if (r.status === "registrada") { f.inicio.value = ""; f.fim.value = ""; f.justificativa.value = ""; }
  } catch (e) { saida.textContent = e.message; }
  inutilizacoes(eid);
};

async function notasNfe(eid) {
  const { notas: lista } = await api("GET", `/conta/empresas/${eid}/nfe`);
  if (selNfe.value !== eid) return;
  const base = `/conta/empresas/${esc(eid)}/nfe`;
  $("#nfe-notas").innerHTML = lista.length ? `<table><thead><tr><th>Quando</th><th>Destinatário</th><th class="num">Valor</th><th>Situação</th></tr></thead><tbody>
    ${lista.map((n) => `<tr><td>${esc(n.criada.slice(0, 16).replace("T", " "))}</td><td>${esc(n.destinatario)}</td><td class="num">${brl(n.valor)}</td>
      <td>${n.producao ? "" : '<span class="etiqueta">teste</span> '}${esc(ESTADOS_NFE[n.status] || n.status)} · série ${esc(n.serie)} nº ${esc(n.numero)}${["emitida", "cancelada"].includes(n.status) && n.chave ? ` · <a href="${base}/${esc(n.id)}/pdf" target="_blank" rel="noopener">DANFE</a> · <a href="${base}/${esc(n.id)}/xml">XML</a>` : ""}
        ${(n.eventos || []).filter((e) => e.tem_xml).map((e) => e.tipo === "cancelamento"
          ? ` · <a href="${base}/${esc(n.id)}/eventos/${esc(e.id)}/xml">XML do cancelamento</a>`
          : ` · Carta ${esc(e.sequencia)}: <a href="${base}/${esc(n.id)}/eventos/${esc(e.id)}/pdf" target="_blank" rel="noopener">PDF</a> / <a href="${base}/${esc(n.id)}/eventos/${esc(e.id)}/xml">XML</a>`).join("")}
        ${n.status === "emitida" ? `<span class="acoes-nota">${EU?.email_ativo ? `<button type="button" class="secundario mini" data-email-nfe="${esc(n.id)}">Enviar por e-mail</button> ` : ""}<button type="button" class="secundario mini" data-cce="${esc(n.id)}" data-num="${esc(n.numero)}">Carta de correção</button>
          <button type="button" class="secundario mini" data-canc-nfe="${esc(n.id)}" data-num="${esc(n.numero)}">Cancelar</button></span>` : ""}${errosHtml(n)}</td></tr>`).join("")}
    </tbody></table>` : '<p class="dica">Nenhuma NF-e ainda.</p>';
  document.querySelectorAll("#nfe-notas [data-canc-nfe]").forEach((b) => { b.onclick = () => cancelarNfe(eid, b.dataset.cancNfe, b.dataset.num); });
  document.querySelectorAll("#nfe-notas [data-cce]").forEach((b) => { b.onclick = () => cartaCorrecao(eid, b.dataset.cce, b.dataset.num); });
  document.querySelectorAll("#nfe-notas [data-email-nfe]").forEach((b) => { b.onclick = () => {
    const n = lista.find((x) => x.id === b.dataset.emailNfe);
    enviarEmail(b, `/conta/empresas/${eid}/nfe/${n.id}/email`, ((n.pedido || {}).destinatario || {}).email, `NF-e nº ${n.numero}`);
  }; });
}

// Cancelamento (evento 110111) e carta de correção (110110). O servidor guarda o evento assinado antes de enviar:
// sem resposta da SEFAZ, clicar de novo consulta a nota antes de mandar outro.
function falhaEvento(r) {
  const e = (r.evento && r.evento.erros && r.evento.erros[0]) || {};
  if (r.evento && r.evento.status === "desconhecido") return "A SEFAZ não respondeu. Clique de novo em alguns minutos: o sistema confere antes de reenviar.";
  return `A SEFAZ recusou${e.codigo ? ` (${e.codigo})` : ""}: ${e.mensagem || "sem explicação"}${e.dica ? `\n\n${e.dica}` : ""}`;
}
async function cancelarNfe(eid, nid, numero) {
  const motivo = prompt(`Cancelar a NF-e nº ${numero}.\n\nPrazo: 24 horas depois da autorização, na regra geral.\nDescreva o motivo (15 caracteres ou mais):`, "");
  if (motivo === null) return;
  if (motivo.trim().length < 15) { alert("O motivo precisa ter 15 caracteres ou mais."); return; }
  if (!confirm(`Cancelar a NF-e nº ${numero}? O cancelamento vai para a SEFAZ e não tem volta.`)) return;
  try {
    const r = await api("POST", `/conta/empresas/${eid}/nfe/${nid}/cancelar`, { motivo: motivo.trim() });
    alert(r.nota.status === "cancelada" ? "NF-e cancelada na SEFAZ." : falhaEvento(r));
  } catch (err) { alert(`Não cancelou: ${err.message}`); }
  notasNfe(eid);
}
async function cartaCorrecao(eid, nid, numero) {
  const texto = prompt(`Carta de correção da NF-e nº ${numero}.\n\nCada carta substitui a anterior: escreva TODAS as correções. Não corrige valores, impostos, quantidade, remetente, destinatário nem datas.\n\nTexto da correção (15 caracteres ou mais):`, "");
  if (texto === null) return;
  if (texto.trim().length < 15) { alert("A correção precisa ter 15 caracteres ou mais."); return; }
  try {
    const r = await api("POST", `/conta/empresas/${eid}/nfe/${nid}/carta-correcao`, { correcao: texto.trim() });
    alert(r.evento && r.evento.status === "registrado" ? `Carta de correção nº ${r.evento.sequencia} registrada na SEFAZ.` : falhaEvento(r));
  } catch (err) { alert(`Não enviou: ${err.message}`); }
  notasNfe(eid);
}

// Regime normal: o contador define CST e alíquotas; o sistema monta e calcula. Item novo copia o anterior.
let REGIME_NFE = null;
const CST_ICMS_OPC = [["00", "00 · tributada"], ["20", "20 · com redução da base"], ["40", "40 · isenta"], ["41", "41 · não tributada"],
  ["50", "50 · suspensão"], ["60", "60 · ST cobrada antes"]];
const CST_PIS_OPC = [["01", "01 · alíquota básica"], ["02", "02 · alíquota diferenciada"], ["04", "04 · monofásica"], ["05", "05 · ST"],
  ["06", "06 · alíquota zero"], ["07", "07 · isenta"], ["08", "08 · sem incidência"], ["09", "09 · suspensão"], ["49", "49 · outras"], ["99", "99 · outras"]];
const opcoes = (lista, v) => lista.map(([k, t]) => `<option value="${k}"${k === v ? " selected" : ""}>${esc(t)}</option>`).join("");
function campoTributacao(t = {}) {
  return `<div class="trib-grade">
    <label>CST ICMS <select name="i_cst_icms">${opcoes(CST_ICMS_OPC, t.cst_icms || "00")}</select></label>
    <label>Alíquota ICMS (%) <input name="i_aliq_icms" inputmode="decimal" value="${esc(t.aliquota_icms || "")}" placeholder="18"></label>
    <label>Redução da base (%) <input name="i_red_bc" inputmode="decimal" value="${esc(t.reducao_bc_icms || "")}" placeholder="só CST 20"></label>
    <label>FCP (%) <input name="i_fcp" inputmode="decimal" value="${esc(t.aliquota_fcp || "")}" placeholder="opcional"></label>
    <label>CST PIS <select name="i_cst_pis">${opcoes(CST_PIS_OPC, t.cst_pis || "01")}</select></label>
    <label>Alíquota PIS (%) <input name="i_aliq_pis" inputmode="decimal" value="${esc(t.aliquota_pis || "")}" placeholder="0,65"></label>
    <label>CST COFINS <select name="i_cst_cofins">${opcoes(CST_PIS_OPC, t.cst_cofins || "01")}</select></label>
    <label>Alíquota COFINS (%) <input name="i_aliq_cofins" inputmode="decimal" value="${esc(t.aliquota_cofins || "")}" placeholder="3"></label>
  </div>`;
}
// No regime normal cada item tem duas linhas: a do produto e, logo abaixo, a da tributação (largura toda).
const linhasDeItem = () => [...$("#nfe-itens").children].filter((tr) => tr.classList.contains("item-nfe"));
function tributacaoDaLinha(tr) {
  const det = tr.nextElementSibling && tr.nextElementSibling.classList.contains("trib-linha") ? tr.nextElementSibling : tr;
  const v = (n) => (det.querySelector(`[name="${n}"]`) || {}).value || "";
  return { cst_icms: v("i_cst_icms"), aliquota_icms: v("i_aliq_icms"), reducao_bc_icms: v("i_red_bc"), aliquota_fcp: v("i_fcp"),
    cst_pis: v("i_cst_pis"), aliquota_pis: v("i_aliq_pis"), cst_cofins: v("i_cst_cofins"), aliquota_cofins: v("i_aliq_cofins") };
}

function linhaItem(item = {}) {
  const tr = document.createElement("tr");
  tr.className = "item-nfe";
  const anterior = linhasDeItem().pop();
  const normal = REGIME_NFE === "normal";
  const trib = normal ? '<button type="button" class="secundario mini ver-trib" aria-expanded="true"></button>'
    : '<select name="i_csosn" aria-label="CSOSN"><option>102</option><option>103</option><option>300</option><option>400</option><option>500</option></select>';
  tr.innerHTML = `<td><input name="i_codigo" maxlength="60" required placeholder="Código" aria-label="Código" value="${esc(item.codigo || "")}"></td>
    <td><input name="i_descricao" maxlength="120" required placeholder="Descrição" aria-label="Descrição" value="${esc(item.descricao || "")}"></td>
    <td><input name="i_ncm" inputmode="numeric" required placeholder="NCM (8 dígitos)" aria-label="NCM" value="${esc(item.ncm || "")}"></td>
    <td><input name="i_quantidade" inputmode="decimal" required placeholder="Qtd." aria-label="Quantidade" value="${esc(item.quantidade || "1")}"></td>
    <td><input name="i_valor" inputmode="decimal" required placeholder="Valor un. (R$)" aria-label="Valor unitário" value="${esc(item.valor_unitario || "")}"></td>
    <td>${trib}</td>
    <td><button type="button" class="secundario mini" aria-label="Tirar item">×</button></td>`;
  const det = normal ? document.createElement("tr") : null;
  if (det) { det.className = "trib-linha"; det.innerHTML = `<td colspan="7">${campoTributacao(anterior ? tributacaoDaLinha(anterior) : item)}</td>`; }
  tr.querySelector('button[aria-label="Tirar item"]').onclick = () => {
    if (linhasDeItem().length > 1) { if (det) det.remove(); tr.remove(); totalNfe(); } };
  tr.querySelectorAll("input").forEach((i) => i.addEventListener("input", totalNfe));
  if (det) {
    const botao = tr.querySelector(".ver-trib");
    const resumo = () => { const t = tributacaoDaLinha(tr); botao.textContent = `${t.cst_icms} · ${t.aliquota_icms || "?"}%`;
      botao.title = `CST ICMS ${t.cst_icms}, alíquota ${t.aliquota_icms || "?"}%: clique para mostrar ou esconder a tributação`; };
    botao.onclick = () => { det.hidden = !det.hidden; botao.setAttribute("aria-expanded", String(!det.hidden)); };
    det.addEventListener("input", resumo); det.addEventListener("change", resumo);
    $("#nfe-itens").appendChild(tr); $("#nfe-itens").appendChild(det); resumo();
    return;
  }
  $("#nfe-itens").appendChild(tr);
}

function itensDoForm() {
  return linhasDeItem().map((tr) => ({ codigo: tr.querySelector('[name="i_codigo"]').value.trim(),
    descricao: tr.querySelector('[name="i_descricao"]').value.trim(), ncm: tr.querySelector('[name="i_ncm"]').value.replace(/\D/g, ""),
    quantidade: tr.querySelector('[name="i_quantidade"]').value.trim(), valor_unitario: tr.querySelector('[name="i_valor"]').value.trim(),
    ...(REGIME_NFE === "normal" ? Object.fromEntries(Object.entries(tributacaoDaLinha(tr)).map(([k, v]) => [k, v.replace(",", ".")]))
      : { csosn: tr.querySelector('[name="i_csosn"]').value }) }));
}

function totalNfe() {
  const soma = itensDoForm().reduce((s, i) => s + num(i.quantidade) * num(i.valor_unitario), 0) + num(fNfe.frete.value);
  $("#nfe-total").textContent = soma > 0 ? `Total da nota: ${brl(soma)}` : "";
}

async function cepPara(f, saida) {
  const cep = f.cep.value.replace(/\D/g, "");
  if (cep.length !== 8) return;
  saida.textContent = "Buscando o CEP…";
  try {
    const d = await (await fetch(`https://viacep.com.br/ws/${cep}/json/`)).json();
    if (d.erro) { saida.textContent = "CEP não encontrado: preencha à mão."; return; }
    f.logradouro.value ||= d.logradouro || ""; f.bairro.value ||= d.bairro || "";
    f.municipio.value = d.localidade || f.municipio.value;
    if (f.municipio_ibge) { f.municipio_ibge.value = d.ibge || ""; f.uf.value = d.uf || ""; f.municipio.value = d.localidade ? `${d.localidade}` : ""; }
    saida.textContent = `Endereço preenchido pelo CEP (${d.localidade}/${d.uf}). Confira e coloque o número.`;
    f.numero.focus();
  } catch { saida.textContent = "Não consegui consultar o CEP agora."; }
}

function marcarAmbienteNfe() {
  const fiscal = fNfe.ambiente.value === "producao", b = $("#b-nfe");
  b.textContent = fiscal ? "Emitir NF-e com valor fiscal" : "Emitir NF-e de teste";
  b.classList.toggle("botao-fiscal", fiscal);
}

selNfe.onchange = () => carregarNfe(selNfe.value);
$("#nfe-mais-item").onclick = () => linhaItem();
fNfe.frete.addEventListener("input", totalNfe);
fNfe.cep.addEventListener("blur", () => cepPara(fNfe, $("#r-nfe-cep")));
fCad.cep.addEventListener("blur", () => cepPara(fCad, $("#r-nfe-cadastro")));
fNfe.querySelectorAll('input[name="ambiente"]').forEach((r) => { r.onchange = marcarAmbienteNfe; });

fCad.onsubmit = async (ev) => {
  ev.preventDefault();
  const d = Object.fromEntries(["ie", "fantasia", "telefone", "cep", "logradouro", "numero", "complemento", "bairro", "municipio", "serie_teste", "serie_producao", "proximo_producao"].map((k) => [k, fCad[k].value.trim()]));
  const eid = confereEmpresaDoForm(fCad, $("#r-nfe-cadastro"));
  if (!eid) return;
  try { await api("PUT", `/conta/empresas/${eid}/nfe/cadastro`, d); $("#r-nfe-cadastro").textContent = "Cadastro salvo."; fCad.proximo_producao.value = ""; carregarNfe(eid); statusEmpresas(); }
  catch (err) { $("#r-nfe-cadastro").textContent = err.message; }
};

// Com IE no destinatário aparece a pergunta "uso próprio ou revenda" (sem IE é sempre consumidor final).
const mostrarConsumidorFinal = () => { $("#l-consumidor-final").classList.toggle("escondido", !fNfe.ie.value.trim()); };
fNfe.ie.addEventListener("input", mostrarConsumidorFinal);
fNfe.ie.addEventListener("change", mostrarConsumidorFinal);

fNfe.onsubmit = async (ev) => {
  ev.preventDefault();
  const f = fNfe, saida = $("#r-nfe"), ambiente = f.ambiente.value;
  if (!f.municipio_ibge.value) { saida.textContent = "Preencha o CEP do destinatário (ele traz o município)."; return; }
  if (ambiente === "producao" && !confirm("Emitir NF-e COM VALOR FISCAL? Ela vale para a SEFAZ.")) return;
  const destinatario = Object.fromEntries(["documento", "nome", "ie", "email", "cep", "logradouro", "numero", "complemento", "bairro", "municipio_ibge", "municipio", "uf"].map((k) => [k, f[k].value.trim()]));
  saida.textContent = "Enviando à SEFAZ…";
  try {
    const n = await api("POST", `/conta/empresas/${selNfe.value}/nfe`, { destinatario, itens: itensDoForm(), frete: f.frete.value,
      forma_pagamento: f.forma_pagamento.value, presencial: f.presencial.checked, informacoes: f.informacoes.value, ambiente, ref: `painel-${Date.now()}`,
      // Só faz diferença com IE: empresa que compra para uso próprio também é consumidor final.
      consumidor_final: destinatario.ie ? f.consumidor_final.checked : undefined });
    saida.textContent = n.status === "emitida" ? `NF-e autorizada: série ${n.serie} nº ${n.numero}.`
      : n.status === "desconhecida" ? "A SEFAZ não respondeu. Ela aparece na lista assim que confirmar."
      : `${ESTADOS_NFE[n.status] || n.status}: ${n.erros.map((x) => `${x.codigo} ${x.mensagem}`).join("; ")}`;
    notasNfe(selNfe.value);
    if (n.status === "emitida") carregarClientes();
  } catch (err) { saida.textContent = err.message; }
};

// ---------------------------------------------------------------- clientes salvos
// A nota emitida salva o cliente no servidor. Aqui: lista, preenchimento dos formulários pelo CPF/CNPJ e consulta do
// CNPJ na Receita (pelo servidor, BrasilAPI) para cliente novo. CPF não tem consulta pública: digita uma vez e fica salvo.
let CLIENTES = [];
const soDigitos = (v) => String(v || "").replace(/\D/g, "");
const fmtDoc = (d) => d.length === 14 ? d.replace(/(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})/, "$1.$2.$3/$4-$5")
  : d.length === 11 ? d.replace(/(\d{3})(\d{3})(\d{3})(\d{2})/, "$1.$2.$3-$4") : d;
async function carregarClientes() {
  try { CLIENTES = (await api("GET", "/conta/clientes")).clientes; } catch { return; }
  $("#clientes-salvos").innerHTML = CLIENTES.map((c) => `<option value="${esc(c.documento)}">${esc(c.nome)}${c.municipio ? ` · ${esc(c.municipio)}` : ""}</option>`).join("");
  tabelaClientes();
}
function tabelaClientes() {
  const q = $("#clientes-busca").value.trim().toLowerCase(), qd = soDigitos(q);
  const lista = CLIENTES.filter((c) => !q || c.nome.toLowerCase().includes(q) || (c.municipio || "").toLowerCase().includes(q)
    || (qd && c.documento.includes(qd)));
  $("#clientes-vazio").hidden = CLIENTES.length > 0;
  $("#clientes-tabela").hidden = !CLIENTES.length;
  $("#clientes-tabela tbody").innerHTML = lista.map((c) => `<tr><td><strong>${esc(c.nome)}</strong></td><td>${esc(fmtDoc(c.documento))}</td>
    <td>${esc(c.municipio ? `${c.municipio}/${c.uf}` : "—")}</td><td>${esc(c.email || "—")}</td>
    <td class="acoes-linha"><button type="button" class="secundario mini" data-editar-cli="${esc(c.id)}">Editar</button>
      <button type="button" class="secundario mini" data-apagar-cli="${esc(c.id)}">Apagar</button></td></tr>`).join("");
  document.querySelectorAll("[data-editar-cli]").forEach((b) => { b.onclick = () => editarCliente(CLIENTES.find((c) => c.id === b.dataset.editarCli)); });
  document.querySelectorAll("[data-apagar-cli]").forEach((b) => { b.onclick = async () => {
    const c = CLIENTES.find((x) => x.id === b.dataset.apagarCli);
    if (!confirm(`Apagar ${c.nome} dos clientes salvos? As notas emitidas não mudam.`)) return;
    try { await api("DELETE", `/conta/clientes/${c.id}`); carregarClientes(); } catch (err) { alert(err.message); }
  }; });
}
$("#clientes-busca").addEventListener("input", tabelaClientes);

// Preenche um formulário com o cliente. `f.doc` (NFS-e) ou `f.documento` (NF-e e cadastro); cidade/município conforme o form.
function preencherCliente(f, d, sobrescrever = true) {
  const por = (campo, valor) => { if (f[campo] && valor != null && (sobrescrever || !f[campo].value)) f[campo].value = valor; };
  por("nome", d.nome); por("email", d.email); por("ie", d.ie); por("telefone", d.telefone);
  if (d.cep) {
    for (const k of ["cep", "logradouro", "numero", "complemento", "bairro", "municipio_ibge", "uf"]) por(k, d[k] || "");
    if (f.cidade) f.cidade.value = d.municipio ? `${d.municipio}/${d.uf}` : "";
    if (f.municipio) f.municipio.value = d.municipio || "";
    if (f === $("#f-emitir")) $("#end-tomador").open = true;
  }
  if (f === fNfe) mostrarConsumidorFinal();
}
async function aoDocumento(f, campo, saida) {
  const doc = soDigitos(f[campo].value);
  if (![11, 14].includes(doc.length) || f[campo].dataset.ultimo === doc) return;
  f[campo].dataset.ultimo = doc;
  const salvo = CLIENTES.find((c) => c.documento === doc);
  if (salvo) { preencherCliente(f, salvo); saida.textContent = `Cliente salvo: ${salvo.nome}. Confira os dados.`; return; }
  if (doc.length === 11) { saida.textContent = "CPF novo: preencha nome e endereço. Depois da nota ele fica salvo."; return; }
  saida.textContent = "Buscando o CNPJ na Receita…";
  try {
    const d = await api("GET", `/conta/cnpj/${doc}`);
    preencherCliente(f, d, false);
    if (d.cep && !d.municipio_ibge && f.cep) f.cep.dispatchEvent(new Event("blur"));
    saida.textContent = `${d.nome}${d.situacao && d.situacao !== "ATIVA" ? ` · situação na Receita: ${d.situacao}` : ""}. Dados da Receita: confira antes de emitir.`;
  } catch (err) { saida.textContent = `${err.message}.`; }
}
$("#f-emitir").doc.addEventListener("change", () => aoDocumento($("#f-emitir"), "doc", $("#r-cliente")));
fNfe.documento.addEventListener("change", () => aoDocumento(fNfe, "documento", $("#r-nfe-cliente")));

const fCli = $("#f-cliente");
function editarCliente(c) {
  limparFormCliente(); fCli.documento.dataset.ultimo = c.documento;
  fCli.documento.value = fmtDoc(c.documento); fCli.documento.readOnly = true;
  preencherCliente(fCli, c);
  $("#cliente-form-titulo").textContent = `Editar ${c.nome}`; $("#cliente-cancelar").hidden = false;
  $("#cliente-form-caixa").open = true; fCli.scrollIntoView({ behavior: "smooth", block: "center" }); fCli.nome.focus({ preventScroll: true });
}
function limparFormCliente() {
  fCli.reset(); fCli.documento.readOnly = false; delete fCli.documento.dataset.ultimo;
  fCli.municipio_ibge.value = ""; fCli.uf.value = "";  // reset() não limpa input oculto
  $("#cliente-form-titulo").textContent = "Cadastrar cliente"; $("#cliente-cancelar").hidden = true;
}
$("#cliente-cancelar").onclick = () => { limparFormCliente(); $("#r-cliente-form").textContent = ""; };
fCli.documento.addEventListener("change", () => aoDocumento(fCli, "documento", $("#r-cliente-form")));
fCli.cep.addEventListener("blur", () => cepPara(fCli, $("#r-cliente-form")));
fCli.onsubmit = async (ev) => {
  ev.preventDefault();
  const dados = Object.fromEntries(["documento", "nome", "email", "telefone", "ie", "cep", "logradouro", "numero", "complemento",
    "bairro", "municipio", "municipio_ibge", "uf"].map((k) => [k, fCli[k].value.trim()]));
  try {
    const c = await api("PUT", "/conta/clientes", dados);
    $("#r-cliente-form").textContent = `${c.nome} salvo.`;
    limparFormCliente(); carregarClientes();
  } catch (err) { $("#r-cliente-form").textContent = err.message; }
};

carregar();
