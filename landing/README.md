# Landing da Nota Aberta (Next.js, para a Vercel)

Página estática de apresentação. O painel, o admin e a API continuam na VPS.

## Deploy na Vercel

1. Em vercel.com, **Add New > Project** e importe `pablomagalhaes/notaaberta`.
2. Em **Root Directory**, escolha `landing` (o framework Next.js é detectado sozinho).
3. Em **Environment Variables**, crie `NEXT_PUBLIC_APP_URL` com o endereço do painel na VPS,
   por exemplo `https://app.seudominio.com.br` (sem barra no fim). Os botões "Criar conta", "Entrar" e
   "Documentação" apontam para ele.
4. **Deploy**. Depois, em **Settings > Domains**, adicione o domínio principal (ex.: `seudominio.com.br`).

A cada push na `main`, a Vercel publica de novo. Para a Vercel ignorar pushes que só mudam o back-end, use em
**Settings > Git > Ignored Build Step**: `git diff --quiet HEAD^ HEAD -- .`

## Rodar local

```bash
cd landing
npm install
NEXT_PUBLIC_APP_URL=http://localhost:8080 npm run dev   # http://localhost:3001
```
