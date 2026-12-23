"""NF-e modelo 55 (leiaute 4.00) para qualquer empresa da conta: montar, assinar e conversar com a SEFAZ da UF.

Portado do emissor da casa (`apps/factory/src/factory_cauteloso/nfe`, que emite em produção para a Kiki Bags desde
26/09 na SVRS), sem lxml e sem erpbrasil: o XML já sai canônico (como a DPS da NFS-e), a assinatura é a de
`dps.assinar` com RSA-SHA1 (manual da NF-e 7.0) e o TLS mútuo é o de `sefin.contexto_tls` (chave só em memória).
Mantidas as regras que aquele emissor aprendeu na SEFAZ:
  - nenhum espaço ou quebra entre tags (rejeição 588, "caracteres de edição");
  - cNF nunca igual ao nNF; o destinatário em homologação tem nome fixo;
  - frete rateado pelos itens, com o último fechando a conta (regras 534/535);
  - a situação ATUAL de uma nota é o cStat do retConsSitNFe, nunca o do protNFe guardado dentro dele.

Escopo: Simples Nacional e MEI (CRT 1 e 4), ICMS por CSOSN 102/103/300/400/500, PIS/Cofins CST 49 sem destaque; e
regime normal (CRT 3, Lucro Presumido e Real) com ICMS CST 00, 20, 40, 41, 50 e 60 (FCP opcional) e PIS/Cofins por
alíquota (01, 02), sem incidência (04 a 09) ou outras (49, 99). A tributação de cada item é a que vem no pedido (quem
decide é o contador); aqui só se monta e se calcula. Recusado antes de ir à SEFAZ: ST calculada na nota (CST 10, 30,
70, 90), diferimento (51), IPI e venda interestadual a consumidor final não contribuinte (DIFAL).
As autorizadoras das 27 UFs estão em `sefaz_nfe.json` (gerado da nfelib 3.3); só a SVRS foi medida emitindo.

NFC-e (modelo 65, venda presencial ao consumidor final) sai do mesmo `montar` com `Venda(modelo="65")`: destinatário
opcional (só CPF/CNPJ, sem IE), sempre presencial e dentro da UF, sem frete, DANFE NFC-e (tpImp 4) e o grupo
infNFeSupl com o QR-Code e a URL de consulta da UF. Autorizadoras e URLs do QR-Code das 27 UFs em `sefaz_nfce.json`
(gerado do sped-nfe). QR-Code versão 2 (com CSC) onde a UF ainda pede; versão 3 (sem CSC, NT 2025.001) onde já aceita.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import re
import secrets
import ssl
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

import dps

NS = "http://www.portalfiscal.inf.br/nfe"
SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
AQUI = Path(__file__).resolve().parent
SERVIDORES = json.loads((AQUI / "sefaz_nfe.json").read_text(encoding="utf-8"))
SERVIDORES_NFCE = json.loads((AQUI / "sefaz_nfce.json").read_text(encoding="utf-8"))
# NFC-e de homologação: além do destinatário, a descrição do 1º item tem de ser este texto (regra 373 do MOC).
XPROD_HOMOLOGACAO = "NOTA FISCAL EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL"
CA_ICP = AQUI / "icp-brasil-raizes.pem"
XNOME_HOMOLOGACAO = "NF-E EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL"
VER_PROC = "nota-aberta-nfe-1"
MODELOS = ("55", "65")
CUF = {"RO": "11", "AC": "12", "AM": "13", "RR": "14", "PA": "15", "AP": "16", "TO": "17", "MA": "21", "PI": "22",
       "CE": "23", "RN": "24", "PB": "25", "PE": "26", "AL": "27", "SE": "28", "BA": "29", "MG": "31", "ES": "32",
       "RJ": "33", "SP": "35", "PR": "41", "SC": "42", "RS": "43", "MS": "50", "MT": "51", "GO": "52", "DF": "53"}
UF_DO_CUF = {v: k for k, v in CUF.items()}
CRT = {"simples": "1", "mei": "4", "normal": "3"}
CST_ICMS = ("00", "20", "40", "41", "50", "60")
CST_ICMS_FORA = {"10": "ST calculada na própria nota", "30": "ST calculada na própria nota",
                 "70": "redução com ST na própria nota", "90": "ST ou outras situações (CST 90)", "51": "diferimento"}
CST_PIS_ALIQ = ("01", "02")
CST_PIS_NT = ("04", "05", "06", "07", "08", "09")
CST_PIS_OUTR = ("49", "99")
CSOSN = ("102", "103", "300", "400", "500")
# tPag (NT 2020.006 e 2023.004). 90 = sem pagamento (vPag 0); 99 = outros (exige xPag).
PAGAMENTOS = {"dinheiro": "01", "cheque": "02", "credito": "03", "debito": "04", "vale_alimentacao": "10",
              "boleto": "15", "deposito": "16", "pix": "17", "transferencia": "18", "sem_pagamento": "90", "outros": "99"}
SERVICOS = {"status": ("NFeStatusServico4", "nfeStatusServicoNF"), "autorizacao": ("NFeAutorizacao4", "nfeAutorizacaoLote"),
            "consulta": ("NFeConsultaProtocolo4", "nfeConsultaNF"), "evento": ("NFeRecepcaoEvento4", "nfeRecepcaoEvento"),
            "inutilizacao": ("NFeInutilizacao4", "nfeInutilizacaoNF")}
TEXTO_SIMPLES = "DOCUMENTO EMITIDO POR ME OU EPP OPTANTE PELO SIMPLES NACIONAL. NAO GERA DIREITO A CREDITO FISCAL DE IPI."
TEXTO_MEI = "DOCUMENTO EMITIDO POR MICROEMPREENDEDOR INDIVIDUAL (MEI). NAO GERA DIREITO A CREDITO FISCAL DE IPI."
BRASILIA = dt.timezone(dt.timedelta(hours=-3))


class NfeInvalida(ValueError):
    pass


# ------------------------------------------------------------------------------------------------- utilidades

def _dig(texto) -> str:
    return re.sub(r"\D", "", str(texto or ""))


def _dec(valor, campo: str) -> Decimal:
    t = str(valor if valor is not None else "").strip().replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        d = Decimal(t)
    except InvalidOperation:
        raise NfeInvalida(f"{campo}: número inválido") from None
    if not d.is_finite() or d < 0:
        raise NfeInvalida(f"{campo}: número inválido")
    return d


def d2(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.01"), ROUND_HALF_UP))


def dq(v: Decimal, casas: int) -> str:
    return str(v.quantize(Decimal(1).scaleb(-casas), ROUND_HALF_UP))


def _texto(texto, limite: int) -> str:
    """Sem espaço nas pontas nem duplo (rejeição de "caracteres de edição"), sem quebra de linha."""
    return " ".join(str(texto or "").split())[:limite]


def _el(nome: str, conteudo) -> str:
    corpo = "".join(conteudo) if isinstance(conteudo, list) else dps._esc(str(conteudo))
    return f"<{nome}>{corpo}</{nome}>"


def _opt(nome: str, conteudo) -> str:
    return _el(nome, conteudo) if conteudo not in (None, "", []) else ""


def dv_mod11(base: str) -> str:
    soma, peso = 0, 2
    for c in reversed(base):
        soma += int(c) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    return "0" if resto < 2 else str(11 - resto)


def cpf_valido(cpf: str) -> bool:
    c = _dig(cpf)
    if len(c) != 11 or len(set(c)) == 1:
        return False
    for n in (9, 10):
        s = sum(int(c[i]) * (n + 1 - i) for i in range(n))
        if (s * 10 % 11) % 10 != int(c[n]):
            return False
    return True


def cnpj_valido(cnpj: str) -> bool:
    c = _dig(cnpj)
    if len(c) != 14 or len(set(c)) == 1:
        return False
    for n in (12, 13):
        pesos = list(range(n - 7, 1, -1)) + list(range(9, 1, -1))
        s = sum(int(c[i]) * pesos[i] for i in range(n))
        dv = 0 if s % 11 < 2 else 11 - s % 11
        if dv != int(c[n]):
            return False
    return True


def chave_acesso(cuf: str, quando: dt.datetime, cnpj: str, serie: int, nnf: int, tp_emis: int, cnf: str,
                 modelo: str = "55") -> str:
    base = f"{cuf}{quando:%y%m}{_dig(cnpj):0>14}{modelo}{serie:03d}{nnf:09d}{tp_emis}{cnf}"
    if len(base) != 43:
        raise NfeInvalida("chave de acesso fora do tamanho")
    return base + dv_mod11(base)


# ------------------------------------------------------------------------------------------------- dados

@dataclass(frozen=True)
class Endereco:
    logradouro: str
    numero: str
    bairro: str
    municipio_ibge: str
    municipio: str
    uf: str
    cep: str
    complemento: str = ""
    telefone: str = ""

    def validar(self, quem: str) -> None:
        if self.uf not in CUF:
            raise NfeInvalida(f"{quem}: UF inválida")
        if len(_dig(self.municipio_ibge)) != 7 or _dig(self.municipio_ibge)[:2] != CUF[self.uf]:
            raise NfeInvalida(f"{quem}: código IBGE do município não é da UF {self.uf}")
        if len(_dig(self.cep)) != 8:
            raise NfeInvalida(f"{quem}: CEP tem 8 dígitos")
        for nome, valor in (("logradouro", self.logradouro), ("número", self.numero), ("bairro", self.bairro),
                            ("município", self.municipio)):
            if not _texto(valor, 60):
                raise NfeInvalida(f"{quem}: falta {nome}")

    def xml(self, tag: str) -> str:
        return _el(tag, [_el("xLgr", _texto(self.logradouro, 60)), _el("nro", _texto(self.numero, 60)),
                         _opt("xCpl", _texto(self.complemento, 60)), _el("xBairro", _texto(self.bairro, 60)),
                         _el("cMun", _dig(self.municipio_ibge)), _el("xMun", _texto(self.municipio, 60)),
                         _el("UF", self.uf), _el("CEP", _dig(self.cep)), _el("cPais", "1058"), _el("xPais", "BRASIL"),
                         _opt("fone", _dig(self.telefone)[:14])])


@dataclass(frozen=True)
class Emitente:
    cnpj: str
    razao: str
    ie: str
    regime: str  # simples | mei
    endereco: Endereco
    fantasia: str = ""


@dataclass(frozen=True)
class Destinatario:
    documento: str  # CPF ou CNPJ
    nome: str
    endereco: Endereco | None  # NFC-e: opcional
    ie: str = ""  # vazio ou ISENTO = não contribuinte
    email: str = ""


@dataclass(frozen=True)
class Item:
    codigo: str
    descricao: str
    ncm: str
    quantidade: Decimal
    valor_unitario: Decimal
    unidade: str = "UN"
    gtin: str = ""
    cfop: str = ""  # vazio = 5102/6102 (revenda dentro/fora da UF)
    csosn: str = "102"
    origem: str = "0"
    cest: str = ""
    # regime normal (CRT 3): percentuais como no XML (18 = 18%)
    cst_icms: str = ""
    aliquota_icms: Decimal = Decimal(0)
    reducao_bc_icms: Decimal = Decimal(0)
    aliquota_fcp: Decimal = Decimal(0)
    cst_pis: str = ""
    aliquota_pis: Decimal = Decimal(0)
    cst_cofins: str = ""
    aliquota_cofins: Decimal = Decimal(0)

    @property
    def total(self) -> Decimal:
        return (self.quantidade * self.valor_unitario).quantize(Decimal("0.01"), ROUND_HALF_UP)


@dataclass(frozen=True)
class Pagamento:
    forma: str  # chave de PAGAMENTOS
    valor: Decimal
    descricao: str = ""


@dataclass
class Venda:
    emitente: Emitente
    destinatario: Destinatario | None  # NFC-e: None = consumidor não identificado
    itens: list[Item]
    pagamentos: list[Pagamento]
    serie: int
    numero: int
    producao: bool
    emitida_em: dt.datetime
    frete: Decimal = Decimal(0)
    presencial: bool = False  # indPres 1 (presencial) ou 2 (internet)
    # indFinal. None = pela IE: com IE, revenda (0); sem IE, consumidor final (1). Empresa com IE que compra para uso
    # próprio (material de consumo, ativo) também é consumidor final: True. Quem compra para revender: False.
    consumidor_final: bool | None = None
    natureza: str = "VENDA DE MERCADORIA"
    informacoes: str = ""
    cnf: str = field(default_factory=lambda: f"{secrets.randbelow(100_000_000):08d}")
    modelo: str = "55"
    csc_id: str = ""  # NFC-e, QR-Code v2: identificador do CSC na SEFAZ
    csc: str = ""  # NFC-e, QR-Code v2: o código (segredo) do CSC


def qrcode_nfce(chave: str, uf: str, producao: bool, csc_id: str = "", csc: str = "") -> tuple[str, str]:
    """(texto do QR-Code, URL de consulta por chave) da NFC-e emitida normal (tpEmis 1).

    v2 (MOC DANFE NFC-e 5.00): p=chave|2|tpAmb|idCSC sem zeros à esquerda|SHA1(chave|2|tpAmb|idCSC + CSC) em hexa.
    v3 (NT 2025.001): p=chave|3|tpAmb, sem CSC nem hash. A versão é a que a UF espera no ambiente (sefaz_nfce.json)."""
    amb = "producao" if producao else "homologacao"
    qr = SERVIDORES_NFCE["qrcode"][uf][amb]
    tp = "1" if producao else "2"
    if qr["versao"] == "3":
        texto = f"{qr['url']}?p={chave}|3|{tp}"
    else:
        if not re.fullmatch(r"\d{1,6}", _dig(csc_id)) or not (csc or "").strip():
            raise NfeInvalida(f"a SEFAZ-{uf} pede o CSC (código de segurança do contribuinte) e o seu identificador "
                              f"para o QR-Code da NFC-e em {'produção' if producao else 'homologação'}; gere no site da SEFAZ")
        pre = f"{chave}|2|{tp}|{int(_dig(csc_id))}"
        texto = f"{qr['url']}?p={pre}|{hashlib.sha1((pre + csc.strip()).encode()).hexdigest().upper()}"
    return texto, SERVIDORES_NFCE["url_chave"][uf][amb]


def montar(v: Venda) -> tuple[str, str]:
    """(chave de acesso, XML canônico sem assinatura)."""
    if v.modelo not in MODELOS:
        raise NfeInvalida("modelo é 55 (NF-e) ou 65 (NFC-e)")
    nfce = v.modelo == "65"
    if nfce:
        v.presencial, v.frete = True, Decimal(0)
    e, d = v.emitente, v.destinatario
    if e.regime not in CRT:
        raise NfeInvalida("regime do emitente: simples, mei ou normal")
    normal = e.regime == "normal"
    if not cnpj_valido(e.cnpj):
        raise NfeInvalida("CNPJ do emitente inválido")
    if not re.fullmatch(r"\d{2,14}", _dig(e.ie)):
        raise NfeInvalida("inscrição estadual do emitente é obrigatória na NF-e")
    e.endereco.validar("emitente")
    if d is None and not nfce:
        raise NfeInvalida("a NF-e precisa do destinatário")
    if d is not None and d.endereco is None and not nfce:
        raise NfeInvalida("a NF-e precisa do endereço do destinatário")
    if d is not None and d.endereco is not None:
        d.endereco.validar("destinatário")
    doc = _dig(d.documento) if d is not None else ""
    if d is not None and not (cpf_valido(doc) if len(doc) == 11 else cnpj_valido(doc)):
        raise NfeInvalida("CPF ou CNPJ do destinatário inválido")
    if d is not None and not nfce and not _texto(d.nome, 60):
        raise NfeInvalida("nome do destinatário")
    if nfce and d is not None and d.ie.strip() and d.ie.strip().upper() != "ISENTO":
        raise NfeInvalida("NFC-e é para consumidor final: destinatário sem inscrição estadual (para contribuinte, NF-e)")
    if nfce and d is not None and d.endereco is not None and d.endereco.uf != e.endereco.uf:
        raise NfeInvalida("NFC-e é só para venda dentro da UF do emitente")
    if not v.itens or len(v.itens) > 990:
        raise NfeInvalida("a nota tem de 1 a 990 itens")
    if not (0 <= v.serie <= 999) or not (1 <= v.numero <= 999_999_999):
        raise NfeInvalida("série de 0 a 999 e número de 1 a 999.999.999")
    for n, it in enumerate(v.itens, 1):
        if not re.fullmatch(r"\d{8}", _dig(it.ncm)):
            raise NfeInvalida(f"item {n}: NCM tem 8 dígitos")
        if normal:
            _validar_normal(n, it)
        elif it.csosn not in CSOSN:
            raise NfeInvalida(f"item {n}: CSOSN aceito aqui: {', '.join(CSOSN)}")
        if it.cfop and not re.fullmatch(r"[56]\d{3}", it.cfop):
            raise NfeInvalida(f"item {n}: CFOP de saída começa com 5 (dentro da UF) ou 6 (fora)")
        if nfce and it.cfop and it.cfop[0] != "5":
            raise NfeInvalida(f"item {n}: NFC-e é venda dentro da UF; CFOP começa com 5 (ex.: 5102)")
        if it.quantidade <= 0 or it.total <= 0:
            raise NfeInvalida(f"item {n}: quantidade e valor maiores que zero")
        if not _texto(it.descricao, 120) or not _texto(it.codigo, 60):
            raise NfeInvalida(f"item {n}: código e descrição")

    agora = v.emitida_em.astimezone(BRASILIA).replace(microsecond=0)
    cuf, uf_e = CUF[e.endereco.uf], e.endereco.uf
    uf_d = d.endereco.uf if d is not None and d.endereco is not None else uf_e
    cnf = v.cnf if v.cnf != f"{v.numero:08d}"[-8:] else f"{(int(v.cnf) + 1) % 100_000_000:08d}"
    chave = chave_acesso(cuf, agora, e.cnpj, v.serie, v.numero, 1, cnf, v.modelo)
    ie_dest = "" if d is None or d.ie.strip().upper() in ("", "ISENTO") else _dig(d.ie)
    contribuinte = bool(ie_dest)
    dentro = uf_e == uf_d
    if normal and not dentro and not contribuinte and any(it.cst_icms in ("00", "20") for it in v.itens):
        raise NfeInvalida("venda para consumidor final não contribuinte de outra UF exige o DIFAL (EC 87/2015), que "
                          "ainda não é calculado aqui")

    total_prod = sum((i.total for i in v.itens), Decimal(0))
    frete = v.frete.quantize(Decimal("0.01"), ROUND_HALF_UP)
    fretes, acumulado = [], Decimal(0)
    for n, it in enumerate(v.itens):
        f = frete - acumulado if n == len(v.itens) - 1 else (frete * it.total / total_prod).quantize(Decimal("0.01"), ROUND_HALF_UP)
        fretes.append(f)
        acumulado += f
    vnf = total_prod + frete
    pagos = sum((p.valor for p in v.pagamentos), Decimal(0)).quantize(Decimal("0.01"))
    if not v.pagamentos:
        raise NfeInvalida("informe a forma de pagamento")
    for p in v.pagamentos:
        if p.forma not in PAGAMENTOS:
            raise NfeInvalida(f"forma de pagamento: {', '.join(PAGAMENTOS)}")
        if p.forma == "outros" and not _texto(p.descricao, 60):
            raise NfeInvalida("pagamento 'outros' pede a descrição")
    sem_pagamento = all(p.forma == "sem_pagamento" for p in v.pagamentos)
    if (pagos != 0) if sem_pagamento else (pagos != vnf.quantize(Decimal("0.01"))):
        raise NfeInvalida(f"pagamentos ({pagos}) não fecham com o total da nota ({d2(vnf)})")

    ide = [_el("cUF", cuf), _el("cNF", cnf), _el("natOp", _texto(v.natureza, 60)), _el("mod", v.modelo),
           _el("serie", str(v.serie)), _el("nNF", str(v.numero)), _el("dhEmi", agora.isoformat()), _el("tpNF", "1"),
           _el("idDest", "1" if dentro else "2"), _el("cMunFG", _dig(e.endereco.municipio_ibge)),
           _el("tpImp", "4" if nfce else "1"),
           _el("tpEmis", "1"), _el("cDV", chave[-1]), _el("tpAmb", "1" if v.producao else "2"), _el("finNFe", "1"),
           _el("indFinal", "1" if (v.consumidor_final if v.consumidor_final is not None else not contribuinte) else "0"),
           _el("indPres", "1" if v.presencial else "2"),
           # indIntermed só existe na venda não presencial (regra 435); aqui sempre sem intermediador.
           "" if v.presencial else _el("indIntermed", "0"), _el("procEmi", "0"), _el("verProc", VER_PROC)]
    emit = [_el("CNPJ", _dig(e.cnpj)), _el("xNome", _texto(e.razao, 60)), _opt("xFant", _texto(e.fantasia, 60)),
            e.endereco.xml("enderEmit"), _el("IE", _dig(e.ie)), _el("CRT", CRT[e.regime])]
    dest = [] if d is None else [
        _el("CNPJ" if len(doc) == 14 else "CPF", doc),
        _opt("xNome", XNOME_HOMOLOGACAO if not v.producao else _texto(d.nome, 60)),
        d.endereco.xml("enderDest") if d.endereco is not None else "",
        _el("indIEDest", "1" if contribuinte else "9"), _opt("IE", ie_dest), _opt("email", _texto(d.email, 60))]
    dets = []
    somas = {k: Decimal(0) for k in ("vBC", "vICMS", "vFCP", "vPIS", "vCOFINS")}
    for n, (it, f) in enumerate(zip(v.itens, fretes), 1):
        cfop = it.cfop or ("5102" if dentro else "6102")
        if (cfop[0] == "5") != dentro:
            raise NfeInvalida(f"item {n}: CFOP {cfop} não combina com destino {'na' if dentro else 'fora da'} UF")
        gtin = _dig(it.gtin) or "SEM GTIN"
        xprod = XPROD_HOMOLOGACAO if nfce and not v.producao and n == 1 else _texto(it.descricao, 120)
        prod = [_el("cProd", _texto(it.codigo, 60)), _el("cEAN", gtin), _el("xProd", xprod),
                _el("NCM", _dig(it.ncm)), _opt("CEST", _dig(it.cest)), _el("CFOP", cfop), _el("uCom", _texto(it.unidade, 6)),
                _el("qCom", dq(it.quantidade, 4)), _el("vUnCom", dq(it.valor_unitario, 10)), _el("vProd", d2(it.total)),
                _el("cEANTrib", gtin), _el("uTrib", _texto(it.unidade, 6)), _el("qTrib", dq(it.quantidade, 4)),
                _el("vUnTrib", dq(it.valor_unitario, 10)), _opt("vFrete", d2(f) if f else ""), _el("indTot", "1")]
        if normal:
            imposto, valores = _impostos_normal(it, it.total + f)
            for k, val in valores.items():
                somas[k] += val
        else:
            # ICMSSN102 vale para 102, 103, 300 e 400; o 500 (ST cobrada antes) tem grupo próprio, só orig+CSOSN.
            grupo = "ICMSSN500" if it.csosn == "500" else "ICMSSN102"
            imposto = [_el("ICMS", [_el(grupo, [_el("orig", it.origem), _el("CSOSN", it.csosn)])])]
            for trib in ("PIS", "COFINS"):
                imposto.append(_el(trib, [_el(f"{trib}Outr", [_el("CST", "49"), _el("vBC", "0.00"), _el(f"p{trib}", "0.0000"),
                                                                _el(f"v{trib}", "0.00")])]))
        dets.append(f'<det nItem="{n}">' + _el("prod", prod) + _el("imposto", imposto) + "</det>")
    zero = "0.00"
    tot = [_el("vBC", d2(somas["vBC"])), _el("vICMS", d2(somas["vICMS"])), _el("vICMSDeson", zero),
           _el("vFCP", d2(somas["vFCP"]))]
    tot += [_el(t, zero) for t in ("vBCST", "vST", "vFCPST", "vFCPSTRet")]
    tot += [_el("vProd", d2(total_prod)), _el("vFrete", d2(frete))]
    tot += [_el(t, zero) for t in ("vSeg", "vDesc", "vII", "vIPI", "vIPIDevol")]
    tot += [_el("vPIS", d2(somas["vPIS"])), _el("vCOFINS", d2(somas["vCOFINS"])), _el("vOutro", zero)]
    tot += [_el("vNF", d2(vnf))]
    # NFC-e com cartão ou PIX leva o grupo card; tpIntegra 2 = pagamento não integrado ao sistema de automação.
    pag = [_el("detPag", [_el("indPag", "0"), _el("tPag", PAGAMENTOS[p.forma]),
                          _opt("xPag", _texto(p.descricao, 60) if p.forma == "outros" else ""),
                          _el("vPag", d2(p.valor)),
                          _el("card", [_el("tpIntegra", "2")]) if nfce and p.forma in ("credito", "debito", "pix") else ""])
           for p in v.pagamentos]
    aviso = "" if normal else (TEXTO_MEI if e.regime == "mei" else TEXTO_SIMPLES)
    texto = " ".join(x for x in (aviso, _texto(v.informacoes, 4000)) if x)
    corpo = "".join([_el("ide", ide), _el("emit", emit), _el("dest", dest) if dest else "", *dets,
                     _el("total", [_el("ICMSTot", tot)]),
                     _el("transp", [_el("modFrete", "0" if frete else "9")]), _el("pag", pag),
                     *([_el("infAdic", [_el("infCpl", texto[:5000])])] if texto else [])])
    supl = ""
    if nfce:  # fora do infNFe (não entra na assinatura) e antes da Signature
        qr, url_chave = qrcode_nfce(chave, uf_e, v.producao, v.csc_id, v.csc)
        supl = f"<infNFeSupl><qrCode><![CDATA[{qr}]]></qrCode><urlChave>{dps._esc(url_chave)}</urlChave></infNFeSupl>"
    return chave, f'<NFe xmlns="{NS}"><infNFe Id="NFe{chave}" versao="4.00">{corpo}</infNFe>{supl}</NFe>'


def _pct(v: Decimal) -> str:
    return dq(v, 4)


def _val(base: Decimal, aliquota: Decimal) -> Decimal:
    return (base * aliquota / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _validar_normal(n: int, it: Item) -> None:
    if it.cst_icms in CST_ICMS_FORA:
        raise NfeInvalida(f"item {n}: CST {it.cst_icms} ({CST_ICMS_FORA[it.cst_icms]}) ainda não é emitido aqui")
    if it.cst_icms not in CST_ICMS:
        raise NfeInvalida(f"item {n}: no regime normal informe cst_icms ({', '.join(CST_ICMS)})")
    if it.cst_icms in ("00", "20") and not 0 < it.aliquota_icms <= 100:
        raise NfeInvalida(f"item {n}: CST {it.cst_icms} pede aliquota_icms (ex.: 18)")
    if it.cst_icms == "20" and not 0 < it.reducao_bc_icms < 100:
        raise NfeInvalida(f"item {n}: CST 20 pede reducao_bc_icms (percentual de redução da base, ex.: 33.33)")
    if it.aliquota_fcp and (it.cst_icms not in ("00", "20") or not 0 < it.aliquota_fcp <= 4):
        raise NfeInvalida(f"item {n}: aliquota_fcp só com CST 00 ou 20, até 4%")
    for trib, cst, aliq in (("pis", it.cst_pis, it.aliquota_pis), ("cofins", it.cst_cofins, it.aliquota_cofins)):
        if cst not in CST_PIS_ALIQ + CST_PIS_NT + CST_PIS_OUTR:
            raise NfeInvalida(f"item {n}: no regime normal informe cst_{trib} (01, 02, 04 a 09, 49 ou 99)")
        if cst in CST_PIS_ALIQ and not 0 < aliq <= 100:
            raise NfeInvalida(f"item {n}: CST {cst} de {trib.upper()} pede aliquota_{trib} (ex.: {'0.65' if trib == 'pis' else '3'})")
        if aliq < 0 or aliq > 100:
            raise NfeInvalida(f"item {n}: aliquota_{trib} entre 0 e 100")


def _impostos_normal(it: Item, operacao: Decimal) -> tuple[list[str], dict]:
    """Grupos ICMS, PIS e COFINS de um item do regime normal. `operacao` = valor do produto + frete rateado, a base
    do ICMS (modBC 3, valor da operação) e do PIS/Cofins."""
    valores = {"vBC": Decimal(0), "vICMS": Decimal(0), "vFCP": Decimal(0), "vPIS": Decimal(0), "vCOFINS": Decimal(0)}
    cst = it.cst_icms
    if cst in ("00", "20"):
        bc = operacao if cst == "00" else (operacao * (100 - it.reducao_bc_icms) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
        vicms = _val(bc, it.aliquota_icms)
        grupo = [_el("orig", it.origem), _el("CST", cst), _el("modBC", "3")]
        if cst == "20":
            grupo.append(_el("pRedBC", _pct(it.reducao_bc_icms)))
        grupo += [_el("vBC", d2(bc)), _el("pICMS", _pct(it.aliquota_icms)), _el("vICMS", d2(vicms))]
        if it.aliquota_fcp:
            vfcp = _val(bc, it.aliquota_fcp)
            grupo += ([_el("pFCP", _pct(it.aliquota_fcp)), _el("vFCP", d2(vfcp))] if cst == "00" else
                      [_el("vBCFCP", d2(bc)), _el("pFCP", _pct(it.aliquota_fcp)), _el("vFCP", d2(vfcp))])
            valores["vFCP"] = vfcp
        valores["vBC"], valores["vICMS"] = bc, vicms
        icms = _el(f"ICMS{cst}", grupo)
    elif cst == "60":
        icms = _el("ICMS60", [_el("orig", it.origem), _el("CST", cst)])
    else:  # 40, 41, 50
        icms = _el("ICMS40", [_el("orig", it.origem), _el("CST", cst)])
    imposto = [_el("ICMS", [icms])]
    for trib, cst_t, aliq in (("PIS", it.cst_pis, it.aliquota_pis), ("COFINS", it.cst_cofins, it.aliquota_cofins)):
        if cst_t in CST_PIS_NT:
            imposto.append(_el(trib, [_el(f"{trib}NT", [_el("CST", cst_t)])]))
            continue
        valor = _val(operacao, aliq)
        nome = f"{trib}Aliq" if cst_t in CST_PIS_ALIQ else f"{trib}Outr"
        imposto.append(_el(trib, [_el(nome, [_el("CST", cst_t), _el("vBC", d2(operacao)), _el(f"p{trib}", _pct(aliq)),
                                             _el(f"v{trib}", d2(valor))])]))
        valores[f"v{trib}"] = valor
    return imposto, valores


def assinar(xml: str, chave_privada, certificado) -> str:
    return dps.assinar(xml, chave_privada, certificado, ns=NS, sha1=True)


# ------------------------------------------------------------------------------------------------- SEFAZ

@dataclass
class Retorno:
    alcancou: bool  # False = sem resposta: a nota fica DESCONHECIDA, nunca recusada
    cstat: str = ""
    motivo: str = ""
    protocolo: str = ""
    prot_xml: str = ""
    lote_cstat: str = ""
    bruto: str = ""

    @property
    def autorizada(self) -> bool:
        return self.cstat in ("100", "150")


def autorizadora(uf: str, modelo: str = "55") -> str:
    return (SERVIDORES_NFCE if modelo == "65" else SERVIDORES)["uf_autorizadora"][uf]


def url(uf: str, producao: bool, servico: str, modelo: str = "55") -> str:
    tabela = SERVIDORES_NFCE if modelo == "65" else SERVIDORES
    return tabela["autorizadoras"][autorizadora(uf, modelo)]["producao" if producao else "homologacao"][servico]


def envelope(servico: str, corpo: str) -> bytes:
    ns = f"http://www.portalfiscal.inf.br/nfe/wsdl/{SERVICOS[servico][0]}"
    return (f'<?xml version="1.0" encoding="utf-8"?><soap12:Envelope xmlns:soap12="{SOAP12}"><soap12:Body>'
            f'<nfeDadosMsg xmlns="{ns}">{corpo}</nfeDadosMsg></soap12:Body></soap12:Envelope>').encode()


def _resultado(resposta: bytes) -> ET.Element:
    raiz = ET.fromstring(resposta)
    for el in raiz.iter():
        if el.tag.endswith("}nfeResultMsg") and len(el):
            return el[0]
    raise ValueError("resposta SOAP sem nfeResultMsg: " + resposta[:300].decode("utf-8", "replace"))


def _t(el: ET.Element | None, tag: str) -> str:
    achado = el.find(f"{{{NS}}}{tag}") if el is not None else None
    return (achado.text or "") if achado is not None else ""


def interpretar(ret: ET.Element) -> Retorno:
    """retEnviNFe (síncrono) ou retConsSitNFe -> situação da nota."""
    prot = ret.find(f"{{{NS}}}protNFe")
    lote = _t(ret, "cStat")
    if prot is None:
        return Retorno(True, cstat=lote, motivo=_t(ret, "xMotivo"), lote_cstat=lote,
                       bruto=ET.tostring(ret, encoding="unicode"))
    inf = prot.find(f"{{{NS}}}infProt")
    ET.register_namespace("", NS)
    return Retorno(True, cstat=_t(inf, "cStat"), motivo=_t(inf, "xMotivo"), protocolo=_t(inf, "nProt"),
                   prot_xml=ET.tostring(prot, encoding="unicode", short_empty_elements=False), lote_cstat=lote,
                   bruto=ET.tostring(ret, encoding="unicode"))


# ------------------------------------------------------------------------------------------------- eventos

CANCELAMENTO, CARTA_CORRECAO = "110111", "110110"
DESC_EVENTO = {CANCELAMENTO: "Cancelamento", CARTA_CORRECAO: "Carta de Correcao"}
# Texto fixo da CC-e, igual a uma das duas enumerações do e110110_v1.00.xsd (a sem acento, aceita por todas as SEFAZ).
CONDICAO_USO_CCE = (
    "A Carta de Correcao e disciplinada pelo paragrafo 1o-A do art. 7o do Convenio S/N, de 15 de dezembro de 1970 e "
    "pode ser utilizada para regularizacao de erro ocorrido na emissao de documento fiscal, desde que o erro nao esteja "
    "relacionado com: I - as variaveis que determinam o valor do imposto tais como: base de calculo, aliquota, "
    "diferenca de preco, quantidade, valor da operacao ou da prestacao; II - a correcao de dados cadastrais que "
    "implique mudanca do remetente ou do destinatario; III - a data de emissao ou de saida.")
EVENTO_OK = {"135", "136", "155"}  # registrado e vinculado / registrado sem vínculo / cancelamento fora de prazo
CANCELADA = {"101", "151", "155"}  # situação da NF-e (consulta) depois do cancelamento
MAX_SEQ_CCE = 20


@dataclass
class Evento:
    chave: str
    cnpj: str
    tipo: str  # CANCELAMENTO ou CARTA_CORRECAO
    producao: bool
    quando: dt.datetime
    sequencia: int = 1
    protocolo: str = ""  # nProt da autorização (cancelamento)
    texto: str = ""  # xJust (cancelamento) ou xCorrecao (CC-e)


def _texto_evento(texto: str, minimo: int, maximo: int, campo: str) -> str:
    t = _texto(texto, maximo)
    if len(t) < minimo:
        raise NfeInvalida(f"{campo} precisa ter de {minimo} a {maximo} caracteres")
    return t


def montar_evento(ev: Evento) -> str:
    """<evento> canônico sem assinatura. O Id é ID + tpEvento + chave + nSeqEvento (2 dígitos)."""
    if not re.fullmatch(r"\d{44}", ev.chave):
        raise NfeInvalida("chave de acesso precisa de 44 dígitos")
    if ev.tipo not in DESC_EVENTO:
        raise NfeInvalida("tipo de evento não suportado")
    if not 1 <= ev.sequencia <= (MAX_SEQ_CCE if ev.tipo == CARTA_CORRECAO else 1):
        raise NfeInvalida("sequência do evento fora do limite (até 20 cartas de correção por nota)")
    if ev.tipo == CANCELAMENTO:
        if not re.fullmatch(r"\d{15}", ev.protocolo):
            raise NfeInvalida("protocolo de autorização ausente ou inválido")
        det = [_el("descEvento", DESC_EVENTO[ev.tipo]), _el("nProt", ev.protocolo),
               _el("xJust", _texto_evento(ev.texto, 15, 255, "a justificativa do cancelamento"))]
    else:
        det = [_el("descEvento", DESC_EVENTO[ev.tipo]),
               _el("xCorrecao", _texto_evento(ev.texto, 15, 1000, "o texto da carta de correção")),
               _el("xCondUso", CONDICAO_USO_CCE)]
    quando = ev.quando.astimezone(BRASILIA).replace(microsecond=0).isoformat()
    inf = [_el("cOrgao", ev.chave[:2]), _el("tpAmb", "1" if ev.producao else "2"), _el("CNPJ", _dig(ev.cnpj)),
           _el("chNFe", ev.chave), _el("dhEvento", quando), _el("tpEvento", ev.tipo), _el("nSeqEvento", str(ev.sequencia)),
           _el("verEvento", "1.00"), f'<detEvento versao="1.00">{"".join(det)}</detEvento>']
    ident = f"ID{ev.tipo}{ev.chave}{ev.sequencia:02d}"
    return f'<evento xmlns="{NS}" versao="1.00"><infEvento Id="{ident}">{"".join(inf)}</infEvento></evento>'


@dataclass
class RetornoEvento:
    alcancou: bool
    cstat: str = ""  # do evento (retEvento/infEvento); se o lote foi recusado, o do lote
    motivo: str = ""
    protocolo: str = ""
    quando: str = ""
    ret_xml: str = ""
    lote_cstat: str = ""

    @property
    def registrado(self) -> bool:
        return self.cstat in EVENTO_OK


def interpretar_evento(ret: ET.Element) -> RetornoEvento:
    lote = _t(ret, "cStat")
    r = ret.find(f"{{{NS}}}retEvento")
    if r is None:
        return RetornoEvento(True, cstat=lote, motivo=_t(ret, "xMotivo"), lote_cstat=lote)
    inf = r.find(f"{{{NS}}}infEvento")
    ET.register_namespace("", NS)
    return RetornoEvento(True, cstat=_t(inf, "cStat"), motivo=_t(inf, "xMotivo"), protocolo=_t(inf, "nProt"),
                         quando=_t(inf, "dhRegEvento"), lote_cstat=lote,
                         ret_xml=ET.tostring(r, encoding="unicode", short_empty_elements=False))


def proc_evento(evento_assinado: str, ret_xml: str) -> str:
    """Evento + retorno da SEFAZ: o XML que o emitente guarda (e manda ao contador) junto da NF-e."""
    return (f'<?xml version="1.0" encoding="UTF-8"?><procEventoNFe xmlns="{NS}" versao="1.00">'
            f'{evento_assinado}{ret_xml}</procEventoNFe>')


# ------------------------------------------------------------------------------------------------- inutilização

INUTILIZADA = "102"  # inutilização de número homologada
INUT_JA_FEITA = {"256", "563"}  # faixa já inutilizada / pedido igual já existe: o que se queria já está feito
MAX_FAIXA_INUT = 10_000


@dataclass
class Inutilizacao:
    uf: str
    cnpj: str
    producao: bool
    serie: int
    inicio: int
    fim: int
    justificativa: str
    quando: dt.datetime
    modelo: str = "55"


def montar_inutilizacao(i: Inutilizacao) -> str:
    """<inutNFe> canônico sem assinatura. Id = ID + cUF + ano + CNPJ + modelo 55 + série (3) + início (9) + fim (9)."""
    if i.uf not in CUF:
        raise NfeInvalida("UF inválida")
    if not 0 <= i.serie <= 999:
        raise NfeInvalida("série de 0 a 999")
    if not 1 <= i.inicio <= i.fim <= 999_999_999:
        raise NfeInvalida("faixa inválida: o número inicial vai de 1 até o final")
    if i.fim - i.inicio + 1 > MAX_FAIXA_INUT:
        raise NfeInvalida(f"faixa grande demais: até {MAX_FAIXA_INUT} números por pedido")
    xjust = _texto(i.justificativa, 255)
    if len(xjust) < 15:
        raise NfeInvalida("a justificativa da inutilização precisa ter de 15 a 255 caracteres")
    cuf, ano, cnpj = CUF[i.uf], i.quando.astimezone(BRASILIA).strftime("%y"), _dig(i.cnpj)
    if i.modelo not in MODELOS:
        raise NfeInvalida("modelo é 55 (NF-e) ou 65 (NFC-e)")
    ident = f"ID{cuf}{ano}{cnpj}{i.modelo}{i.serie:03d}{i.inicio:09d}{i.fim:09d}"
    inf = [_el("tpAmb", "1" if i.producao else "2"), _el("xServ", "INUTILIZAR"), _el("cUF", cuf), _el("ano", ano),
           _el("CNPJ", cnpj), _el("mod", i.modelo), _el("serie", str(i.serie)), _el("nNFIni", str(i.inicio)),
           _el("nNFFin", str(i.fim)), _el("xJust", xjust)]
    return f'<inutNFe xmlns="{NS}" versao="4.00"><infInut Id="{ident}">{"".join(inf)}</infInut></inutNFe>'


@dataclass
class RetornoInut:
    alcancou: bool
    cstat: str = ""
    motivo: str = ""
    protocolo: str = ""
    quando: str = ""
    ret_xml: str = ""

    @property
    def inutilizada(self) -> bool:
        return self.cstat == INUTILIZADA


def interpretar_inut(ret: ET.Element) -> RetornoInut:
    inf = ret.find(f"{{{NS}}}infInut")
    ET.register_namespace("", NS)
    return RetornoInut(True, cstat=_t(inf, "cStat"), motivo=_t(inf, "xMotivo"), protocolo=_t(inf, "nProt"),
                       quando=_t(inf, "dhRecbto"), ret_xml=ET.tostring(ret, encoding="unicode", short_empty_elements=False))


def proc_inut(inut_assinada: str, ret_xml: str) -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?><ProcInutNFe xmlns="{NS}" versao="4.00">'
            f'{inut_assinada}{ret_xml}</ProcInutNFe>')


def nfe_proc(nfe_assinada: str, prot_xml: str) -> str:
    """NF-e + protocolo: o XML que o emitente guarda por 5 anos e manda ao cliente."""
    return f'<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="{NS}" versao="4.00">{nfe_assinada}{prot_xml}</nfeProc>'


def contexto(pfx: bytes, senha: str) -> ssl.SSLContext:
    """TLS mútuo com o A1 em memória (sefin.contexto_tls) confiando nas raízes públicas e na ICP-Brasil: a SVRS usa
    cadeia ICP-Brasil, a SVC-AN usa GlobalSign (medido pelo emissor da casa em 26/09)."""
    import sefin
    ctx = sefin.contexto_tls(pfx, senha)
    ctx.load_verify_locations(cafile=str(CA_ICP))
    return ctx


class Sefaz:
    def __init__(self, *, uf: str, producao: bool, pfx: bytes, senha: str, timeout: float = 60.0, transporte=None,
                 modelo: str = "55"):
        if uf not in CUF:
            raise NfeInvalida("UF inválida")
        self.uf, self.producao, self.timeout, self.modelo = uf, producao, timeout, modelo
        self._pfx, self._senha = pfx, senha
        self._transporte = transporte or self._post

    def _post(self, endereco: str, corpo: bytes, cabecalhos: dict) -> bytes | None:
        u = urllib.parse.urlsplit(endereco)
        conn = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=self.timeout,
                                           context=contexto(self._pfx, self._senha))
        try:
            conn.request("POST", u.path + (f"?{u.query}" if u.query else ""), body=corpo, headers=cabecalhos)
            r = conn.getresponse()
            dados = r.read()
        except (OSError, http.client.HTTPException):
            return None
        finally:
            conn.close()
        if r.status >= 500 and b"nfeResultMsg" not in dados:
            return None
        return dados

    def _chamar(self, servico: str, corpo: str) -> ET.Element | None:
        ns, op = SERVICOS[servico]
        cab = {"Content-Type": f'application/soap+xml; charset=utf-8; action="http://www.portalfiscal.inf.br/nfe/wsdl/{ns}/{op}"'}
        resposta = self._transporte(url(self.uf, self.producao, servico, self.modelo), envelope(servico, corpo), cab)
        if resposta is None:
            return None
        try:
            return _resultado(resposta)
        except (ET.ParseError, ValueError):
            return None

    def _amb(self) -> str:
        return "1" if self.producao else "2"

    def status(self) -> Retorno:
        ret = self._chamar("status", f'<consStatServ xmlns="{NS}" versao="4.00"><tpAmb>{self._amb()}</tpAmb>'
                                     f"<cUF>{CUF[self.uf]}</cUF><xServ>STATUS</xServ></consStatServ>")
        return Retorno(False) if ret is None else Retorno(True, cstat=_t(ret, "cStat"), motivo=_t(ret, "xMotivo"))

    def autorizar(self, nfe_assinada: str, lote: str) -> Retorno:
        if f"<tpAmb>{self._amb()}</tpAmb>" not in nfe_assinada:
            raise NfeInvalida("ambiente da nota diferente do ambiente da SEFAZ chamada")
        ret = self._chamar("autorizacao", f'<enviNFe xmlns="{NS}" versao="4.00"><idLote>{lote}</idLote>'
                                          f"<indSinc>1</indSinc>{nfe_assinada}</enviNFe>")
        return Retorno(False) if ret is None else interpretar(ret)

    def inutilizar(self, inut_assinada: str) -> RetornoInut:
        if f"<tpAmb>{self._amb()}</tpAmb>" not in inut_assinada:
            raise NfeInvalida("ambiente da inutilização diferente do ambiente da SEFAZ chamada")
        ret = self._chamar("inutilizacao", inut_assinada)
        return RetornoInut(False) if ret is None else interpretar_inut(ret)

    def evento(self, evento_assinado: str, lote: str) -> RetornoEvento:
        if f"<tpAmb>{self._amb()}</tpAmb>" not in evento_assinado:
            raise NfeInvalida("ambiente do evento diferente do ambiente da SEFAZ chamada")
        ret = self._chamar("evento", f'<envEvento xmlns="{NS}" versao="1.00"><idLote>{lote}</idLote>'
                                     f"{evento_assinado}</envEvento>")
        return RetornoEvento(False) if ret is None else interpretar_evento(ret)

    def consultar(self, chave: str) -> Retorno:
        ret = self._chamar("consulta", f'<consSitNFe xmlns="{NS}" versao="4.00"><tpAmb>{self._amb()}</tpAmb>'
                                       f"<xServ>CONSULTAR</xServ><chNFe>{chave}</chNFe></consSitNFe>")
        if ret is None:
            return Retorno(False)
        r = interpretar(ret)
        # A situação de agora é o cStat do retConsSitNFe; o protNFe guarda o 100 da autorização para sempre.
        return Retorno(True, cstat=_t(ret, "cStat"), motivo=_t(ret, "xMotivo"), protocolo=r.protocolo,
                       prot_xml=r.prot_xml, bruto=r.bruto)
