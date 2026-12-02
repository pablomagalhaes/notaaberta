<div align="center">

# Nota Aberta

**Nota fiscal de serviço grátis e a calculadora oficial da Reforma Tributária, com tela, API, webhook e MCP. Aberta.**

Fork de [thiagopatzdorf/nota-aberta](https://github.com/thiagopatzdorf/nota-aberta) (Genesis Innovation, MIT),
mantido por [Pablo Thiago Magalhães](https://github.com/pablomagalhaes) para rodar como emissor próprio de sistemas
e SaaS com várias empresas.

CBS · IBS estadual · IBS municipal · Imposto Seletivo (LC 214/2025)

[![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-0f6b4f)](LICENSE)
[![Motor oficial da Receita](https://img.shields.io/badge/motor-Receita%20Federal%201.7.3-0f6b4f)](https://github.com/ReceitaFederal/calculadora-rtc-regime-regular)
[![Portaria Cotec 342/2026](https://img.shields.io/badge/vers%C3%A3o-conferida%20na%20Portaria%20342%2F2026-0f6b4f)](https://www.in.gov.br/web/dou/-/portaria-cotec-n-342-de-12-de-novembro-de-2026-744398356)
[![MCP](https://img.shields.io/badge/MCP-4%20ferramentas-0f6b4f)](#mcp-para-agentes-de-ia)
[![Fork de nota-aberta](https://img.shields.io/badge/fork%20de-thiagopatzdorf%2Fnota--aberta-0f6b4f)](https://github.com/thiagopatzdorf/nota-aberta)

</div>

---

## O que este fork acrescenta

| | |
|---|---|
| 🏪 **Chave por empresa** | `POST /conta/chaves` com `empresa_id`: a chave só emite, lista e cancela daquela empresa. Ideal para SaaS em que cada cliente (loja, oficina, clínica) é uma empresa na sua conta |
| 🔔 **Webhook assinado** | `nfse.emitida`, `nfse.recusada`, `nfse.cancelada`, `nfe.*`; HMAC-SHA256 com timestamp, novas tentativas em 30 s e 5 min guardadas no banco, URL só `https` pública (proteção contra SSRF) |
| 🐳 **Instância própria** | `docker compose up` com volume persistente, `.env.example` e endereço da instância por `NOTA_BASE_URL` |
| 👤 **Contas com senha e painel admin** | clientes se cadastram com e-mail e senha e veem o próprio uso; o admin vê todas as contas, uso, erros e pode suspender |
| 🧹 **Sem amarras da instância original** | sem WhatsApp, link de pagamento, domínio ou manual interno da Genesis; planos configuráveis em `planos.json` |

O contrato do webhook (cabeçalhos `X-Nota-*` e assinatura) é o mesmo da Nota Aberta hospedada: quem já integrou lá
troca só a URL base.

## Para um SaaS com várias empresas (ex.: sistema de lava-jato)

```text
seu SaaS ──(chave da conta)──► POST /conta/empresas            cadastra a loja (CNPJ, município, regime)
         ──(chave da conta)──► POST /conta/empresas/{id}/certificado   sobe o A1 da loja (fica cifrado)
         ──(chave da conta)──► POST /conta/chaves {empresa_id}  chave só da loja (guarde no cadastro dela)
         ──(chave da loja)───► POST /conta/empresas/{id}/notas  emite a NFS-e do serviço, com "ref" = id da OS
         ◄──── webhook ────── nfse.emitida / nfse.recusada / nfse.cancelada
         ──(chave da loja)───► GET  /conta/empresas/{id}/notas/{nota}/pdf   DANFSe oficial
```

- Use sempre `ref` (o id da ordem de serviço, por exemplo): repetir o mesmo `ref` nunca gera uma segunda nota.
- Resposta `202` com `status: "desconhecida"` = o governo não respondeu. Chame de novo com o mesmo `ref`; a API
  consulta antes de reenviar.
- Antes de emitir, `POST .../notas/conferir` diz tudo o que falta sem gastar cota e sem falar com o governo.
- No webhook, confira a assinatura e use `X-Nota-Id` para ignorar entregas repetidas. Exemplos em Python e Node.js
  em `/docs#webhook`.

## Subir a sua instância

```bash
cp .env.example .env      # preencha NOTA_CHAVE_MESTRA, NOTA_SEGREDO_SESSAO, GOOGLE_CLIENT_ID/SECRET, NOTA_BASE_URL
docker compose up -d --build
# http://localhost:8080  ·  documentação da API em /docs
```

| variável | o que é | sem ela |
|---|---|---|
| `NOTA_BASE_URL` | endereço público (ex.: `https://notas.seudominio.com.br`) | usa `http://localhost:8080` |
| `NOTA_CHAVE_MESTRA` | 32 bytes em base64; cifra o A1 de cada empresa e o segredo do webhook | certificado não é guardado nem aberto (503) |
| `NOTA_SEGREDO_SESSAO` | 32+ caracteres; assina o cookie do painel | a conta inteira fica desligada; a calculadora segue |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | OAuth do Google; redirect `<NOTA_BASE_URL>/entrar/google/retorno` | "Entrar com Google" responde 503 |
| `NOTA_PRODUCAO` | `1` permite nota com valor fiscal (o pedido ainda escolhe `ambiente`) | só ambiente de teste |
| `NOTA_PAINEL_EMAILS` | e-mails que veem o painel de uso em `/operacao` | painel fechado |
| `NOTA_PROXY_SEGREDO` | segredo combinado com o `proxy.ts` da landing na Vercel; com ele, o IP real do cliente chega em `X-Nota-Ip` | o IP visto é o da Vercel |
| `NOTA_IP_CABECALHO` | cabeçalho com o IP real do cliente quando há proxy (padrão `X-Forwarded-For`; com Cloudflare, `CF-Connecting-IP`). Só vale para pedidos vindos de rede interna | usa `X-Forwarded-For` do proxy local |
| `NOTA_WEBHOOK_LOCAL` | `1` aceita webhook em `http://` e IP local; **só para desenvolvimento** | só `https` pública |
| `PAGAR_URL` / `PAGAR_TOKEN` | serviço externo de assinatura dos planos pagos (`GET {PAGAR_URL}/api/assinaturas?email=`) | todos no plano grátis |

### Contas e painel admin

- **Clientes** criam conta com e-mail e senha (ou Google, se configurado) em `/painel.html`. No painel eles emitem,
  gerenciam empresas, chaves (inclusive por loja) e webhook, e acompanham o próprio uso da API.
- **Admin** em `/admin`: todas as contas, chamadas e erros por dia, uso por chave e por operação, notas do mês,
  webhooks falhando, certificados vencendo, e suspensão de conta. O admin só é criado na VPS:

```bash
docker compose exec nota-aberta /venv/bin/python admin.py criar pablo   # pede a senha no terminal
docker compose exec nota-aberta /venv/bin/python admin.py senha pablo   # troca a senha
docker compose exec nota-aberta /venv/bin/python admin.py listar
```

No `/admin`, **Cadastrar cliente** cria a conta (e, se quiser, a primeira empresa) e mostra uma senha temporária, uma
vez, para repassar ao cliente; no primeiro acesso o painel só deixa ele criar a senha dele. **Gerar nova senha**, no
detalhe da conta, resolve o "esqueci a senha" (não há envio de e-mail ainda). As chaves de API da conta seguem
funcionando nos dois casos.

Senhas guardadas com scrypt; 5 erros seguidos travam o login por 15 minutos; há limite de tentativas e de cadastros
por IP. O e-mail do cadastro ainda não é confirmado por mensagem (falta configurar envio de e-mail).

**Perder a `NOTA_CHAVE_MESTRA` é perder todos os certificados guardados** (os clientes terão de subir de novo).
Guarde-a num cofre de segredos e faça backup do volume `dados`.

Cuidados de quem já emitiu em produção com este código: o ambiente de teste do governo não aceita todo município
(quem está em município inativo no teste só emite em produção), e os itens de obra (07.02, 07.04...) e de evento (12)
pedem grupos da DPS que ainda não são montados.

## Sobre o projeto original

Em novembro de 2026 a Receita Federal abriu, sob licença MIT, o código da calculadora que usa para a CBS e o IBS.
Ela veio como uma API Java para programador. **A Nota Aberta coloca uma tela, uma API pública e um servidor MCP em
volta desse motor, sem mudar uma linha da conta.** O número que sai daqui é o número da Receita.

E emite **NFS-e nacional** (nota de serviço) com o certificado A1 do próprio emitente: login com Google, certificado
cifrado, cota por plano, PDF oficial (o DANFSe que a Receita também abriu), API e MCP. Veja o [roteiro](#roteiro).

## O que tem hoje

| | |
|---|---|
| 🧮 **Calculadora na web** | data, UF, município, CST e cClassTrib das tabelas oficiais da data, base de cálculo. Resultado por item com redução, alíquota efetiva e a memória de cálculo do motor |
| 🔌 **API REST** | a mesma API da Receita em `/api`, com Swagger. Rotas de cálculo e de dados abertos; teto por IP; CORS aberto |
| 🤖 **MCP** | `calcular_cbs_ibs`, `tabelas_cbs_ibs`, `aliquotas_referencia` e `versao_motor` em `POST /mcp`, só leitura |
| ✅ **Mesmo número da Receita** | o motor é compilado do commit registrado na Portaria Cotec 342/2026, e um teste falha se o commit mudar sem paridade nova |
| 🧾 **Emissor de NFS-e** | DPS do padrão nacional (produção 1.01 e produção restrita 1.02), assinatura RSA-SHA256, envio à Sefin Nacional com o A1 só em memória, pedido repetido nunca duplica |
| 🔐 **Certificado cifrado** | AES-256-GCM com uma chave por empresa, embrulhada por uma chave mestra fora do banco; apaga quando quiser |
| 📄 **PDF oficial** | DANFSe Service da Receita (Go) ao lado do motor |

## Rodar em um minuto

```bash
docker build -t nota-aberta .
docker run --rm -p 8080:8080 --read-only --tmpfs /tmp nota-aberta
# abra http://localhost:8080
```

O build baixa o motor oficial no commit fixado, gera a base de tabelas com o flyway da própria Receita e compila o
jar. Precisa de acesso a `github.com` e ao Maven Central só no build; em execução, nada sai da máquina.

## Exemplo pela API

O item 3 do exemplo oficial da Receita (serviço de educação, redução de 60%):

```bash
curl -s -X POST http://localhost:8080/api/calculadora/observabilidade/regime-geral \
  -H 'Content-Type: application/json' -d '{
  "id": "exemplo", "versao": "1.0.0", "dhFatoGerador": "2027-03-10T10:00:00-03:00",
  "municipio": 4314902, "uf": "RS",
  "itens": [{ "numero": 1, "nbs": "122011200", "cst": "200", "cClassTrib": "200028",
              "baseCalculo": 1200.00,
              "aliquotasNominais": { "cbs": 8.8, "ibsEstadual": 0.05, "ibsMunicipal": 0.05 } }]
}'
# gCBS.vCBS = "42.24" (8,8% com redução de 60% = 3,52% efetiva) · vIBS = "0.48"
```

Duas regras do motor que pegam todo mundo:

- **Até 31/12/2026** o motor resolve as alíquotas sozinho e **recusa** `aliquotasNominais` (erro `REG-036`).
- **A partir de 2027** a alíquota nominal é obrigatória na entrada. O motor só traz alíquotas de referência de 2026.

## MCP para agentes de IA

Aponte o seu cliente MCP para `https://<seu-host>/mcp` (Streamable HTTP, só POST, sem sessão).

| ferramenta | faz |
|---|---|
| `calcular_cbs_ibs` | calcula uma operação inteira, item a item, com memória de cálculo |
| `tabelas_cbs_ibs` | CST e cClassTrib vigentes na data, com reduções e se o item usa NCM ou NBS |
| `aliquotas_referencia` | alíquotas de referência da CBS, do IBS estadual e do municipal |
| `versao_motor` | versão do motor e da base de tabelas que está respondendo |

| `classificar_nbs` | para um NBS, a classificação de IBS/CBS (CST, cClassTrib) e o indicador de operação aceitos na NFS-e |

Com `Authorization: Bearer na_...` (chave criada no painel): `listar_empresas`, `conferir_nfse` (antes de emitir: tudo o que falta de uma vez, sem cota e sem governo), `emitir_nfse` (com NBS a nota sai com o grupo
IBS/CBS; `retencoes` para ISS retido, IRRF, CSLL, INSS, PIS e Cofins; `aliquota_simples` para o % do Simples da ME/EPP), `cancelar_nfse`, `listar_notas` e, para NF-e de produto,
`cadastro_nfe`, `emitir_nfe` e `listar_nfe`.

## Como funciona

```
navegador / sistema / agente
        │
        ▼
  servidor.py  (Python, só biblioteca padrão)
   ├─ /            página (web/)
   ├─ /api/*       repasse ao motor, só rotas de cálculo e dados abertos, teto por IP, corpo ≤ 256 KB
   ├─ /mcp         MCP (mcp.py), cada chamada conta no teto
   └─ /health      sonda
        │ 127.0.0.1
        ▼
  motor oficial da Receita (Java 21, Spring Boot) + SQLite das tabelas, só leitura
```

Nenhuma conta de tributo é feita por código nosso: a página monta a entrada e mostra a saída. Reescrever a fórmula
seria uma segunda cópia da regra fiscal, e ela divergiria da oficial na primeira atualização.

## Roteiro

- [x] Calculadora pública com o motor oficial (Regime Regular 1.6.1; 1.7.3 com banco V0074 desde 30/11)
- [x] API e MCP
- [x] DANFSe: PDF oficial da NFS-e a partir do XML (serviço em Go da Receita, ~0,3 s por nota)
- [x] Emissor de NFS-e nacional: contas com Google, certificado cifrado, cota, painel, API e MCP
- [x] Primeira nota aceita pela Sefin: produção restrita em 18/11 e **produção (valor fiscal) em 19/11**, com cancelamento
- [ ] Simples Nacional (motor 0.0.6 da Receita: já compila e sobe com a mesma base)
- [x] **NF-e de produto (modelo 55) para qualquer empresa do Simples e MEI**, nas 27 UFs, com DANFE (20/11; homologação provada na SVRS)
- [x] **NFC-e (modelo 65)** nas 27 UFs: QR-Code v2 (CSC cifrado no cofre) ou v3 (NT 2025.001), consumidor opcional, DANFE NFC-e, cancelamento e inutilização; rotas em `/conta/empresas/{id}/nfce` (12/2026)
- [x] NF-e: cancelamento (110111) e carta de correção (110110) pela API, MCP e painel, com XML do evento e webhook `nfe.carta_correcao` (30/11)
- [x] NF-e: DACCE (PDF da carta de correção), inutilização de numeração com os números pulados por série e regime
  normal (CRT 3: ICMS CST 00/20/40/41/50/60 com FCP, PIS/Cofins por alíquota) (30/11)
- [ ] NF-e do regime normal: ST calculada na nota (CST 10/30/70/90), diferimento (51), IPI e DIFAL
- [x] **IBS/CBS da Reforma na NFS-e**: classificação pelo NBS no motor oficial, CBS e IBS calculados pela Sefin na nota (20/11)
- [x] Retenções na fonte para Lucro Real/Presumido e órgão público: ISS retido, IRRF, CSLL, INSS, PIS e Cofins (20/11)
- [x] Cancelar nota pela tela, pela API e pelo MCP (`cancelar_nfse`; evento 101101 aceito pela Sefin em 18/11)
- [x] Inscrição municipal do prestador e regime especial de tributação do ISS (`regEspTrib`, ex.: sociedade de profissionais) por empresa, no painel, na API (`PATCH /conta/empresas/<id>`) e no MCP (`editar_empresa`) (21/11)
- [x] Documentação da API e do MCP gerada do código em `/docs` e `/llms.txt` (21/11)
- [ ] Substituir nota (cancelar e reemitir numa operação só)
- [ ] Conferência em lote: suba as notas do seu sistema e veja onde o cálculo diverge do oficial

- [x] Chave de API por empresa e webhook assinado (fork, 30/11)
- [ ] Webhook por empresa (hoje é um por conta) e reenvio manual de uma entrega pelo painel
- [ ] Tela de webhook e de chaves por empresa no painel (hoje só pela API)
- [ ] Script para trocar a `NOTA_CHAVE_MESTRA` reembrulhando as chaves de dados

## Testes

```bash
pip install cryptography lxml pytest && python3 -m pytest -q tests/   # 272 testes, governo e motor falsos
RTC_MOTOR_REAL=http://127.0.0.1:8081 python3 -m pytest -q tests/    # paridade com o motor oficial rodando
```

## Aviso

Este projeto **não é da Receita Federal**. Ele roda, sem alterar, o código que a Receita publicou (veja
[NOTICE.md](NOTICE.md)). O resultado é informativo: decisão judicial ou interpretação tributária diferente pode exigir
adaptação, e nem a Receita nem nós damos garantia ou efeito vinculante ao cálculo. Confira com o seu contador antes
de emitir documento fiscal.

## Licença

[MIT](LICENSE). Use, copie, mude e venda à vontade, mantendo os avisos de copyright. Componentes de terceiros seguem as
próprias licenças ([NOTICE.md](NOTICE.md)).

Projeto original: [Nota Aberta](https://github.com/thiagopatzdorf/nota-aberta), da
[Genesis Innovation](https://genesisinnovation.io). Este fork: [pablomagalhaes/notaaberta](https://github.com/pablomagalhaes/notaaberta).
