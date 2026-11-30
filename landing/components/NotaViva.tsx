"use client";

import { useState } from "react";

// A mesma nota, vista de dois jeitos: o documento que sai (DANFSe) e o pedido que o sistema manda.
// Na carga, os campos do documento entram em sequência e a situação muda para "Autorizada" (uma vez só).

const CURL = `curl -X POST $API/conta/empresas/emp_7Qh2/notas \\
  -H "Authorization: Bearer na_loja_centro…" \\
  -d '{
    "ref": "os-1042",
    "codigo_servico": "140101",
    "descricao": "Lavagem completa e higienização interna",
    "valor": "180,00",
    "ambiente": "producao",
    "tomador": {
      "documento": "07438112000140",
      "nome": "Transportes Serra Azul Ltda"
    }
  }'`;

const RESPOSTA = `201 Created
{
  "status": "emitida",
  "numero_nfse": "1042",
  "chave": "3170701212345678000195000000000104226115…"
}`;

type Vista = "documento" | "api";

export function NotaViva() {
  const [vista, setVista] = useState<Vista>("documento");

  return (
    <figure className="nota-viva" aria-label="Exemplo de nota fiscal de serviço emitida">
      <div className="nota-abas" role="tablist" aria-label="Ver a nota">
        <button role="tab" aria-selected={vista === "documento"} aria-controls="nota-documento"
          className={vista === "documento" ? "ativa" : ""} onClick={() => setVista("documento")}>
          A nota emitida
        </button>
        <button role="tab" aria-selected={vista === "api"} aria-controls="nota-api"
          className={vista === "api" ? "ativa" : ""} onClick={() => setVista("api")}>
          O pedido pela API
        </button>
      </div>

      {vista === "documento" ? (
        <div id="nota-documento" role="tabpanel" className="danfse">
          <header className="danfse-topo">
            <div>
              <strong>DANFSe</strong>
              <span>Documento Auxiliar da NFS-e</span>
            </div>
            <div className="danfse-numero">
              <span>Número</span>
              <strong className="enche e1">1042</strong>
            </div>
            <div className="danfse-situacao">
              <span>Situação</span>
              <strong className="carimbo">Autorizada</strong>
            </div>
          </header>

          <section className="danfse-bloco">
            <h4>Prestador do serviço</h4>
            <dl>
              <div className="largo"><dt>Nome</dt><dd className="enche e2">Lava Jato Brilho Total Ltda</dd></div>
              <div><dt>CNPJ</dt><dd className="enche e2">12.345.678/0001-95</dd></div>
              <div><dt>Município</dt><dd className="enche e2">Belo Horizonte, MG</dd></div>
            </dl>
          </section>

          <section className="danfse-bloco">
            <h4>Tomador do serviço</h4>
            <dl>
              <div className="largo"><dt>Nome</dt><dd className="enche e3">Transportes Serra Azul Ltda</dd></div>
              <div><dt>CNPJ</dt><dd className="enche e3">07.438.112/0001-40</dd></div>
            </dl>
          </section>

          <section className="danfse-bloco">
            <h4>Serviço prestado</h4>
            <dl>
              <div><dt>Código de tributação nacional</dt><dd className="enche e4">14.01.01</dd></div>
              <div className="largo"><dt>Descrição</dt><dd className="enche e4">Lavagem completa e higienização interna</dd></div>
            </dl>
          </section>

          <section className="danfse-valores">
            <div><span>Valor do serviço</span><strong className="enche e5 marcado">R$ 180,00</strong></div>
            <div><span>CBS e IBS</span><strong className="enche e5">calculados na nota</strong></div>
          </section>

          <footer className="danfse-chave">
            <span>Chave de acesso</span>
            <code className="enche e6">31707 01212 34567 80001 95000 00000 01042 26115 48203 77610</code>
          </footer>
        </div>
      ) : (
        <div id="nota-api" role="tabpanel" className="api">
          <pre><code>{CURL}</code></pre>
          <pre className="api-resposta"><code>{RESPOSTA}</code></pre>
          <p>Repetir o mesmo <code>ref</code> nunca gera uma segunda nota.</p>
        </div>
      )}
    </figure>
  );
}
