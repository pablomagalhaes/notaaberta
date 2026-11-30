# Landing da Nota Aberta (Next.js, na Vercel)

Tudo fica em `notaaberta.com.br`: a Vercel serve a página inicial e o `proxy.ts` repassa o resto (painel, admin,
documentação, API, MCP, calculadora) para a instância na VPS (`app.notaaberta.com.br`, que o usuário não vê).

## Variáveis na Vercel (Settings > Environment Variables, Production e Preview)

| variável | valor | tipo |
|---|---|---|
| `NOTA_ORIGEM_URL` | `https://app.notaaberta.com.br` | Config |
| `NOTA_PROXY_SEGREDO` | o mesmo valor de `NOTA_PROXY_SEGREDO` do `.env` da VPS (`openssl rand -hex 32`) | Secret |

Depois de salvar, faça um **Redeploy**. `NEXT_PUBLIC_APP_URL` não é mais usada (os links são relativos).

O segredo serve para a VPS saber o IP real de quem acessou (vai no cabeçalho `X-Nota-Ip`). Sem ele, todo mundo
chega com o IP da Vercel e a trava de tentativas de login por IP vale para todos juntos.

## Deploy

1. Em vercel.com, importe o repositório e escolha **Root Directory** = `landing`.
2. Configure as variáveis acima e o domínio `notaaberta.com.br` em **Settings > Domains**.
3. Para a Vercel ignorar pushes que só mudam o back-end: **Settings > Git > Ignored Build Step** =
   `git diff --quiet HEAD^ HEAD -- .`

## Rodar local

```bash
cd landing
npm install
NOTA_ORIGEM_URL=http://localhost:8080 npm run dev   # http://localhost:3001
```
