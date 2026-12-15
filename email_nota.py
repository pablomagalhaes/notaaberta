"""Envio da nota por e-mail (PDF e XML anexos) por SMTP: Resend, Brevo, Gmail ou qualquer outro.

Configuração no .env do servidor:
    NOTA_SMTP_HOST=smtp.resend.com
    NOTA_SMTP_PORTA=465                   # 465 = SSL direto; 587 = STARTTLS
    NOTA_SMTP_USUARIO=resend
    NOTA_SMTP_SENHA=re_...                # no Resend, a chave de API
    NOTA_EMAIL_DE="Nota Aberta <nota@notaaberta.com.br>"

Sem NOTA_SMTP_HOST e NOTA_EMAIL_DE o envio fica desligado (o painel esconde o botão). A resposta do cliente vai para
o e-mail da conta que emitiu (Reply-To), não para o remetente do sistema.
"""
from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr

from contas import Erro

# Um endereço só, sem vírgula, espaço ou quebra de linha (nada de cabeçalho injetado nem lista de destinatários).
_EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+")


def configurado(env) -> bool:
    return bool(env.get("NOTA_SMTP_HOST") and env.get("NOTA_EMAIL_DE"))


def validar(endereco: str) -> str:
    e = (endereco or "").strip()
    if len(e) > 254 or not _EMAIL.fullmatch(e):
        raise Erro(422, "email_invalido", "informe um e-mail válido (um só)")
    return e


def montar(*, de: str, para: str, responder_para: str, assunto: str, texto: str,
           anexos: list[tuple[str, bytes, str]]) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = de
    msg["To"] = para
    if responder_para:
        msg["Reply-To"] = responder_para
    msg["Subject"] = assunto.replace("\r", " ").replace("\n", " ")[:200]
    msg["Message-ID"] = make_msgid(domain=(parseaddr(de)[1].split("@")[-1] or None))
    msg.set_content(texto)
    for nome, dados, tipo in anexos:
        principal, sub = tipo.split("/", 1)
        msg.add_attachment(dados, maintype=principal, subtype=sub, filename=nome)
    return msg


def enviar(env, msg: EmailMessage) -> None:
    host, porta = env["NOTA_SMTP_HOST"], int(env.get("NOTA_SMTP_PORTA") or 465)
    usuario, senha = env.get("NOTA_SMTP_USUARIO", ""), env.get("NOTA_SMTP_SENHA", "")
    ctx = ssl.create_default_context()
    try:
        if porta == 465:
            s = smtplib.SMTP_SSL(host, porta, timeout=20, context=ctx)
        else:
            s = smtplib.SMTP(host, porta, timeout=20)
            s.starttls(context=ctx)
        with s:
            if usuario:
                s.login(usuario, senha)
            s.send_message(msg)
    except smtplib.SMTPRecipientsRefused:
        raise Erro(422, "email_recusado", "o servidor de e-mail recusou esse endereço") from None
    except (smtplib.SMTPException, OSError):
        raise Erro(502, "email_falhou", "o e-mail não saiu; tente de novo em alguns minutos") from None


def remetente(env, nome_empresa: str) -> str:
    """Nome da empresa no "De", endereço do sistema: o cliente vê quem mandou a nota."""
    nome_cfg, endereco = parseaddr(env["NOTA_EMAIL_DE"])
    nome = re.sub(r"[\r\n\"<>]", " ", nome_empresa or nome_cfg).strip()[:70]
    return formataddr((nome, endereco)) if nome else endereco
