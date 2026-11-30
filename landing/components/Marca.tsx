// Um talão: papel com a borda de baixo picotada, como a via que se destaca.
export function Marca({ tamanho = 26 }: { tamanho?: number }) {
  return (
    <svg width={tamanho} height={tamanho} viewBox="0 0 32 32" aria-hidden="true" className="marca-sinal">
      <path d="M8 4h16v22.5l-2.67-1.8L18.67 26.5 16 24.7l-2.67 1.8-2.66-1.8L8 26.5z" fill="currentColor" />
      <path d="M11.5 10h9M11.5 14h9M11.5 18h5.5" stroke="var(--papel)" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  );
}
