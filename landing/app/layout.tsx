import type { Metadata } from "next";
import "@fontsource/schibsted-grotesk/400.css";
import "@fontsource/schibsted-grotesk/500.css";
import "@fontsource/schibsted-grotesk/700.css";
import "@fontsource/schibsted-grotesk/800.css";
import "@fontsource/ibm-plex-mono/400.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "Nota Aberta: nota fiscal de serviço pela tela ou pela API",
  description:
    "Emita NFS-e no padrão nacional e NF-e de produto com o certificado A1 da sua empresa, pelo painel ou direto do seu sistema, com webhook e chave por loja. Código aberto.",
  openGraph: {
    title: "Nota Aberta",
    description: "NFS-e e NF-e pela tela ou pela API, com webhook e chave por loja. Código aberto.",
    locale: "pt_BR",
    type: "website",
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pt-BR">
      <body>{children}</body>
    </html>
  );
}
