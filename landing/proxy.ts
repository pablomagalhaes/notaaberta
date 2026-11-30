import { NextResponse, type NextRequest } from "next/server";

// Tudo em notaaberta.com.br: a landing é desta aplicação (só "/"); painel, admin, documentação, API, MCP e
// calculadora são repassados para a instância na VPS, que fica escondida atrás de NOTA_ORIGEM_URL.
//
// O IP de quem acessou segue em X-Nota-Ip, junto de um segredo (X-Nota-Proxy) que só a Vercel e a VPS conhecem.
// Sem isso, todo mundo chegaria à VPS com o IP da Vercel e a trava de login por IP valeria para todos juntos.
// Os dois cabeçalhos vindos de fora são descartados antes: ninguém consegue se passar pelo proxy.
//
// Variáveis na Vercel (Settings > Environment Variables):
//   NOTA_ORIGEM_URL     https://app.notaaberta.com.br
//   NOTA_PROXY_SEGREDO  o mesmo valor de NOTA_PROXY_SEGREDO no .env da VPS (tipo "Secret")

const ORIGEM = (process.env.NOTA_ORIGEM_URL ?? "https://app.notaaberta.com.br").replace(/\/$/, "");
const SEGREDO = process.env.NOTA_PROXY_SEGREDO ?? "";

export function proxy(request: NextRequest) {
  const destino = new URL(request.nextUrl.pathname + request.nextUrl.search, ORIGEM);
  const cabecalhos = new Headers(request.headers);
  cabecalhos.delete("x-nota-proxy");
  cabecalhos.delete("x-nota-ip");
  if (SEGREDO) {
    const ip = (request.headers.get("x-real-ip") ?? request.headers.get("x-forwarded-for")?.split(",")[0] ?? "").trim();
    cabecalhos.set("x-nota-proxy", SEGREDO);
    if (ip) cabecalhos.set("x-nota-ip", ip);
  }
  return NextResponse.rewrite(destino, { request: { headers: cabecalhos } });
}

export const config = {
  // Tudo, menos a página inicial ("/"), os arquivos do próprio Next e o ícone da landing.
  matcher: ["/((?!_next/|icon\\.svg$).+)"],
};
