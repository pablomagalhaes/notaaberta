# Schemas XSD dos eventos da NF-e (só para os testes)

Copiados sem alteração de `nfelib` 3.3.0 (MIT, https://github.com/akretion/nfelib), pastas
`nfe_evento_cancel/schemas/v1_0` (cancelamento, evento 110111) e `nfe_evento_cce/schemas/v1_0` (carta de correção,
evento 110110). São os schemas do Portal Nacional da NF-e (pacotes de liberação dos eventos), que `tests/test_nfe_eventos.py`
usa para validar o XML que mandamos à SEFAZ.

`nfe_v4/` vem de `nfelib/nfe/schemas/v4_0` (NF-e 4.00 e inutilização), usado por `tests/test_nfe_inutilizacao.py`
e `tests/test_nfe_regime_normal.py`.
