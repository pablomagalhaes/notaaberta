"""MDF-e (modelo 58, leiaute 3.00), modal rodoviário, transportador de carga própria: montar, assinar e falar com a
SEFAZ Virtual do RS (que autoriza o MDF-e de todos os estados).

Escopo: a empresa levando a própria mercadoria, em veículo próprio, com NF-e já autorizadas (tpEmit 2, sem tpTransp:
por isso o CIOT da NT 2026.001 não é pedido). Frete contratado de terceiro, CT-e e outros modais ficam de fora.
XML canônico como o da NF-e; assinatura RSA-SHA1 (`dps.assinar`); a recepção síncrona manda o MDF-e em gzip+base64.
"""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import http.client
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from decimal import Decimal

import dps
import nfe
from nfe import CUF, _dig, _el, _opt, _texto

NS = "http://www.portalfiscal.inf.br/mdfe"
VER = "3.00"
VER_PROC = "nota-aberta-mdfe-1"
QRCODE = "https://dfe-portal.svrs.rs.gov.br/mdfe/qrCode"
ENCERRAMENTO, CANCELAMENTO = "110112", "110111"
NAO_CONSTA = "217"
EVENTO_OK = {"135", "136"}
SERVICOS = {"recepcao": ("MDFeRecepcaoSinc", "mdfeRecepcao"), "evento": ("MDFeRecepcaoEvento", "mdfeRecepcaoEvento"),
            "consulta": ("MDFeConsulta", "mdfeConsultaMDF")}
TIPOS_RODADO = {"01": "Truck", "02": "Toco", "03": "Cavalo mecânico", "04": "Van", "05": "Utilitário", "06": "Outros"}
TIPOS_CARROCERIA = {"00": "Não se aplica", "01": "Aberta", "02": "Baú", "03": "Graneleira", "04": "Porta container",
                    "05": "Sider"}
# Divisas entre estados: dá o percurso mais curto quando quem chama não informa.
DIVISAS = {
    "AC": "AM RO", "AL": "PE SE BA", "AM": "AC RR PA MT RO", "AP": "PA", "BA": "SE AL PE PI TO GO MG ES",
    "CE": "RN PB PE PI", "DF": "GO MG", "ES": "BA MG RJ", "GO": "TO BA MG DF MS MT", "MA": "PI TO PA",
    "MG": "BA ES RJ SP MS GO DF", "MS": "MT GO MG SP PR", "MT": "RO AM PA TO GO MS", "PA": "AP RR AM MT TO MA",
    "PB": "RN CE PE", "PE": "PB CE PI BA AL", "PI": "MA CE PE BA TO", "PR": "SP MS SC", "RJ": "ES MG SP",
    "RN": "CE PB", "RO": "AC AM MT", "RR": "AM PA", "RS": "SC", "SC": "PR RS", "SE": "AL BA", "SP": "RJ MG MS PR",
    "TO": "MA PI BA GO MT PA",
}


class MdfeInvalido(ValueError):
    pass


def percurso(origem: str, destino: str) -> list[str]:
    """UFs ENTRE a origem e o destino, pelo caminho com menos divisas."""
    if origem == destino:
        return []
    fila, visto = [[origem]], {origem}
    while fila:
        caminho = fila.pop(0)
        for uf in DIVISAS.get(caminho[-1], "").split():
            if uf == destino:
                return caminho[1:]
            if uf not in visto:
                visto.add(uf)
                fila.append(caminho + [uf])
    return []


def chave_acesso(cuf: str, quando: dt.datetime, cnpj: str, serie: int, numero: int, codigo: str) -> str:
    base = f"{cuf}{quando:%y%m}{cnpj}58{serie:03d}{numero:09d}1{codigo}"
    return base + nfe.dv_mod11(base)


@dataclass
class Documento:
    chave: str
    municipio_ibge: str  # município de descarga
    municipio: str
    uf: str
    valor: Decimal
    cep: str = ""


@dataclass(frozen=True)
class Proprietario:
    """Dono (ou quem tem a posse) do veículo, quando não é a empresa que emite. O leiaute exige o RNTRC."""
    documento: str  # CNPJ ou CPF
    nome: str
    rntrc: str
    uf: str = ""
    ie: str = ""


@dataclass
class Manifesto:
    cnpj: str
    razao: str
    ie: str
    endereco: nfe.Endereco
    fantasia: str = ""
    serie: int = 1
    numero: int = 1
    codigo: str = "00000001"
    producao: bool = False
    emitido_em: dt.datetime | None = None
    documentos: list[Documento] = field(default_factory=list)
    peso_kg: Decimal = Decimal(0)
    produto: str = ""
    percurso: list[str] | None = None
    placa: str = ""
    renavam: str = ""
    tara_kg: int = 0
    capacidade_kg: int = 0
    tipo_rodado: str = "05"
    tipo_carroceria: str = "02"
    uf_veiculo: str = ""
    proprietario: "Proprietario | None" = None  # só quando o veículo não é da empresa que emite
    condutor_nome: str = ""
    condutor_cpf: str = ""
    informacoes: str = ""
    carregamento: nfe.Endereco | None = None  # de onde a carga sai, quando não é o endereço da empresa


def _data(q: dt.datetime) -> str:
    return q.astimezone(nfe.BRASILIA).replace(microsecond=0).isoformat()


def montar(m: Manifesto) -> tuple[str, str]:
    """(chave, <MDFe> canônico sem assinatura)."""
    if not m.documentos:
        raise MdfeInvalido("informe ao menos uma NF-e")
    if len({d.chave for d in m.documentos}) != len(m.documentos):
        raise MdfeInvalido("a mesma NF-e aparece duas vezes")
    for d in m.documentos:
        if not re.fullmatch(r"\d{44}", d.chave) or d.chave[20:22] != "55":
            raise MdfeInvalido("cada documento precisa ser a chave (44 dígitos) de uma NF-e modelo 55")
        if not re.fullmatch(r"\d{7}", d.municipio_ibge) or not d.municipio or d.uf not in CUF:
            raise MdfeInvalido("falta o município de descarga de uma das notas")
    ufs = {d.uf for d in m.documentos}
    if len(ufs) != 1:
        raise MdfeInvalido(f"um MDF-e só vai para um estado: separe as notas ({', '.join(sorted(ufs))})")
    saida = m.carregamento or m.endereco
    if not re.fullmatch(r"\d{7}", saida.municipio_ibge) or not saida.municipio or saida.uf not in CUF:
        raise MdfeInvalido("informe o município de onde a carga sai")
    origem, destino = saida.uf, ufs.pop()
    placa = re.sub(r"[^A-Z0-9]", "", m.placa.upper())
    if not re.fullmatch(r"[A-Z]{3}\d[A-Z0-9]\d{2}", placa):
        raise MdfeInvalido("placa inválida (ex.: ABC1D23)")
    cpf = _dig(m.condutor_cpf)
    if not nfe.cpf_valido(cpf) or len(_texto(m.condutor_nome, 60)) < 2:
        raise MdfeInvalido("informe o nome e um CPF válido do motorista")
    if not 0 < m.tara_kg <= 999_999 or not 0 <= m.capacidade_kg <= 999_999:
        raise MdfeInvalido("informe a tara do veículo em kg (está no documento do veículo)")
    if m.peso_kg <= 0:
        raise MdfeInvalido("informe o peso total da carga em kg")
    if m.tipo_rodado not in TIPOS_RODADO or m.tipo_carroceria not in TIPOS_CARROCERIA:
        raise MdfeInvalido("tipo de veículo ou de carroceria inválido")
    uf_veiculo = (m.uf_veiculo or m.endereco.uf).upper()
    if uf_veiculo not in CUF:
        raise MdfeInvalido("UF da placa inválida")
    renavam = _dig(m.renavam)
    if renavam and not 9 <= len(renavam) <= 11:
        raise MdfeInvalido("RENAVAM tem de 9 a 11 dígitos")
    meio = [u.upper() for u in m.percurso] if m.percurso is not None else percurso(origem, destino)
    if any(u not in CUF or u in (origem, destino) for u in meio):
        raise MdfeInvalido("percurso: só os estados do meio do caminho, sem a origem e o destino")
    cnpj, quando = _dig(m.cnpj), m.emitido_em or dt.datetime.now(dt.timezone.utc)
    cuf = CUF[m.endereco.uf]  # a chave é sempre da UF do emitente, mesmo saindo de outro estado
    chave = chave_acesso(cuf, quando.astimezone(nfe.BRASILIA), cnpj, m.serie, m.numero, m.codigo)
    end = m.endereco

    ide = [_el("cUF", cuf), _el("tpAmb", "1" if m.producao else "2"), _el("tpEmit", "2"), _el("mod", "58"),
           _el("serie", str(m.serie)), _el("nMDF", str(m.numero)), _el("cMDF", m.codigo), _el("cDV", chave[-1]),
           _el("modal", "1"), _el("dhEmi", _data(quando)), _el("tpEmis", "1"), _el("procEmi", "0"),
           _el("verProc", VER_PROC), _el("UFIni", origem), _el("UFFim", destino),
           _el("infMunCarrega", [_el("cMunCarrega", saida.municipio_ibge), _el("xMunCarrega", _texto(saida.municipio, 60))])]
    ide += [_el("infPercurso", [_el("UFPer", u)]) for u in meio]
    emit = [_el("CNPJ", cnpj), _el("IE", _dig(m.ie)), _el("xNome", _texto(m.razao, 60)),
            _opt("xFant", _texto(m.fantasia, 60)),
            _el("enderEmit", [_el("xLgr", _texto(end.logradouro, 60)), _el("nro", _texto(end.numero, 60)),
                              _el("xBairro", _texto(end.bairro, 60)), _el("cMun", end.municipio_ibge),
                              _el("xMun", _texto(end.municipio, 60)), _el("CEP", _dig(end.cep)), _el("UF", end.uf)])]
    dono = ""
    if m.proprietario:
        p = m.proprietario
        doc, rntrc = _dig(p.documento), _dig(p.rntrc)
        if len(doc) not in (11, 14) or len(_texto(p.nome, 60)) < 2:
            raise MdfeInvalido("informe o CNPJ ou CPF e o nome do dono do veículo")
        if len(rntrc) not in (8, 9):
            raise MdfeInvalido("veículo em nome de terceiro exige o RNTRC (ANTT) do dono, com 8 números")
        uf_dono = (p.uf or m.endereco.uf).upper()
        if uf_dono not in CUF:
            raise MdfeInvalido("UF do dono do veículo inválida")
        ie = _dig(p.ie)
        dono = "<prop>" + "".join([
            _el("CNPJ" if len(doc) == 14 else "CPF", doc), _el("RNTRC", rntrc[-8:]), _el("xNome", _texto(p.nome, 60)),
            (_el("IE", ie) + _el("UF", uf_dono)) if ie else "", _el("tpProp", "2")]) + "</prop>"
    veiculo = [_el("placa", placa), _opt("RENAVAM", renavam), _el("tara", str(m.tara_kg)),
               _opt("capKG", str(m.capacidade_kg) if m.capacidade_kg else ""), dono,
               _el("condutor", [_el("xNome", _texto(m.condutor_nome, 60)), _el("CPF", cpf)]),
               _el("tpRod", m.tipo_rodado), _el("tpCar", m.tipo_carroceria), _el("UF", uf_veiculo)]
    modal = f'<infModal versaoModal="3.00"><rodo><veicTracao>{"".join(veiculo)}</veicTracao></rodo></infModal>'
    cidades: dict[str, list[Documento]] = {}
    for d in m.documentos:
        cidades.setdefault(d.municipio_ibge, []).append(d)
    descargas = [_el("infMunDescarga", [_el("cMunDescarga", ibge), _el("xMunDescarga", _texto(ds[0].municipio, 60))]
                     + [_el("infNFe", [_el("chNFe", d.chave)]) for d in ds]) for ibge, ds in cidades.items()]
    prod = [_el("tpCarga", "05"), _el("xProd", _texto(m.produto or "Mercadorias", 120))]
    unico = m.documentos[0]
    if len(m.documentos) == 1 and len(_dig(unico.cep)) == 8 and len(_dig(saida.cep)) == 8:  # carga de um só documento
        prod.append(_el("infLotacao", [_el("infLocalCarrega", [_el("CEP", _dig(saida.cep))]),
                                       _el("infLocalDescarrega", [_el("CEP", _dig(unico.cep))])]))
    total = sum((d.valor for d in m.documentos), Decimal(0))
    tot = [_el("qNFe", str(len(m.documentos))), _el("vCarga", f"{total:.2f}"), _el("cUnid", "01"),
           _el("qCarga", f"{m.peso_kg:.4f}")]
    info = _texto(m.informacoes, 2000)
    inf = [_el("ide", ide), _el("emit", emit), modal, _el("infDoc", descargas), _el("prodPred", prod), _el("tot", tot),
           _el("infAdic", [_el("infCpl", info)]) if info else ""]
    qr = f"{QRCODE}?chMDFe={chave}&amp;tpAmb={'1' if m.producao else '2'}"
    xml = (f'<MDFe xmlns="{NS}"><infMDFe Id="MDFe{chave}" versao="{VER}">{"".join(inf)}</infMDFe>'
           f"<infMDFeSupl><qrCodMDFe>{qr}</qrCodMDFe></infMDFeSupl></MDFe>")
    return chave, xml


def assinar(xml: str, chave_privada, certificado) -> str:
    return dps.assinar(xml, chave_privada, certificado, ns=NS, sha1=True)


def montar_evento(chave: str, cnpj: str, tipo: str, producao: bool, quando: dt.datetime, protocolo: str, *,
                  justificativa: str = "", uf: str = "", municipio_ibge: str = "") -> str:
    if not re.fullmatch(r"\d{15}", protocolo):
        raise MdfeInvalido("protocolo de autorização ausente")
    if tipo == CANCELAMENTO:
        texto = _texto(justificativa, 255)
        if len(texto) < 15:
            raise MdfeInvalido("a justificativa do cancelamento precisa ter de 15 a 255 caracteres")
        det = (f'<evCancMDFe><descEvento>Cancelamento</descEvento><nProt>{protocolo}</nProt>'
               f'{_el("xJust", texto)}</evCancMDFe>')
    elif tipo == ENCERRAMENTO:
        if uf not in CUF or not re.fullmatch(r"\d{7}", municipio_ibge):
            raise MdfeInvalido("informe o município onde a viagem terminou")
        det = (f'<evEncMDFe><descEvento>Encerramento</descEvento><nProt>{protocolo}</nProt>'
               f'<dtEnc>{quando.astimezone(nfe.BRASILIA):%Y-%m-%d}</dtEnc><cUF>{CUF[uf]}</cUF>'
               f'<cMun>{municipio_ibge}</cMun></evEncMDFe>')
    else:
        raise MdfeInvalido("evento não suportado")
    inf = [_el("cOrgao", chave[:2]), _el("tpAmb", "1" if producao else "2"), _el("CNPJ", _dig(cnpj)),
           _el("chMDFe", chave), _el("dhEvento", _data(quando)), _el("tpEvento", tipo), _el("nSeqEvento", "1"),
           f'<detEvento versaoEvento="{VER}">{det}</detEvento>']
    return (f'<eventoMDFe xmlns="{NS}" versao="{VER}"><infEvento Id="ID{tipo}{chave}01">{"".join(inf)}</infEvento>'
            f"</eventoMDFe>")


# ------------------------------------------------------------------------------------------------- SEFAZ

@dataclass
class Retorno:
    alcancou: bool
    cstat: str = ""
    motivo: str = ""
    protocolo: str = ""
    xml: str = ""  # protMDFe ou retEventoMDFe, para guardar junto


def _t(el: ET.Element | None, tag: str) -> str:
    a = el.find(f".//{{{NS}}}{tag}") if el is not None else None
    return (a.text or "") if a is not None else ""


def _xml(el: ET.Element) -> str:
    ET.register_namespace("", NS)
    return ET.tostring(el, encoding="unicode", short_empty_elements=False)


class Sefaz:
    def __init__(self, *, uf: str, producao: bool, pfx: bytes, senha: str, timeout: float = 60.0, transporte=None):
        self.cuf, self.producao, self.timeout = CUF[uf], producao, timeout
        self._pfx, self._senha = pfx, senha
        self._transporte = transporte or self._post

    def _post(self, endereco: str, corpo: bytes, cabecalhos: dict) -> bytes | None:
        u = urllib.parse.urlsplit(endereco)
        conn = http.client.HTTPSConnection(u.hostname, 443, timeout=self.timeout,
                                           context=nfe.contexto(self._pfx, self._senha))
        try:
            conn.request("POST", u.path, body=corpo, headers=cabecalhos)
            return conn.getresponse().read()
        except (OSError, http.client.HTTPException):
            return None
        finally:
            conn.close()

    def _chamar(self, servico: str, dados: str, raiz: str) -> ET.Element | None:
        nome, metodo = SERVICOS[servico]
        ns = f"{NS}/wsdl/{nome}"
        host = "mdfe.svrs.rs.gov.br" if self.producao else "mdfe-homologacao.svrs.rs.gov.br"
        envelope = (f'<?xml version="1.0" encoding="utf-8"?><soap12:Envelope xmlns:soap12="{nfe.SOAP12}">'
                    f'<soap12:Header><mdfeCabecMsg xmlns="{ns}"><cUF>{self.cuf}</cUF><versaoDados>{VER}</versaoDados>'
                    f'</mdfeCabecMsg></soap12:Header><soap12:Body><mdfeDadosMsg xmlns="{ns}">{dados}</mdfeDadosMsg>'
                    f"</soap12:Body></soap12:Envelope>").encode()
        cab = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{ns}/{metodo}"'}
        resposta = self._transporte(f"https://{host}/ws/{nome}/{nome}.asmx", envelope, cab)
        if resposta is None:
            return None
        try:
            return next((el for el in ET.fromstring(resposta).iter() if el.tag == f"{{{NS}}}{raiz}"), None)
        except ET.ParseError:
            return None

    def autorizar(self, assinado: str) -> Retorno:
        dados = base64.b64encode(gzip.compress(assinado.encode())).decode()
        ret = self._chamar("recepcao", dados, "retMDFe")
        if ret is None:
            return Retorno(False)
        prot = ret.find(f"{{{NS}}}protMDFe")
        if prot is None:
            return Retorno(True, _t(ret, "cStat"), _t(ret, "xMotivo"))
        return Retorno(True, _t(prot, "cStat"), _t(prot, "xMotivo"), _t(prot, "nProt"), _xml(prot))

    def consultar(self, chave: str) -> Retorno:
        """cstat: 100 autorizado, 101 cancelado, 132 encerrado, 217 não consta."""
        ret = self._chamar("consulta", f'<consSitMDFe xmlns="{NS}" versao="{VER}"><tpAmb>{"1" if self.producao else "2"}'
                           f"</tpAmb><xServ>CONSULTAR</xServ><chMDFe>{chave}</chMDFe></consSitMDFe>", "retConsSitMDFe")
        if ret is None:
            return Retorno(False)
        prot = ret.find(f"{{{NS}}}protMDFe")
        return Retorno(True, ret.findtext(f"{{{NS}}}cStat") or "", ret.findtext(f"{{{NS}}}xMotivo") or "",
                       _t(prot, "nProt"), _xml(prot) if prot is not None else "")

    def evento(self, assinado: str) -> Retorno:
        ret = self._chamar("evento", assinado, "retEventoMDFe")
        if ret is None:
            return Retorno(False)
        return Retorno(True, _t(ret, "cStat"), _t(ret, "xMotivo"), _t(ret, "nProt"), _xml(ret))


def mdfe_proc(assinado: str, prot_xml: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><mdfeProc xmlns="{NS}" versao="{VER}">{assinado}{prot_xml}</mdfeProc>'
