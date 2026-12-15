import type { Metadata } from "next";
import Script from "next/script";
import "@fontsource/schibsted-grotesk/400.css";
import "@fontsource/schibsted-grotesk/500.css";
import "@fontsource/schibsted-grotesk/700.css";
import "@fontsource/schibsted-grotesk/800.css";
import "@fontsource/ibm-plex-mono/400.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "Nota Aberta: nota fiscal de serviço pela tela ou pela API",
  description:
    "Emita NFS-e no padrão nacional e NF-e de produto com o certificado A1 da sua empresa, pelo painel ou direto do seu sistema, com webhook e chave por loja.",
  openGraph: {
    title: "Nota Aberta",
    description: "NFS-e e NF-e pela tela ou pela API, com webhook e chave por loja.",
    locale: "pt_BR",
    type: "website",
  },
};

// Google tag do contêiner do Tag Manager (Analytics). Só na página oficial: o painel, onde ficam certificados e
// dados fiscais dos clientes, não carrega script de terceiros.
const GTM_ID = "GTM-MHHFTWKV";

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pt-BR">
      <body>
        {children}
        <Script src={`https://www.googletagmanager.com/gtm.js?id=${GTM_ID}`} strategy="afterInteractive" />
        <Script id="google-tag" strategy="afterInteractive">
          {`window.dataLayer = window.dataLayer || [];
function gtag(){dataLayer.push(arguments);}
gtag('js', new Date());`}
        </Script>
      </body>
    </html>
  );
}
