"""Testes do Auditor de Planilhas de Bancada (rode com:  pytest).

Todos os dados são sintéticos (inventados). Organização: verificações V01 a V07, regras automáticas,
linha de comando (casos de uso e de erro) e página local.
"""
import base64
import hashlib
import http.client
import json
import sys
import threading
import tomllib
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auditor import (  # noqa: E402
    auditar,
    criar_servidor,
    inferir_regras,
    main,
    processar,
    regras_para_toml,
    validar_regras,
    verificar_data_em_gene,
    verificar_decimal_misto,
    verificar_duplicados,
    verificar_faixa,
    verificar_numerico,
    verificar_outliers,
    verificar_vazios,
)


def df_de(**colunas):
    """Cria uma planilha sintética: df_de(ph=["6,5", "7"], id=["A", "B"])."""
    return pd.DataFrame({nome: list(valores) for nome, valores in colunas.items()}, dtype=str)


def regras_de(colunas, outliers=None):
    """Cria regras validadas: regras_de({"ph": {"tipo": "numero"}})."""
    bruto = {"colunas": colunas}
    if outliers:
        bruto["outliers"] = outliers
    return validar_regras(bruto)


# ----------------------------------------------------------------------------
# Verificações V01 a V07
# ----------------------------------------------------------------------------

# CA-02 ----------------------------------------------------------------------
def test_v01_marca_o_formato_minoritario():
    df = df_de(peso=["0,45", "0,50", "0.45"])
    achados = verificar_decimal_misto(df, regras_de({"peso": {"tipo": "numero"}}))
    assert [(a.id, a.linha, a.valor) for a in achados] == [("V01", 4, "0.45")]


def test_v01_nao_marca_coluna_padronizada():
    df = df_de(peso=["0,45", "0,50", "12"])
    assert verificar_decimal_misto(df, regras_de({"peso": {"tipo": "numero"}})) == []


# CA-03 ----------------------------------------------------------------------
def test_v02_detecta_nomes_convertidos_em_data():
    df = df_de(gene=["TP53", "2-Sep", "1-Mar", "SEPT2"])
    achados = verificar_data_em_gene(df, regras_de({"gene": {"tipo": "texto"}}))
    assert [(a.id, a.linha) for a in achados] == [("V02", 3), ("V02", 4)]


# CA-04 ----------------------------------------------------------------------
def test_v03_cita_as_duas_linhas():
    df = df_de(id=["A1", "A2", "A1"])
    achados = verificar_duplicados(df, regras_de({"id": {"tipo": "texto", "unica": True}}))
    assert len(achados) == 1
    assert achados[0].id == "V03"
    assert "2 e 4" in achados[0].mensagem


# CA-05 ----------------------------------------------------------------------
def test_v04_so_vale_para_coluna_obrigatoria():
    df = df_de(a=["x", ""], b=["", "y"])
    regras = regras_de({"a": {"tipo": "texto", "obrigatoria": True}, "b": {"tipo": "texto"}})
    achados = verificar_vazios(df, regras)
    assert [(a.id, a.linha, a.coluna) for a in achados] == [("V04", 3, "a")]


# CA-06 ----------------------------------------------------------------------
def test_v05_marca_ph_impossivel():
    df = df_de(ph=["45", "4,5"])
    achados = verificar_faixa(df, regras_de({"ph": {"tipo": "numero", "min": 0, "max": 14}}))
    assert [(a.id, a.linha, a.valor) for a in achados] == [("V05", 2, "45")]


def test_v05_marca_valor_abaixo_do_minimo():
    df = df_de(peso=["-1", "2"])
    achados = verificar_faixa(df, regras_de({"peso": {"tipo": "numero", "min": 0}}))
    assert [(a.id, a.linha) for a in achados] == [("V05", 2)]


# CA-07 ----------------------------------------------------------------------
def test_v06_marca_texto_em_coluna_numerica():
    df = df_de(peso=["1,2", "abc", ""])
    achados = verificar_numerico(df, regras_de({"peso": {"tipo": "numero"}}))
    assert [(a.id, a.linha, a.valor) for a in achados] == [("V06", 3, "abc")]


# CA-08 ----------------------------------------------------------------------
def test_v07_marca_valor_extremo_em_grupo_de_dez():
    pesos = ["10,1", "10,3", "9,9", "10,0", "10,2", "10,4", "9,8", "10,1", "10,0", "25"]
    df = df_de(grupo=["g"] * 10, peso=pesos)
    regras = regras_de(
        {"grupo": {"tipo": "texto"}, "peso": {"tipo": "numero"}},
        outliers={"coluna": "peso", "agrupar_por": "grupo"},
    )
    achados = verificar_outliers(df, regras)
    assert [(a.id, a.severidade, a.linha) for a in achados] == [("V07", "aviso", 11)]


def test_v07_ignora_grupos_com_menos_de_cinco_valores():
    df = df_de(grupo=["g"] * 4, peso=["10", "10,1", "9,9", "25"])
    regras = regras_de(
        {"grupo": {"tipo": "texto"}, "peso": {"tipo": "numero"}},
        outliers={"coluna": "peso", "agrupar_por": "grupo"},
    )
    assert verificar_outliers(df, regras) == []


# Conjunto -------------------------------------------------------------------
def test_auditar_ordena_achados_por_linha():
    df = df_de(id=["A", "B", "A"], ph=["4,5", "45", "abc"])
    regras = regras_de({
        "id": {"tipo": "texto", "unica": True},
        "ph": {"tipo": "numero", "min": 0, "max": 14},
    })
    linhas = [a.linha for a in auditar(df, regras)]
    assert linhas == sorted(linhas)
    assert {a.id for a in auditar(df, regras)} == {"V03", "V05", "V06"}


# ----------------------------------------------------------------------------
# Regras automáticas
# ----------------------------------------------------------------------------

def test_infere_tipos_obrigatoria_e_unica():
    df = df_de(
        id_amostra=["A1", "A2", "A3", "A4", "A5", "A6"],
        grupo=["c", "c", "c", "t", "t", "t"],
        ph=["6,5", "6,6", "6,4", "5,9", "5,8", "5,9"],
        obs=["", "", "", "", "", "ok"],
    )
    regras = inferir_regras(df)
    colunas = regras["colunas"]
    assert colunas["ph"]["tipo"] == "numero"
    assert colunas["grupo"]["tipo"] == "texto"
    assert colunas["id_amostra"]["unica"] is True
    assert colunas["ph"]["unica"] is False
    assert colunas["ph"]["obrigatoria"] is True
    assert colunas["obs"]["obrigatoria"] is False       # quase sempre vazia
    assert regras["outliers"] == [{"coluna": "ph", "agrupar_por": "grupo"}]


def test_idade_nao_e_tratada_como_identificador():
    df = df_de(idade=["20", "21", "20"])
    assert inferir_regras(df)["colunas"]["idade"]["unica"] is False


def test_regras_viram_toml_e_voltam_iguais():
    df = df_de(
        id_amostra=["A1", "A2", "A3", "A4", "A5", "A6"],
        grupo=["c", "c", "c", "t", "t", "t"],
        **{"peso (g)": ["1", "1,1", "1,2", "2", "2,1", "2,2"]},
    )
    regras = inferir_regras(df)
    de_volta = validar_regras(tomllib.loads(regras_para_toml(regras)))
    assert de_volta == regras


def test_toml_preserva_limites_numericos():
    regras = regras_de({"ph": {"tipo": "numero", "min": 0, "max": 14.5}})
    de_volta = validar_regras(tomllib.loads(regras_para_toml(regras)))
    assert de_volta["colunas"]["ph"]["min"] == 0 and de_volta["colunas"]["ph"]["max"] == 14.5


# ----------------------------------------------------------------------------
# Linha de comando
# ----------------------------------------------------------------------------

REGRAS = (
    "[colunas.id]\n"
    'tipo = "texto"\n'
    "obrigatoria = true\n"
    "unica = true\n"
    "[colunas.ph]\n"
    'tipo = "numero"\n'
    "obrigatoria = true\n"
    "min = 0\n"
    "max = 14\n"
)
RAIZ = Path(__file__).resolve().parent.parent


def preparar(pasta, csv, regras=REGRAS, codificacao="utf-8"):
    arquivo_csv = pasta / "dados.csv"
    arquivo_csv.write_bytes(csv.encode(codificacao))
    arquivo_regras = pasta / "regras.toml"
    arquivo_regras.write_text(regras, encoding="utf-8")
    return str(arquivo_csv), str(arquivo_regras), str(pasta / "relatorio.md")


def rodar(csv, regras, saida):
    return main([csv, "--regras", regras, "--saida", saida])


# CA-01 ----------------------------------------------------------------------
def test_planilha_sem_problemas(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id;ph\nA1;6,5\nA2;7,0\n")
    assert rodar(csv, regras, saida) == 0
    assert "Total de achados: 0" in Path(saida).read_text(encoding="utf-8")


def test_planilha_com_problemas_devolve_codigo_1(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id;ph\nA1;45\nA1;7\n")
    assert rodar(csv, regras, saida) == 1
    relatorio = Path(saida).read_text(encoding="utf-8")
    assert "V03" in relatorio and "V05" in relatorio


def test_aceita_separador_virgula_e_latin1(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id,ph\nÁgua,6.5\nB,7.0\n", codificacao="latin-1")
    assert rodar(csv, regras, saida) == 0


# CA-09: casos de erro --------------------------------------------------------
def test_csv_inexistente(tmp_path):
    _, regras, saida = preparar(tmp_path, "id;ph\nA;1\n")
    assert rodar(str(tmp_path / "nao_existe.csv"), regras, saida) == 2
    assert not Path(saida).exists()


def test_csv_vazio(tmp_path):
    csv, regras, saida = preparar(tmp_path, "")
    assert rodar(csv, regras, saida) == 2


def test_csv_so_com_cabecalho(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id;ph\n")
    assert rodar(csv, regras, saida) == 2


def test_regras_toml_invalido(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id;ph\nA;1\n", regras="colunas = [quebrado")
    assert rodar(csv, regras, saida) == 2


def test_regras_com_tipo_desconhecido(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id;ph\nA;1\n", regras="[colunas.id]\ntipo = \"data\"\n")
    assert rodar(csv, regras, saida) == 2


def test_coluna_das_regras_ausente_na_planilha(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id;temperatura\nA;1\n")
    assert rodar(csv, regras, saida) == 2


def test_separador_nao_identificado(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id\nA\n")
    assert rodar(csv, regras, saida) == 2


def test_arquivo_de_saida_nao_gravavel(tmp_path):
    csv, regras, _ = preparar(tmp_path, "id;ph\nA;1\n")
    assert rodar(csv, regras, str(tmp_path / "pasta_inexistente" / "r.md")) == 2


def test_saida_nao_pode_sobrescrever_a_planilha(tmp_path):
    csv, regras, _ = preparar(tmp_path, "id;ph\nA;1\n")
    antes = Path(csv).read_bytes()
    assert rodar(csv, regras, csv) == 2
    assert Path(csv).read_bytes() == antes


def test_faltando_argumentos(tmp_path):
    assert main([]) == 2


# CA-10 ----------------------------------------------------------------------
def test_planilha_original_nao_e_alterada(tmp_path):
    csv, regras, saida = preparar(tmp_path, "id;ph\nA1;45\nA1;abc\n")
    antes = hashlib.sha256(Path(csv).read_bytes()).hexdigest()
    rodar(csv, regras, saida)
    assert hashlib.sha256(Path(csv).read_bytes()).hexdigest() == antes


# Exemplo do repositório ------------------------------------------------------
def test_exemplo_do_repositorio_exibe_todas_as_verificacoes(tmp_path):
    saida = str(tmp_path / "relatorio.md")
    codigo = main([
        str(RAIZ / "data" / "germinacao.csv"),
        "--regras", str(RAIZ / "data" / "regras.toml"),
        "--saida", saida,
    ])
    assert codigo == 1
    relatorio = Path(saida).read_text(encoding="utf-8")
    for id_ in ["V01", "V02", "V03", "V04", "V05", "V06", "V07"]:
        assert id_ in relatorio


# ----------------------------------------------------------------------------
# Página local
# ----------------------------------------------------------------------------

def b64(texto: str) -> str:
    return base64.b64encode(texto.encode("utf-8")).decode("ascii")


def test_exemplo_mostra_as_sete_verificacoes():
    status, dados = processar({"exemplo": True})
    assert status == 200
    assert dados["regras_origem"] == "exemplo"
    assert (dados["erros"], dados["avisos"]) == (7, 1)
    assert {a["id"] for a in dados["achados"]} == {"V01", "V02", "V03", "V04", "V05", "V06", "V07"}
    assert dados["colunas"][0] == "id_amostra" and len(dados["linhas"]) == 16


def test_regras_automaticas_quando_nao_ha_arquivo_de_regras():
    status, dados = processar({"nome": "x.csv", "csv": b64("id;ph\nA1;6,5\nA1;7,0\n")})
    assert status == 200
    assert dados["regras_origem"] == "automáticas"
    assert [a["id"] for a in dados["achados"]] == ["V03"]
    assert "[colunas.id]" in dados["regras_toml"]


def test_arquivo_de_regras_enviado_e_usado():
    regras = '[colunas.ph]\ntipo = "numero"\nmax = 14\n'
    status, dados = processar({"csv": b64("id;ph\nA;6,5\nB;45\n"), "regras": b64(regras)})
    assert status == 200 and dados["regras_origem"] == "enviadas"
    assert [(a["id"], a["linha"]) for a in dados["achados"]] == [("V05", 3)]


def test_nome_do_arquivo_nao_expoe_caminho():
    _, dados = processar({"nome": "C:\\Users\\Ana\\segredo\\dados.csv", "csv": b64("id;ph\nA;6\n")})
    assert "Users" not in dados["relatorio_md"] and "Users" not in dados["nome"]


def test_erros_de_uso_viram_422():
    assert processar({"csv": b64("")})[0] == 422
    assert processar({"csv": b64("a;b\n")})[0] == 422
    assert processar({"csv": b64("id;ph\nA;1\n"), "regras": b64("colunas = [")})[0] == 422
    assert processar({"csv": b64("id;ph\nA;1\n"), "regras": b64('[colunas.outra]\ntipo = "texto"\n')})[0] == 422


def test_pedidos_invalidos_viram_400():
    assert processar({})[0] == 400
    assert processar({"csv": "isso não é base64!!"})[0] == 400
    assert processar([1, 2])[0] == 400


# --- servidor real ------------------------------------------------------------
def _com_servidor(teste):
    servidor = criar_servidor(0)
    fio = threading.Thread(target=servidor.serve_forever, daemon=True)
    fio.start()
    try:
        teste(servidor.server_address[1])
    finally:
        servidor.shutdown()
        servidor.server_close()


def _pedir(porta, metodo, caminho, corpo=None, cabecalhos=None):
    conexao = http.client.HTTPConnection("127.0.0.1", porta, timeout=10)
    conexao.request(metodo, caminho, body=corpo, headers=cabecalhos or {})
    resposta = conexao.getresponse()
    dados = resposta.read()
    conexao.close()
    return resposta.status, dados


def test_servidor_entrega_a_pagina_e_so_escuta_neste_computador():
    def teste(porta):
        status, corpo = _pedir(porta, "GET", "/")
        assert status == 200 and "Auditor de Planilhas de Bancada".encode() in corpo
        assert _pedir(porta, "GET", "/nada")[0] == 404
        status, corpo = _pedir(porta, "GET", "/ping")
        assert status == 200 and json.loads(corpo) == {"ok": True}
    _com_servidor(teste)
    servidor = criar_servidor(0)
    try:
        assert servidor.server_address[0] == "127.0.0.1"
    finally:
        servidor.server_close()


def test_servidor_audita_e_recusa_origem_estranha():
    def teste(porta):
        corpo = json.dumps({"exemplo": True})
        cab = {"Content-Type": "application/json"}
        status, dados = _pedir(porta, "POST", "/auditar", corpo, cab)
        assert status == 200 and json.loads(dados)["erros"] == 7
        # outro site tentando falar com o servidor local
        assert _pedir(porta, "POST", "/auditar", corpo, dict(cab, Origin="http://site-malicioso.com"))[0] == 403
        assert _pedir(porta, "POST", "/auditar", corpo, dict(cab, Host="site-malicioso.com"))[0] == 403
        # formato de envio errado
        assert _pedir(porta, "POST", "/auditar", corpo, {"Content-Type": "text/plain"})[0] == 415
        # corpo que não é JSON
        assert _pedir(porta, "POST", "/auditar", "{nao-json", cab)[0] == 400
    _com_servidor(teste)
