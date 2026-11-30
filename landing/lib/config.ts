// Endereço do painel e da API (a instância na VPS). Na Vercel: Settings > Environment Variables > NEXT_PUBLIC_APP_URL.
export const APP = (process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:8080").replace(/\/$/, "");
export const REPO = "https://github.com/pablomagalhaes/notaaberta";
export const link = {
  criarConta: `${APP}/painel.html#criar-conta`,
  entrar: `${APP}/painel.html`,
  docs: `${APP}/docs`,
  webhook: `${APP}/docs#webhook`,
  calculadora: `${APP}/calculadora.html`,
};
