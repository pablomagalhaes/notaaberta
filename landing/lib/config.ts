// Painel, admin, documentação e API ficam no mesmo domínio da landing: o proxy.ts repassa esses caminhos para a
// VPS. Por isso os links são relativos ("/painel.html"), sem endereço de servidor.
export const APP = "";
// Repositório fora do ar para o público por enquanto: os links para o GitHub estão comentados nas páginas.
// export const REPO = "https://github.com/pablomagalhaes/notaaberta";
export const link = {
  criarConta: `${APP}/painel.html#criar-conta`,
  entrar: `${APP}/painel.html`,
  docs: `${APP}/docs`,
  webhook: `${APP}/docs#webhook`,
  calculadora: `${APP}/calculadora.html`,
};
