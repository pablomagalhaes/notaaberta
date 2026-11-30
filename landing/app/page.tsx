import { Marca } from "@/components/Marca";
import { NotaViva } from "@/components/NotaViva";
import { link } from "@/lib/config";

const PASSOS = [
  { titulo: "Cadastre a loja", texto: "Cada cliente do seu sistema vira uma empresa na sua conta: CNPJ, município e regime.", rota: "POST /conta/empresas" },
  { titulo: "Suba o certificado A1", texto: "O arquivo .pfx da loja fica guardado cifrado. Ninguém baixa ele de volta.", rota: "POST …/certificado" },
  { titulo: "Crie a chave da loja", texto: "Uma chave que só emite para aquela empresa. Guarde no cadastro do cliente.", rota: "POST /conta/chaves" },
  { titulo: "Emita na hora certa", texto: "Ao fechar a ordem de serviço, mande a nota com o id da OS no ref.", rota: "POST …/notas" },
  { titulo: "Receba o resultado", texto: "Avisamos o seu sistema quando a nota sai, é recusada ou cancelada, com assinatura.", rota: "webhook nfse.emitida" },
];

const PERGUNTAS = [
  {
    p: "Que notas dá para emitir?",
    r: "A NFS-e do padrão nacional, para MEI, Simples Nacional e regime normal, quando o município da empresa faz parte do convênio nacional. E a NF-e de produto (modelo 55) para empresas do Simples Nacional e MEI, em qualquer estado.",
  },
  {
    p: "A nota tem valor fiscal?",
    r: "Tem, quando você escolhe emitir com valor fiscal. Antes disso dá para emitir no ambiente de teste do governo, que não gera imposto, e conferir se está tudo certo.",
  },
  {
    p: "Preciso de certificado digital?",
    r: "Sim, o A1 (arquivo .pfx) da empresa que presta o serviço. É ele que assina a nota. O A3, em cartão ou token, não funciona aqui.",
  },
  {
    p: "Isto é da Receita Federal?",
    r: "Não. A Nota Aberta usa o padrão nacional da NFS-e e o motor de cálculo que a Receita publicou, sem alteração, mas é um projeto independente. Confira com o seu contador antes de emitir.",
  },
  // Volta quando o repositório for público:
  // {
  //   p: "Posso rodar no meu próprio servidor?",
  //   r: "Pode. O código é aberto (licença MIT) e sobe com Docker. A documentação de instalação está no repositório.",
  // },
];

export default function Pagina() {
  return (
    <>
      <header className="topo">
        <nav className="faixa nav">
          <a className="logo" href="/" aria-label="Nota Aberta, início"><Marca /> Nota Aberta</a>
          <div className="nav-links">
            <a href="#integrar">Para sistemas</a>
            <a href={link.docs}>Documentação</a>
            <a href={link.entrar}>Entrar</a>
            <a className="botao pequeno" href={link.criarConta}>Criar conta</a>
          </div>
        </nav>
      </header>

      <main>
        <section className="heroi faixa">
          <div className="heroi-texto">
            <h1>Emita nota fiscal de serviço pela tela ou direto do seu sistema.</h1>
            <p className="heroi-sub">
              NFS-e no padrão nacional e NF-e de produto, assinadas com o certificado A1 da sua empresa.
              Serve para quem emite uma nota por mês e para quem integra centenas de lojas.
            </p>
            <div className="acoes">
              <a className="botao" href={link.criarConta}>Criar conta grátis</a>
              <a className="botao contorno" href={link.docs}>Ler a documentação da API</a>
            </div>
            <p className="heroi-nota">Sem limite de notas nem de empresas.{/* Código aberto. (volta quando o repositório for público) */}</p>
          </div>
          <NotaViva />
        </section>

        <section className="dois-jeitos faixa" aria-labelledby="dois-jeitos-titulo">
          <h2 id="dois-jeitos-titulo">Dois jeitos de emitir a mesma nota</h2>
          <div className="colunas">
            <div>
              <h3>Pela tela</h3>
              <p className="quem">Para MEI, prestadores de serviço e pequenas empresas.</p>
              <ul>
                <li>Preencha uma vez e repita a nota do mês seguinte com um clique.</li>
                <li>Teste no ambiente do governo antes de emitir com valor fiscal.</li>
                <li>Baixe o PDF oficial (DANFSe) e cancele quando precisar.</li>
                <li>Venda de mercadoria também: NF-e para Simples Nacional e MEI.</li>
              </ul>
              <a className="link" href={link.criarConta}>Criar conta e emitir</a>
            </div>
            <div>
              <h3>Pela API</h3>
              <p className="quem">Para sistemas de gestão, ERPs e SaaS com muitos clientes.</p>
              <ul>
                <li>Cada cliente vira uma empresa na sua conta, com uma chave só dele.</li>
                <li>Aviso por webhook assinado quando a nota sai, é recusada ou cancelada.</li>
                <li>Pedido repetido com o mesmo <code>ref</code> nunca vira nota duplicada.</li>
                <li>Servidor MCP para agentes de IA emitirem e consultarem notas.</li>
              </ul>
              <a className="link" href={link.docs}>Ver a documentação</a>
            </div>
          </div>
        </section>

        <section className="integrar" id="integrar" aria-labelledby="integrar-titulo">
          <div className="faixa">
            <h2 id="integrar-titulo">Integrar um sistema com várias lojas</h2>
            <p className="secao-sub">O caminho de um sistema de lava-jato, oficina ou clínica até a primeira nota de cada cliente.</p>
            <ol className="passos">
              {PASSOS.map((p) => (
                <li key={p.titulo}>
                  <h3>{p.titulo}</h3>
                  <p>{p.texto}</p>
                  <code>{p.rota}</code>
                </li>
              ))}
            </ol>
            <p className="integrar-rodape">
              No painel você acompanha o uso de cada chave, os erros e as entregas do webhook.{" "}
              <a className="link claro" href={link.webhook}>Como conferir a assinatura do webhook</a>
            </p>
          </div>
        </section>

        <section className="fatos faixa" aria-label="Segurança e Reforma Tributária">
          <div>
            <h2>O certificado da sua empresa fica trancado</h2>
            <p>
              O A1 é cifrado com AES-256 e uma chave só da sua empresa, que por sua vez fica cifrada por uma chave
              guardada fora do banco de dados. Ele só é aberto na memória, no momento de assinar a nota, e você pode
              apagar quando quiser.
            </p>
          </div>
          <div>
            <h2>Pronto para a Reforma Tributária</h2>
            <p>
              Informe o código NBS do serviço e a nota sai com a classificação de CBS e IBS feita pelo motor de cálculo
              que a Receita Federal publicou, sem nenhuma fórmula nossa no meio.{" "}
              <a className="link" href={link.calculadora}>Testar a calculadora</a>
            </p>
          </div>
        </section>

        <section className="preco faixa" aria-labelledby="preco-titulo">
          <h2 id="preco-titulo">Quanto custa</h2>
          <div className="preco-linhas">
            <div>
              <strong>R$ 0</strong>
              <p>Notas, empresas, API, webhook e MCP sem limite. Se um dia houver cobrança, será avisada antes.</p>
              <a className="botao" href={link.criarConta}>Criar conta grátis</a>
            </div>
            {/* Volta quando o repositório for público:
            <div>
              <strong>No seu servidor</strong>
              <p>O código é aberto, com licença MIT. Rode a sua própria instância com Docker e os dados ficam com você.</p>
              <a className="botao contorno" href="https://github.com/pablomagalhaes/notaaberta">Ver o código no GitHub</a>
            </div>
            */}
          </div>
        </section>

        <section className="perguntas faixa" aria-labelledby="perguntas-titulo">
          <h2 id="perguntas-titulo">Perguntas frequentes</h2>
          {PERGUNTAS.map((x) => (
            <details key={x.p}>
              <summary>{x.p}</summary>
              <p>{x.r}</p>
            </details>
          ))}
        </section>
      </main>

      <footer className="rodape faixa">
        <a className="logo" href="/"><Marca tamanho={22} /> Nota Aberta</a>
        <p>
          Projeto independente, sem ligação com a Receita Federal ou com prefeituras. Confira as suas notas com o seu
          contador.
          {/* Volta quando o repositório for público:
          Código em <a href="https://github.com/pablomagalhaes/notaaberta">github.com/pablomagalhaes/notaaberta</a>. */}
        </p>
      </footer>
    </>
  );
}
