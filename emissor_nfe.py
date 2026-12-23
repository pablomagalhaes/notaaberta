"""NF-e de produto por empresa: cadastro fiscal (IE, endereço, série), numeração, emissão e as salvaguardas contra nota
dupla ou número queimado. A NF-e em si (XML, assinatura, SEFAZ da UF) é o `nfe.py`.

Salvaguardas (as mesmas da NFS-e, no vocabulário da NF-e):
  - `ref` de quem chama: o mesmo ref devolve a mesma nota, nunca uma segunda;
  - a chave e o XML assinado ficam gravados ANTES do envio; sem resposta da SEFAZ a nota fica DESCONHECIDA e a próxima
    chamada consulta a chave: autorizada vira emitida, "não consta" (217) reenvia o MESMO XML, nunca um número novo;
  - número já usado por outra nota do CNPJ (539, ex.: a série do Bling) pula para o seguinte, no máximo 5 vezes;
  - denegada (110, 301, 302) gasta o número e não reenvia; recusada devolve o número se ele foi o último reservado e
    devolve a cota do mês.

Eventos (cancelamento 110111 e carta de correção 110110), com as mesmas salvaguardas:
  - o evento assinado fica gravado ANTES do envio; sem resposta, a próxima chamada consulta a nota (cancelamento) ou
    reenvia o MESMO evento (CC-e), e "duplicidade de evento" (573) vale como já registrado;
  - cancelar nota já cancelada devolve a nota, sem ir à SEFAZ; o prazo (24 h na regra geral) é a SEFAZ que decide;
  - a CC-e é cumulativa: cada nova carta (sequência 1 a 20) substitui a anterior e precisa trazer todas as correções.

Inutilização (números que nunca viraram nota: recusas no meio da série, falhas, saltos de outro sistema):
  - recusa faixa com número de nota emitida, denegada, pendente ou sem resposta; o número de nota recusada pode;
  - faixa além do último número usado empurra a numeração para depois dela;
  - nota recusada cujo número foi inutilizado ganha número novo quando é reenviada.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import secrets
from decimal import Decimal

from cryptography.hazmat.primitives.serialization import pkcs12

import nfe
from contas import Contas, Erro, _agora, mes_atual

ESQUEMA = """
create table if not exists nfe_cadastro (
  empresa_id text primary key references empresas(id) on delete cascade, dados text not null, atualizada text not null);
create table if not exists nfe_numeracao (
  empresa_id text not null references empresas(id) on delete cascade, producao integer not null, serie integer not null,
  ultimo integer not null, primary key (empresa_id, producao, serie));
create table if not exists nfe_notas (
  id text primary key, empresa_id text not null references empresas(id) on delete cascade, ref text not null,
  status text not null, pedido text not null, producao integer not null, serie integer not null, numero integer not null,
  chave text not null default '', xml_assinado text not null default '', xml text not null default '',
  protocolo text not null default '', erros text not null default '[]', mes text not null, criada text not null,
  atualizada text not null, unique (empresa_id, ref));
create table if not exists nfe_eventos (
  id text primary key, nota_id text not null references nfe_notas(id) on delete cascade, tipo text not null,
  sequencia integer not null, status text not null, texto text not null, xml_assinado text not null default '',
  xml text not null default '', protocolo text not null default '', registrado_em text not null default '',
  erros text not null default '[]', criado text not null, atualizado text not null, unique (nota_id, tipo, sequencia));
create table if not exists nfe_inutilizacoes (
  id text primary key, empresa_id text not null references empresas(id) on delete cascade, producao integer not null,
  serie integer not null, inicio integer not null, fim integer not null, status text not null, justificativa text not null,
  xml_assinado text not null default '', xml text not null default '', protocolo text not null default '',
  registrado_em text not null default '', erros text not null default '[]', criada text not null, atualizada text not null);
"""
CADASTRO = ("ie", "fantasia", "logradouro", "numero", "complemento", "bairro", "cep", "municipio", "uf", "telefone",
            "serie_teste", "serie_producao")
NAO_CONSTA = "217"
DUPLICIDADE_OUTRA = "539"  # número já usado por outra NF-e do CNPJ (chave diferente)
DUPLICIDADE_MESMA = "204"  # esta mesma nota já foi autorizada
DENEGADAS = {"110", "301", "302", "303"}
MAX_PULOS = 5
DUPLICIDADE_EVENTO = "573"
NOME_EVENTO = {nfe.CANCELAMENTO: "cancelamento", nfe.CARTA_CORRECAO: "carta_correcao"}
DICAS_EVENTO = {
    "501": "Passou o prazo de cancelamento (24 horas na regra geral). Fale com o contador: pode ser preciso emitir uma "
           "nota de entrada (devolução) em vez de cancelar.",
    "580": "Já existe evento de cancelamento para esta nota.",
    "594": "Esta nota já tem 20 cartas de correção, o limite da SEFAZ.",
    "577": "A data do evento ficou à frente do relógio da SEFAZ. Tente de novo em um minuto.",
    "578": "A data do evento ficou antes da autorização da nota. Tente de novo em um minuto.",
}
ATRASO_RELOGIO = dt.timedelta(seconds=60)


def _dig(t) -> str:
    return re.sub(r"\D", "", str(t or ""))


_TABELAS_DO_MODELO = re.compile(r"\bnfe_(notas|numeracao|eventos|inutilizacoes)\b")


class _BdDoModelo:
    """O mesmo banco, com as tabelas do modelo: a NFC-e (65) usa nfce_notas, nfce_numeracao, nfce_eventos e
    nfce_inutilizacoes com exatamente a lógica da NF-e (numeração própria por modelo, como a SEFAZ). nfe_cadastro e as
    demais tabelas da conta são as mesmas."""

    def __init__(self, bd, prefixo: str):
        self._bd, self._prefixo = bd, prefixo

    def _sql(self, sql: str) -> str:
        return sql if self._prefixo == "nfe" else _TABELAS_DO_MODELO.sub(rf"{self._prefixo}_\1", sql)

    def execute(self, sql: str, *args):
        return self._bd.execute(self._sql(sql), *args)

    def executescript(self, sql: str):
        return self._bd.executescript(self._sql(sql))


# O que a SEFAZ exige do emitente além do certificado (o resto do cadastro é opcional).
CAMPOS_OBRIGATORIOS = ("ie", "cep", "logradouro", "numero", "bairro", "municipio")


class EmissorNfe:
    MODELO = "55"
    PREFIXO = "nfe"  # tabelas e eventos do webhook (nfe.emitida...)

    def __init__(self, contas: Contas, *, producao: bool, fabrica_sefaz=nfe.Sefaz, agora=None):
        # `producao` = o servidor PERMITE nota com valor fiscal; cada pedido escolhe (`ambiente`, padrão "teste").
        self.c, self.producao, self.fabrica_sefaz = contas, producao, fabrica_sefaz
        self.agora = agora or (lambda: dt.datetime.now(dt.timezone.utc))
        self.bd = _BdDoModelo(contas.bd, self.PREFIXO)
        self.bd.executescript(ESQUEMA)

    # ------------------------------------------------------------------ cadastro fiscal

    def cadastro(self, usuario_id: str, empresa_id: str) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        linha = self.bd.execute("select dados from nfe_cadastro where empresa_id = ?", (empresa_id,)).fetchone()
        dados = json.loads(linha[0]) if linha else {}
        uf = nfe.UF_DO_CUF.get(str(emp["municipio_ibge"])[:2], "")
        return {"empresa_id": empresa_id, "regime": emp["regime"], "municipio_ibge": str(emp["municipio_ibge"]), "uf": uf,
                "pronto": bool(dados.get("ie")) and emp["regime"] in nfe.CRT,
                "proximo_teste": self._ultimo(empresa_id, False, int(dados.get("serie_teste") or 1)) + 1,
                "proximo_producao": self._ultimo(empresa_id, True, int(dados.get("serie_producao") or 1)) + 1,
                **{k: dados.get(k, "") for k in CADASTRO}}

    def _conferir_cadastro(self, cad: dict, producao: bool, empresa_id: str) -> None:
        """Gancho: a NFC-e confere o CSC do ambiente. A NF-e não pede mais nada além do cadastro pronto."""

    def salvar_cadastro(self, usuario_id: str, empresa_id: str, d: dict) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        uf = nfe.UF_DO_CUF.get(str(emp["municipio_ibge"])[:2], "")
        dados = {k: str(d.get(k) or "").strip() for k in CADASTRO}
        dados["uf"] = uf  # a UF sai do município cadastrado: não se escolhe outra
        if not re.fullmatch(r"\d{2,14}", _dig(dados["ie"])):
            raise Erro(422, "ie_invalida", "inscrição estadual: só números (de 2 a 14)")
        for serie in ("serie_teste", "serie_producao"):
            dados[serie] = dados[serie] or "1"
            if not re.fullmatch(r"\d{1,3}", dados[serie]):
                raise Erro(422, "serie_invalida", "série da NF-e é de 0 a 999")
        end = self._endereco_emitente(emp, dados)
        try:
            end.validar("endereço da empresa")
        except nfe.NfeInvalida as e:
            raise Erro(422, "endereco_invalido", str(e)) from None
        with self.c.trava:
            self.bd.execute("insert into nfe_cadastro values (?, ?, ?) on conflict(empresa_id) do update set "
                              "dados = excluded.dados, atualizada = excluded.atualizada",
                              (empresa_id, json.dumps(dados, ensure_ascii=False), _agora()))
        # Quem já emite em outro sistema continua a numeração de lá: "próximo número" vale só para subir, nunca descer
        # (descer reusaria número que a SEFAZ já conhece e daria 539 em toda nota).
        for producao, chave in ((False, "proximo_teste"), (True, "proximo_producao")):
            if d.get(chave):
                self._definir_proximo(empresa_id, producao, int(dados["serie_producao" if producao else "serie_teste"]),
                                      d.get(chave))
        return self.cadastro(usuario_id, empresa_id)

    def _definir_proximo(self, empresa_id: str, producao: bool, serie: int, proximo) -> None:
        try:
            n = int(str(proximo))
        except ValueError:
            raise Erro(422, "numero_invalido", "próximo número é inteiro") from None
        if not (1 <= n <= 999_999_999):
            raise Erro(422, "numero_invalido", "próximo número de 1 a 999.999.999")
        atual = self._ultimo(empresa_id, producao, serie)
        if n - 1 < atual:
            raise Erro(409, "numero_para_tras", f"a série {serie} já está no número {atual}; o próximo só pode subir")
        with self.c.trava:
            self.bd.execute("insert into nfe_numeracao values (?, ?, ?, ?) on conflict(empresa_id, producao, serie) "
                              "do update set ultimo = excluded.ultimo", (empresa_id, int(producao), serie, n - 1))

    def _ultimo(self, empresa_id: str, producao: bool, serie: int) -> int:
        linha = self.bd.execute("select ultimo from nfe_numeracao where empresa_id = ? and producao = ? and serie = ?",
                                  (empresa_id, int(producao), serie)).fetchone()
        return linha[0] if linha else 0

    def _reservar(self, empresa_id: str, producao: bool, serie: int) -> int:
        with self.c.trava:
            self.bd.execute("insert or ignore into nfe_numeracao values (?, ?, ?, 0)", (empresa_id, int(producao), serie))
            self.bd.execute("update nfe_numeracao set ultimo = ultimo + 1 where empresa_id = ? and producao = ? and serie = ?",
                              (empresa_id, int(producao), serie))
            return self.bd.execute("select ultimo from nfe_numeracao where empresa_id = ? and producao = ? and serie = ?",
                                     (empresa_id, int(producao), serie)).fetchone()[0]

    def _devolver_numero(self, empresa_id: str, producao: bool, serie: int, numero: int) -> None:
        """Número de nota recusada volta só se foi o último reservado: no meio, devolver daria o mesmo número a duas."""
        with self.c.trava:
            self.bd.execute("update nfe_numeracao set ultimo = ultimo - 1 where empresa_id = ? and producao = ? "
                              "and serie = ? and ultimo = ?", (empresa_id, int(producao), serie, numero))

    @staticmethod
    def _endereco_emitente(emp: dict, d: dict) -> nfe.Endereco:
        return nfe.Endereco(logradouro=d.get("logradouro", ""), numero=d.get("numero", ""), bairro=d.get("bairro", ""),
                            municipio_ibge=str(emp["municipio_ibge"]), municipio=d.get("municipio", ""),
                            uf=nfe.UF_DO_CUF.get(str(emp["municipio_ibge"])[:2], ""), cep=d.get("cep", ""),
                            complemento=d.get("complemento", ""), telefone=d.get("telefone", ""))

    # ------------------------------------------------------------------ notas

    def nota_por_id(self, nota_id: str) -> dict:
        n = dict(self.bd.execute("select * from nfe_notas where id = ?", (nota_id,)).fetchone())
        n["pedido"], n["erros"] = json.loads(n["pedido"]), json.loads(n["erros"])
        return n

    def _salvar(self, nota_id: str, **campos) -> dict:
        antes = self.bd.execute("select status, empresa_id from nfe_notas where id = ?", (nota_id,)).fetchone()
        campos["atualizada"] = _agora()
        if "erros" in campos:
            campos["erros"] = json.dumps(campos["erros"], ensure_ascii=False)
        with self.c.trava:
            self.bd.execute(f"update nfe_notas set {', '.join(f'{k} = ?' for k in campos)} where id = ?",
                              (*campos.values(), nota_id))
        nota = self.nota_por_id(nota_id)
        novo = campos.get("status")
        if antes and novo in ('emitida', 'recusada', 'denegada', 'cancelada') and novo != antes["status"]:
            self._avisar(antes["empresa_id"], f"{self.PREFIXO}.{novo}", nota)
        return nota

    def _avisar(self, empresa_id: str, evento: str, nota: dict, extra: dict | None = None) -> None:
        """Webhook do dono da empresa. Falha no aviso nunca derruba a emissão."""
        try:
            dono = self.c.dono_da_empresa(empresa_id)
            if dono:
                self.c.notificar(dono, evento, {"empresa_id": empresa_id, "nota": self.publica(nota), **(extra or {})})
        except Exception as e:  # noqa: BLE001
            print(f"aviso de {evento} falhou: {type(e).__name__}: {e}", flush=True)

    def publica(self, n: dict) -> dict:
        p = n["pedido"]
        eventos = [{"id": r[0], "tipo": NOME_EVENTO[r[1]], "sequencia": r[2], "tem_xml": bool(r[3])} for r in self.bd.execute(
            "select id, tipo, sequencia, xml != '' from nfe_eventos where nota_id = ? and status = 'registrado' "
            "order by tipo desc, sequencia", (n["id"],))]
        cce = sum(1 for e in eventos if e["tipo"] == "carta_correcao")
        return {k: n[k] for k in ("id", "ref", "status", "serie", "numero", "chave", "protocolo", "erros", "criada")} | {
            "producao": bool(n["producao"]), "valor": p.get("total"), "destinatario": p["destinatario"].get("nome", ""),
            "pedido": p, "cartas_correcao": cce, "eventos": eventos}

    def notas(self, usuario_id: str, empresa_id: str, limite: int = 50) -> list[dict]:
        self.c.empresa(usuario_id, empresa_id)
        ids = self.bd.execute("select id from nfe_notas where empresa_id = ? order by criada desc limit ?",
                                (empresa_id, limite)).fetchall()
        return [self.publica(self.nota_por_id(i[0])) for i in ids]

    def xml(self, usuario_id: str, empresa_id: str, nota_id: str) -> tuple[str, str]:
        self.c.empresa(usuario_id, empresa_id)
        linha = self.bd.execute("select id from nfe_notas where id = ? and empresa_id = ?", (nota_id, empresa_id)).fetchone()
        n = self.nota_por_id(linha[0]) if linha else None
        if not n or not n["xml"]:
            raise Erro(404, "xml_indisponivel", "o XML existe só para nota autorizada")
        return n["chave"], n["xml"]

    # ------------------------------------------------------------------ emitir

    def emitir(self, usuario_id: str, empresa_id: str, pedido: dict, *, limite_mes: int | None, mestra: bytes) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        ref = str(pedido.get("ref") or secrets.token_urlsafe(12))
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", ref):
            raise Erro(422, "ref_invalido", "ref aceita letras, números e _ . : - (até 64)")
        linha = self.bd.execute("select id from nfe_notas where empresa_id = ? and ref = ?", (empresa_id, ref)).fetchone()
        existente = self.nota_por_id(linha[0]) if linha else None
        if existente and existente["status"] in ("emitida", "denegada"):
            return self.publica(existente)
        cad = self._cadastro_emissao(usuario_id, empresa_id, mestra)
        if emp["regime"] not in nfe.CRT:
            raise Erro(422, "regime_sem_nfe", "regime da empresa sem NF-e por aqui")
        if not cad["pronto"]:
            faltando = [k for k in CAMPOS_OBRIGATORIOS if not str(cad.get(k) or "").strip()] or ["ie"]
            raise Erro(409, "cadastro_nfe_incompleto",
                       f"complete o cadastro da empresa antes da primeira nota: falta {', '.join(faltando)}",
                       {"faltando": faltando,
                        "completar": {"metodo": "PUT", "rota": f"/conta/empresas/{empresa_id}/nfe/cadastro"}})
        p = self._validar(pedido)
        self._conferir_cadastro(cad, p["producao"], empresa_id)
        if emp["regime"] == "normal":  # tributação do item conferida antes de gastar número e cota
            try:
                for n, i in enumerate(p["itens"], 1):
                    nfe._validar_normal(n, self._item(i))
            except nfe.NfeInvalida as e:
                raise Erro(422, "tributacao_invalida", str(e)) from None
        if p["producao"] and not self.producao:
            raise Erro(403, "producao_desligada", "este servidor só emite nota de teste (sem valor fiscal)")
        if existente and bool(existente["producao"]) != p["producao"]:
            raise Erro(409, "ref_em_outro_ambiente", "este ref já foi usado no outro ambiente; use um ref novo")
        pfx, senha = self.c.abrir_certificado(usuario_id, empresa_id, mestra)
        sefaz = self.fabrica_sefaz(uf=cad["uf"], producao=p["producao"], pfx=pfx, senha=senha)
        chave_priv, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode())
        if existente and existente["status"] == "desconhecida":
            return self.publica(self._retomar(sefaz, emp, cad, existente, chave_priv, cert))
        serie = int(cad["serie_producao" if p["producao"] else "serie_teste"])
        if existente:  # recusada ou pendente: tenta de novo com o pedido novo, no mesmo número se ele ainda for dela
            self.c.consumir_nota(empresa_id, limite_mes)
            nota = self._salvar(existente["id"], pedido=json.dumps(p, ensure_ascii=False), mes=mes_atual(), status="pendente")
            if (nota["serie"] != serie or self._ultimo(empresa_id, p["producao"], serie) < nota["numero"]
                    or self._inutilizado(empresa_id, p["producao"], serie, nota["numero"])):
                nota = self._salvar(nota["id"], serie=serie, numero=self._reservar(empresa_id, p["producao"], serie))
        else:
            self.c.consumir_nota(empresa_id, limite_mes)
            nota_id = f"nfe_{secrets.token_urlsafe(12)}"
            numero = self._reservar(empresa_id, p["producao"], serie)
            with self.c.trava:
                self.bd.execute("insert into nfe_notas (id, empresa_id, ref, status, pedido, producao, serie, numero, mes, "
                                  "criada, atualizada) values (?, ?, ?, 'pendente', ?, ?, ?, ?, ?, ?, ?)",
                                  (nota_id, empresa_id, ref, json.dumps(p, ensure_ascii=False), int(p["producao"]), serie,
                                   numero, mes_atual(), _agora(), _agora()))
            nota = self.nota_por_id(nota_id)
        return self.publica(self._enviar(sefaz, emp, cad, nota, chave_priv, cert))

    def _validar(self, p: dict) -> dict:
        ambiente = str(p.get("ambiente") or "teste")
        if ambiente not in ("teste", "producao"):
            raise Erro(422, "ambiente_invalido", 'ambiente é "teste" (sem valor fiscal) ou "producao" (valor fiscal)')
        dest = p.get("destinatario")
        itens = p.get("itens")
        if not isinstance(dest, dict) or not isinstance(itens, list) or not itens:
            raise Erro(422, "pedido_invalido", "a NF-e precisa de destinatario e de itens")
        try:
            venda_itens = [self._item(i) for i in itens]
            frete = nfe._dec(p.get("frete") or 0, "frete")
        except nfe.NfeInvalida as e:
            raise Erro(422, "nfe_invalida", str(e)) from None
        except (TypeError, AttributeError):
            raise Erro(422, "pedido_invalido", "cada item é um objeto com codigo, descricao, ncm, quantidade e valor_unitario") from None
        total = sum((i.total for i in venda_itens), Decimal(0)) + frete
        pags = p.get("pagamentos") or [{"forma": str(p.get("forma_pagamento") or "pix"), "valor": str(total)}]
        return {"producao": ambiente == "producao", "ambiente": ambiente, "itens": itens, "frete": str(frete),
                "total": f"{total:.2f}", "pagamentos": pags, "presencial": bool(p.get("presencial")),
                "consumidor_final": None if p.get("consumidor_final") is None else bool(p.get("consumidor_final")),
                "natureza": str(p.get("natureza") or "VENDA DE MERCADORIA"), "informacoes": str(p.get("informacoes") or ""),
                "destinatario": {k: str(dest.get(k) or "") for k in ("documento", "nome", "ie", "email", "cep", "logradouro",
                                                                      "numero", "complemento", "bairro", "municipio_ibge",
                                                                      "municipio", "uf")}}

    @staticmethod
    def _item(i: dict) -> nfe.Item:
        return nfe.Item(codigo=str(i.get("codigo") or ""), descricao=str(i.get("descricao") or ""), ncm=str(i.get("ncm") or ""),
                        quantidade=nfe._dec(i.get("quantidade") or 1, "quantidade"),
                        valor_unitario=nfe._dec(i.get("valor_unitario"), "valor_unitario"), unidade=str(i.get("unidade") or "UN"),
                        gtin=str(i.get("gtin") or ""), cfop=str(i.get("cfop") or ""), csosn=str(i.get("csosn") or "102"),
                        origem=str(i.get("origem") or "0"), cest=str(i.get("cest") or ""),
                        cst_icms=str(i.get("cst_icms") or ""), aliquota_icms=nfe._dec(i.get("aliquota_icms") or 0, "aliquota_icms"),
                        reducao_bc_icms=nfe._dec(i.get("reducao_bc_icms") or 0, "reducao_bc_icms"),
                        aliquota_fcp=nfe._dec(i.get("aliquota_fcp") or 0, "aliquota_fcp"),
                        cst_pis=str(i.get("cst_pis") or ""), aliquota_pis=nfe._dec(i.get("aliquota_pis") or 0, "aliquota_pis"),
                        cst_cofins=str(i.get("cst_cofins") or ""),
                        aliquota_cofins=nfe._dec(i.get("aliquota_cofins") or 0, "aliquota_cofins"))

    def _venda(self, emp: dict, cad: dict, nota: dict) -> nfe.Venda:
        p, d = nota["pedido"], nota["pedido"]["destinatario"]
        return nfe.Venda(
            emitente=nfe.Emitente(cnpj=emp["cnpj"], razao=emp["razao"], ie=cad["ie"], regime=emp["regime"],
                                  endereco=self._endereco_emitente(emp, cad), fantasia=cad.get("fantasia", "")),
            destinatario=nfe.Destinatario(documento=d["documento"], nome=d["nome"], ie=d["ie"], email=d["email"],
                                          endereco=nfe.Endereco(d["logradouro"], d["numero"], d["bairro"], d["municipio_ibge"],
                                                                d["municipio"], d["uf"].upper(), d["cep"], d["complemento"])),
            itens=[self._item(i) for i in p["itens"]],
            pagamentos=[nfe.Pagamento(str(x.get("forma") or ""), nfe._dec(x.get("valor"), "pagamento"),
                                      str(x.get("descricao") or "")) for x in p["pagamentos"]],
            serie=nota["serie"], numero=nota["numero"], producao=p["producao"],
            emitida_em=self.agora() - ATRASO_RELOGIO, frete=Decimal(p["frete"]), presencial=p["presencial"],
            consumidor_final=p.get("consumidor_final"),
            natureza=p["natureza"], informacoes=p["informacoes"], modelo=self.MODELO)

    def _cadastro_emissao(self, usuario_id: str, empresa_id: str, mestra: bytes) -> dict:
        """Cadastro usado ao emitir (a NFC-e acrescenta o CSC aberto do cofre, só em memória)."""
        return self.cadastro(usuario_id, empresa_id)

    def _completar(self, venda: nfe.Venda, cad: dict) -> nfe.Venda:
        """Gancho do modelo (a NFC-e põe o CSC do QR-Code aqui)."""
        return venda

    def _recusar(self, emp: dict, nota: dict, erros: list[dict]) -> dict:
        self.c.devolver_nota(emp["id"], nota["mes"])
        self._devolver_numero(emp["id"], bool(nota["producao"]), nota["serie"], nota["numero"])
        return self._salvar(nota["id"], status="recusada", erros=erros)

    def _enviar(self, sefaz, emp: dict, cad: dict, nota: dict, chave_priv, cert, pulos: int = 0) -> dict:
        try:
            chave, xml = nfe.montar(self._completar(self._venda(emp, cad, nota), cad))
        except nfe.NfeInvalida as e:
            return self._recusar(emp, nota, [{"codigo": "entrada", "mensagem": str(e)}])
        except (ValueError, KeyError) as e:
            return self._recusar(emp, nota, [{"codigo": "entrada", "mensagem": f"dado inválido: {e}"}])
        assinado = nfe.assinar(xml, chave_priv, cert)
        # Gravado antes de enviar: sem resposta, a retomada consulta ESTA chave e reenvia ESTE XML.
        nota = self._salvar(nota["id"], chave=chave, xml_assinado=assinado, status="desconhecida")
        r = sefaz.autorizar(assinado, lote=str(secrets.randbelow(10**15)))
        return self._resultado(sefaz, emp, cad, nota, r, chave_priv, cert, pulos)

    def _resultado(self, sefaz, emp, cad, nota, r: nfe.Retorno, chave_priv, cert, pulos: int) -> dict:
        if not r.alcancou:
            return nota
        if r.autorizada:
            return self._salvar(nota["id"], status="emitida", protocolo=r.protocolo, erros=[],
                                xml=nfe.nfe_proc(nota["xml_assinado"], r.prot_xml))
        if r.cstat in DENEGADAS:
            return self._salvar(nota["id"], status="denegada", erros=[{"codigo": r.cstat, "mensagem": r.motivo}])
        if r.cstat == DUPLICIDADE_MESMA:
            return self._retomar(sefaz, emp, cad, nota, chave_priv, cert)
        if r.cstat == DUPLICIDADE_OUTRA and pulos < MAX_PULOS:
            nota = self._salvar(nota["id"], numero=self._reservar(emp["id"], bool(nota["producao"]), nota["serie"]))
            return self._enviar(sefaz, emp, cad, nota, chave_priv, cert, pulos + 1)
        return self._recusar(emp, nota, [{"codigo": r.cstat or "sefaz", "mensagem": r.motivo or "recusada"}])

    def _retomar(self, sefaz, emp, cad, nota, chave_priv, cert) -> dict:
        """Nota sem resposta: pergunta pela chave antes de qualquer coisa."""
        q = sefaz.consultar(nota["chave"])
        if not q.alcancou:
            return nota
        if q.autorizada:
            return self._salvar(nota["id"], status="emitida", protocolo=q.protocolo, erros=[],
                                xml=nfe.nfe_proc(nota["xml_assinado"], q.prot_xml))
        if q.cstat == NAO_CONSTA:
            r = sefaz.autorizar(nota["xml_assinado"], lote=str(secrets.randbelow(10**15)))
            return self._resultado(sefaz, emp, cad, nota, r, chave_priv, cert, 0)
        return nota

    # ------------------------------------------------------------------ eventos: cancelamento e carta de correção

    def _evento_por_id(self, evento_id: str) -> dict:
        e = dict(self.bd.execute("select * from nfe_eventos where id = ?", (evento_id,)).fetchone())
        e["erros"] = json.loads(e["erros"])
        return e

    @staticmethod
    def evento_publico(e: dict) -> dict:
        return {"id": e["id"], "tipo": NOME_EVENTO[e["tipo"]], "codigo": e["tipo"], "sequencia": e["sequencia"],
                "status": e["status"], "texto": e["texto"], "protocolo": e["protocolo"],
                "registrado_em": e["registrado_em"], "erros": e["erros"], "criado": e["criado"], "tem_xml": bool(e["xml"])}

    def _salvar_evento(self, evento_id: str, **campos) -> dict:
        campos["atualizado"] = _agora()
        if "erros" in campos:
            campos["erros"] = json.dumps(campos["erros"], ensure_ascii=False)
        with self.c.trava:
            self.bd.execute(f"update nfe_eventos set {', '.join(f'{k} = ?' for k in campos)} where id = ?",
                              (*campos.values(), evento_id))
        return self._evento_por_id(evento_id)

    def _nota_da_empresa(self, usuario_id: str, empresa_id: str, nota_id: str) -> dict:
        self.c.empresa(usuario_id, empresa_id)
        linha = self.bd.execute("select id from nfe_notas where id = ? and empresa_id = ?", (nota_id, empresa_id)).fetchone()
        if not linha:
            raise Erro(404, "nota_nao_encontrada", "NF-e não encontrada nesta empresa")
        return self.nota_por_id(linha[0])

    def emitente_impressao(self, usuario_id: str, empresa_id: str) -> dict:
        """Cabeçalho do DACCE: nome, endereço e IE do cadastro da NF-e da empresa."""
        emp, cad = self.c.empresa(usuario_id, empresa_id), self.cadastro(usuario_id, empresa_id)
        rua = ", ".join(x for x in (cad.get("logradouro"), cad.get("numero")) if x)
        return {"nome": emp["razao"], "end": rua + (f" - {cad['complemento']}" if cad.get("complemento") else ""),
                "bairro": cad.get("bairro", ""), "cep": cad.get("cep", ""), "cidade": cad.get("municipio", ""),
                "uf": cad.get("uf", ""), "fone": cad.get("telefone", ""), "ie": cad.get("ie", "")}

    def eventos(self, usuario_id: str, empresa_id: str, nota_id: str) -> list[dict]:
        n = self._nota_da_empresa(usuario_id, empresa_id, nota_id)
        linhas = self.bd.execute("select id from nfe_eventos where nota_id = ? order by tipo, sequencia", (n["id"],))
        return [self.evento_publico(self._evento_por_id(x[0])) for x in linhas.fetchall()]

    def evento_xml(self, usuario_id: str, empresa_id: str, nota_id: str, evento_id: str) -> tuple[dict, dict, str]:
        n = self._nota_da_empresa(usuario_id, empresa_id, nota_id)
        linha = self.bd.execute("select id from nfe_eventos where id = ? and nota_id = ?", (evento_id, n["id"])).fetchone()
        e = self._evento_por_id(linha[0]) if linha else None
        if not e or not e["xml"]:
            raise Erro(404, "xml_indisponivel", "o XML existe só para evento registrado pela SEFAZ")
        return n, e, e["xml"]

    def _sefaz_da_nota(self, usuario_id: str, empresa_id: str, nota: dict, mestra: bytes):
        cad = self.cadastro(usuario_id, empresa_id)
        pfx, senha = self.c.abrir_certificado(usuario_id, empresa_id, mestra)
        sefaz = self.fabrica_sefaz(uf=cad["uf"], producao=bool(nota["producao"]), pfx=pfx, senha=senha)
        chave_priv, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode())
        return sefaz, chave_priv, cert

    def _registrar(self, nota: dict, ev: dict, r: nfe.RetornoEvento | None) -> dict:
        """Evento aceito: guarda o procEventoNFe e avisa. O cancelamento muda a nota; a CC-e só soma à nota."""
        xml = nfe.proc_evento(ev["xml_assinado"], r.ret_xml) if r and r.ret_xml else ""
        ev = self._salvar_evento(ev["id"], status="registrado", erros=[], protocolo=(r.protocolo if r else ""),
                                 registrado_em=(r.quando if r else ""), **({"xml": xml} if xml else {}))
        if ev["tipo"] == nfe.CANCELAMENTO:
            self._salvar(nota["id"], status="cancelada")  # o _salvar avisa nfe.cancelada
        else:
            self._avisar(nota["empresa_id"], "nfe.carta_correcao", self.nota_por_id(nota["id"]),
                         {"evento": self.evento_publico(ev)})
        return ev

    def _enviar_evento(self, sefaz, nota: dict, ev: dict, chave_priv, cert, *, novo: bool) -> dict:
        """Monta (se novo), assina, GRAVA e envia. Sem resposta, o evento fica desconhecido."""
        if novo:
            try:
                xml = nfe.montar_evento(nfe.Evento(
                    chave=nota["chave"], cnpj=self.bd.execute("select cnpj from empresas where id = ?",
                                                                (nota["empresa_id"],)).fetchone()[0],
                    tipo=ev["tipo"], producao=bool(nota["producao"]), quando=self.agora() - ATRASO_RELOGIO,
                    sequencia=ev["sequencia"], protocolo=nota["protocolo"], texto=ev["texto"]))
            except nfe.NfeInvalida as e:
                return self._salvar_evento(ev["id"], status="recusado", erros=[{"codigo": "entrada", "mensagem": str(e)}])
            ev = self._salvar_evento(ev["id"], xml_assinado=nfe.assinar(xml, chave_priv, cert), status="desconhecido",
                                     erros=[])
        r = sefaz.evento(ev["xml_assinado"], lote=str(secrets.randbelow(10**15)))
        if not r.alcancou:
            return ev
        if r.registrado:
            return self._registrar(nota, ev, r)
        if r.cstat == DUPLICIDADE_EVENTO or ev["tipo"] == nfe.CANCELAMENTO:
            # Já registrado antes (resposta perdida) ou cancelada por outro caminho: a consulta da nota decide.
            q = sefaz.consultar(nota["chave"])
            if q.alcancou and ev["tipo"] == nfe.CANCELAMENTO and q.cstat in nfe.CANCELADA:
                return self._registrar(nota, ev, None)
            if r.cstat == DUPLICIDADE_EVENTO and ev["tipo"] == nfe.CARTA_CORRECAO:
                return self._registrar(nota, ev, None)
        dica = DICAS_EVENTO.get(r.cstat, "")
        return self._salvar_evento(ev["id"], status="recusado", erros=[
            {"codigo": r.cstat or "sefaz", "mensagem": r.motivo or "evento recusado", **({"dica": dica} if dica else {})}])

    def _resposta_evento(self, nota_id: str, ev: dict) -> dict:
        return {"nota": self.publica(self.nota_por_id(nota_id)), "evento": self.evento_publico(ev)}

    def cancelar(self, usuario_id: str, empresa_id: str, nota_id: str, *, motivo: str, mestra: bytes) -> dict:
        nota = self._nota_da_empresa(usuario_id, empresa_id, nota_id)
        linha = self.bd.execute("select id from nfe_eventos where nota_id = ? and tipo = ? and sequencia = 1",
                                  (nota["id"], nfe.CANCELAMENTO)).fetchone()
        ev = self._evento_por_id(linha[0]) if linha else None
        if nota["status"] == "cancelada":
            return self._resposta_evento(nota["id"], ev) if ev else {"nota": self.publica(nota), "evento": None}
        if nota["status"] != "emitida" or not nota["protocolo"]:
            raise Erro(409, "nota_nao_cancelavel", "só NF-e autorizada pode ser cancelada")
        texto = nfe._texto(motivo, 255)
        if len(texto) < 15:
            raise Erro(422, "motivo_curto", "a justificativa do cancelamento precisa ter de 15 a 255 caracteres")
        sefaz, chave_priv, cert = self._sefaz_da_nota(usuario_id, empresa_id, nota, mestra)
        if ev and ev["status"] == "desconhecido":  # resposta perdida: pergunta à SEFAZ antes de mandar outro
            q = sefaz.consultar(nota["chave"])
            if q.alcancou and q.cstat in nfe.CANCELADA:
                return self._resposta_evento(nota["id"], self._registrar(nota, ev, None))
            if not q.alcancou:
                return self._resposta_evento(nota["id"], ev)
        if ev:
            ev = self._salvar_evento(ev["id"], texto=texto)
        else:
            ev_id = f"evt_{secrets.token_urlsafe(12)}"
            with self.c.trava:
                self.bd.execute("insert into nfe_eventos (id, nota_id, tipo, sequencia, status, texto, criado, atualizado) "
                                  "values (?, ?, ?, 1, 'pendente', ?, ?, ?)",
                                  (ev_id, nota["id"], nfe.CANCELAMENTO, texto, _agora(), _agora()))
            ev = self._evento_por_id(ev_id)
        ev = self._enviar_evento(sefaz, nota, ev, chave_priv, cert, novo=True)
        return self._resposta_evento(nota["id"], ev)

    def corrigir(self, usuario_id: str, empresa_id: str, nota_id: str, *, correcao: str, mestra: bytes) -> dict:
        nota = self._nota_da_empresa(usuario_id, empresa_id, nota_id)
        if nota["status"] != "emitida" or not nota["protocolo"]:
            raise Erro(409, "nota_nao_corrigivel", "carta de correção só vale para NF-e autorizada e não cancelada")
        texto = nfe._texto(correcao, 1000)
        if len(texto) < 15:
            raise Erro(422, "correcao_curta", "o texto da carta de correção precisa ter de 15 a 1000 caracteres")
        sefaz, chave_priv, cert = self._sefaz_da_nota(usuario_id, empresa_id, nota, mestra)
        aberta = self.bd.execute("select id from nfe_eventos where nota_id = ? and tipo = ? and status = 'desconhecido' "
                                   "order by sequencia desc limit 1", (nota["id"], nfe.CARTA_CORRECAO)).fetchone()
        if aberta:  # a anterior ficou sem resposta: reenvia ELA (mesmo XML); 573 = já estava registrada
            ev = self._enviar_evento(sefaz, nota, self._evento_por_id(aberta[0]), chave_priv, cert, novo=False)
            if ev["status"] == "desconhecido":
                raise Erro(503, "sefaz_sem_resposta", "a SEFAZ não respondeu sobre a carta anterior; tente de novo")
        ultima = self.bd.execute("select max(sequencia) from nfe_eventos where nota_id = ? and tipo = ? and "
                                   "status = 'registrado'", (nota["id"], nfe.CARTA_CORRECAO)).fetchone()[0] or 0
        seq = ultima + 1
        if seq > nfe.MAX_SEQ_CCE:
            raise Erro(409, "limite_cce", "esta nota já tem 20 cartas de correção, o limite da SEFAZ")
        linha = self.bd.execute("select id from nfe_eventos where nota_id = ? and tipo = ? and sequencia = ?",
                                  (nota["id"], nfe.CARTA_CORRECAO, seq)).fetchone()
        if linha:  # tentativa recusada nesta sequência: reaproveita com o texto novo
            ev = self._salvar_evento(linha[0], texto=texto, status="pendente")
        else:
            ev_id = f"evt_{secrets.token_urlsafe(12)}"
            with self.c.trava:
                self.bd.execute("insert into nfe_eventos (id, nota_id, tipo, sequencia, status, texto, criado, atualizado) "
                                  "values (?, ?, ?, ?, 'pendente', ?, ?, ?)",
                                  (ev_id, nota["id"], nfe.CARTA_CORRECAO, seq, texto, _agora(), _agora()))
            ev = self._evento_por_id(ev_id)
        ev = self._enviar_evento(sefaz, nota, ev, chave_priv, cert, novo=True)
        return self._resposta_evento(nota["id"], ev)

    # ------------------------------------------------------------------ inutilização de numeração

    def _inutilizado(self, empresa_id: str, producao: bool, serie: int, numero: int) -> bool:
        return bool(self.bd.execute(
            "select 1 from nfe_inutilizacoes where empresa_id = ? and producao = ? and serie = ? and status = 'registrada' "
            "and ? between inicio and fim", (empresa_id, int(producao), serie, numero)).fetchone())

    def _inut_por_id(self, inut_id: str) -> dict:
        i = dict(self.bd.execute("select * from nfe_inutilizacoes where id = ?", (inut_id,)).fetchone())
        i["erros"] = json.loads(i["erros"])
        return i

    @staticmethod
    def inut_publica(i: dict) -> dict:
        return {"id": i["id"], "producao": bool(i["producao"]), "serie": i["serie"], "inicio": i["inicio"], "fim": i["fim"],
                "status": i["status"], "justificativa": i["justificativa"], "protocolo": i["protocolo"],
                "registrado_em": i["registrado_em"], "erros": i["erros"], "criada": i["criada"], "tem_xml": bool(i["xml"])}

    def _salvar_inut(self, inut_id: str, **campos) -> dict:
        campos["atualizada"] = _agora()
        if "erros" in campos:
            campos["erros"] = json.dumps(campos["erros"], ensure_ascii=False)
        with self.c.trava:
            self.bd.execute(f"update nfe_inutilizacoes set {', '.join(f'{k} = ?' for k in campos)} where id = ?",
                              (*campos.values(), inut_id))
        return self._inut_por_id(inut_id)

    def inutilizacoes(self, usuario_id: str, empresa_id: str) -> list[dict]:
        self.c.empresa(usuario_id, empresa_id)
        ids = self.bd.execute("select id from nfe_inutilizacoes where empresa_id = ? order by criada desc limit 50",
                                (empresa_id,)).fetchall()
        return [self.inut_publica(self._inut_por_id(x[0])) for x in ids]

    def inut_xml(self, usuario_id: str, empresa_id: str, inut_id: str) -> tuple[dict, str]:
        self.c.empresa(usuario_id, empresa_id)
        linha = self.bd.execute("select id from nfe_inutilizacoes where id = ? and empresa_id = ?", (inut_id, empresa_id)).fetchone()
        i = self._inut_por_id(linha[0]) if linha else None
        if not i or not i["xml"]:
            raise Erro(404, "xml_indisponivel", "o XML existe só para inutilização homologada pela SEFAZ")
        return i, i["xml"]

    def lacunas(self, usuario_id: str, empresa_id: str) -> list[dict]:
        """Números pulados por série e ambiente: até o último usado, sem nota viva e sem inutilização. É o que o
        contador pede para inutilizar."""
        self.c.empresa(usuario_id, empresa_id)
        saida = []
        for producao, serie, ultimo in self.bd.execute(
                "select producao, serie, ultimo from nfe_numeracao where empresa_id = ? and ultimo > 0 order by producao desc, serie",
                (empresa_id,)).fetchall():
            usados = {r[0] for r in self.bd.execute(
                "select numero from nfe_notas where empresa_id = ? and producao = ? and serie = ? and status in "
                "('emitida', 'denegada', 'cancelada', 'desconhecida', 'pendente')", (empresa_id, producao, serie))}
            for ini, fim in self.bd.execute("select inicio, fim from nfe_inutilizacoes where empresa_id = ? and producao = ? "
                                              "and serie = ? and status = 'registrada'", (empresa_id, producao, serie)):
                usados.update(range(ini, fim + 1))
            baixo = max(1, ultimo - nfe.MAX_FAIXA_INUT + 1)
            faltam = [n for n in range(baixo, ultimo + 1) if n not in usados]
            faixas: list[list[int]] = []
            for n in faltam:
                if faixas and faixas[-1][1] == n - 1:
                    faixas[-1][1] = n
                else:
                    faixas.append([n, n])
            saida += [{"producao": bool(producao), "serie": serie, "inicio": a, "fim": b} for a, b in faixas]
        return saida

    def inutilizar(self, usuario_id: str, empresa_id: str, pedido: dict, *, mestra: bytes) -> dict:
        emp = self.c.empresa(usuario_id, empresa_id)
        cad = self.cadastro(usuario_id, empresa_id)
        producao = str(pedido.get("ambiente", "teste")) == "producao"
        if producao and not self.producao:
            raise Erro(403, "producao_desligada", "este servidor só fala com o ambiente de teste da SEFAZ")
        try:
            serie = int(pedido.get("serie", cad["serie_producao" if producao else "serie_teste"] or 1))
            inicio, fim = int(pedido.get("inicio")), int(pedido.get("fim", pedido.get("inicio")))
        except (TypeError, ValueError):
            raise Erro(422, "faixa_invalida", "informe serie, inicio e fim como números") from None
        justificativa = nfe._texto(pedido.get("justificativa"), 255)
        if len(justificativa) < 15:
            raise Erro(422, "justificativa_curta", "a justificativa precisa ter de 15 a 255 caracteres")
        if not (1 <= inicio <= fim) or fim - inicio + 1 > nfe.MAX_FAIXA_INUT:
            raise Erro(422, "faixa_invalida", f"faixa de 1 a {nfe.MAX_FAIXA_INUT} números, com início até o fim")
        ocupada = self.bd.execute(
            "select numero, status from nfe_notas where empresa_id = ? and producao = ? and serie = ? and numero between ? and ? "
            "and status in ('emitida', 'denegada', 'cancelada', 'desconhecida', 'pendente') order by numero limit 1",
            (empresa_id, int(producao), serie, inicio, fim)).fetchone()
        if ocupada:
            raise Erro(409, "numero_em_uso", f"o número {ocupada[0]} da série {serie} é de uma nota {ocupada[1]}; "
                                             "inutilização é só para número que nunca virou nota")
        linha = self.bd.execute("select id from nfe_inutilizacoes where empresa_id = ? and producao = ? and serie = ? "
                                  "and inicio = ? and fim = ?", (empresa_id, int(producao), serie, inicio, fim)).fetchone()
        atual = self._inut_por_id(linha[0]) if linha else None
        if atual and atual["status"] == "registrada":
            return self.inut_publica(atual)
        pfx, senha = self.c.abrir_certificado(usuario_id, empresa_id, mestra)
        sefaz = self.fabrica_sefaz(uf=cad["uf"], producao=producao, pfx=pfx, senha=senha)
        if atual and atual["status"] == "desconhecida":
            # Sem resposta da última vez: reenvia o MESMO pedido (256/563 = já estava feito).
            return self.inut_publica(self._mandar_inut(sefaz, emp, atual))
        chave_priv, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode())
        try:
            xml = nfe.montar_inutilizacao(nfe.Inutilizacao(uf=cad["uf"], cnpj=emp["cnpj"], producao=producao, serie=serie,
                                                           inicio=inicio, fim=fim, justificativa=justificativa,
                                                           quando=self.agora(), modelo=self.MODELO))
        except nfe.NfeInvalida as e:
            raise Erro(422, "inutilizacao_invalida", str(e)) from None
        assinado = nfe.assinar(xml, chave_priv, cert)
        if atual:
            atual = self._salvar_inut(atual["id"], justificativa=justificativa, xml_assinado=assinado, status="desconhecida",
                                      erros=[])
        else:
            inut_id = f"inu_{secrets.token_urlsafe(12)}"
            with self.c.trava:
                self.bd.execute("insert into nfe_inutilizacoes (id, empresa_id, producao, serie, inicio, fim, status, "
                                  "justificativa, xml_assinado, criada, atualizada) values (?, ?, ?, ?, ?, ?, 'desconhecida', "
                                  "?, ?, ?, ?)", (inut_id, empresa_id, int(producao), serie, inicio, fim, justificativa,
                                                  assinado, _agora(), _agora()))
            atual = self._inut_por_id(inut_id)
        return self.inut_publica(self._mandar_inut(sefaz, emp, atual))

    def _mandar_inut(self, sefaz, emp: dict, i: dict) -> dict:
        r = sefaz.inutilizar(i["xml_assinado"])
        if not r.alcancou:
            return i
        if r.inutilizada or r.cstat in nfe.INUT_JA_FEITA:
            i = self._salvar_inut(i["id"], status="registrada", erros=[], protocolo=r.protocolo, registrado_em=r.quando,
                                  **({"xml": nfe.proc_inut(i["xml_assinado"], r.ret_xml)} if r.inutilizada else {}))
            with self.c.trava:  # a numeração nunca volta para dentro da faixa
                self.bd.execute("insert or ignore into nfe_numeracao values (?, ?, ?, 0)", (emp["id"], i["producao"], i["serie"]))
                self.bd.execute("update nfe_numeracao set ultimo = max(ultimo, ?) where empresa_id = ? and producao = ? "
                                  "and serie = ?", (i["fim"], emp["id"], i["producao"], i["serie"]))
            self._avisar_inut(emp["id"], i)
            return i
        dica = {"241": "Um número da faixa já foi usado numa NF-e autorizada na SEFAZ (talvez por outro sistema).",
                "206": "Um número da faixa já está inutilizado.",
                "217": "Confira o CNPJ e a série."}.get(r.cstat, "")
        return self._salvar_inut(i["id"], status="recusada", erros=[
            {"codigo": r.cstat or "sefaz", "mensagem": r.motivo or "inutilização recusada", **({"dica": dica} if dica else {})}])

    def _avisar_inut(self, empresa_id: str, i: dict) -> None:
        try:
            dono = self.c.dono_da_empresa(empresa_id)
            if dono:
                self.c.notificar(dono, f"{self.PREFIXO}.inutilizada",
                                 {"empresa_id": empresa_id, "inutilizacao": self.inut_publica(i)})
        except Exception as e:  # noqa: BLE001
            print(f"aviso de {self.PREFIXO}.inutilizada falhou: {type(e).__name__}: {e}", flush=True)

