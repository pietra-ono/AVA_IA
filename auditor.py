"""Auditor de Planilhas de Bancada: um corretor ortográfico para planilhas de laboratório.

Lê uma planilha CSV e um arquivo de regras (TOML) e gera um relatório em português apontando,
linha por linha, o que parece errado. NUNCA altera a planilha original.

Uso:
    python auditor.py dados.csv --regras regras.toml --saida relatorio.md   (linha de comando)
    python auditor.py --web                                                  (página no navegador)

Todo o programa está neste arquivo, na ordem: erros e achados, leitura, regras, verificações V01 a V07,
relatório, página local e linha de comando. Os testes ficam em tests/test_auditor.py.
"""
from __future__ import annotations

import sys

if sys.version_info < (3, 11):
    raise SystemExit("Este programa precisa do Python 3.11 ou mais novo.")

import argparse
import base64
import binascii
import io
import json
import re
import threading
import tomllib
import unicodedata
import webbrowser
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median

import pandas as pd

__version__ = "0.1.0"
RAIZ = Path(__file__).resolve().parent


# ============================================================================
# Erros e achados
# ============================================================================

class ErroDeUso(Exception):
    """Problema de uso (arquivo ausente, regras inválidas etc.). A mensagem é para a pessoa usuária."""


@dataclass(frozen=True)
class Achado:
    """Um problema (ou suspeita) encontrado na planilha."""

    id: str          # ex.: "V01"
    severidade: str  # "erro" ou "aviso"
    linha: int       # linha da planilha; o cabeçalho é a linha 1
    coluna: str
    valor: str
    mensagem: str


def lista_humana(numeros: list[int]) -> str:
    """[13, 14, 20] -> '13, 14 e 20'."""
    textos = [str(n) for n in numeros]
    if len(textos) <= 1:
        return "".join(textos)
    return ", ".join(textos[:-1]) + " e " + textos[-1]


# ============================================================================
# Números
# ============================================================================

# Aceita 12, 12,5, 12.5, -3, 1e5, 1,5e3 (vírgula ou ponto como decimal).
_NUMERO = re.compile(r"^[+-]?\d+([.,]\d+)?([eE][+-]?\d+)?$")
_DECIMAL = re.compile(r"^[+-]?\d+([.,])\d+")


def para_float(valor: str) -> float | None:
    """Converte texto em número; devolve None se não for um número válido."""
    texto = valor.strip()
    if not _NUMERO.match(texto):
        return None
    return float(texto.replace(",", "."))


def separador_decimal(valor: str) -> str | None:
    """Devolve ',' ou '.' se o valor for um número com casas decimais; senão None."""
    texto = valor.strip()
    if not _NUMERO.match(texto):
        return None
    achou = _DECIMAL.match(texto)
    return achou.group(1) if achou else None


# ============================================================================
# Leitura da planilha (CSV)
# ============================================================================

def ler_csv(caminho) -> pd.DataFrame:
    """Lê a planilha como texto puro (nada é convertido) sem nunca modificar o arquivo.

    Aceita UTF-8 ou Latin-1 e separador ';' ou ','.
    """
    arquivo = Path(caminho)
    if not arquivo.is_file():
        raise ErroDeUso(f"Arquivo CSV não encontrado: {arquivo.name}")
    try:
        bruto = arquivo.read_bytes()
    except OSError:
        raise ErroDeUso(f"Não consegui ler o arquivo CSV: {arquivo.name}")
    return ler_csv_bytes(bruto)


def ler_csv_bytes(bruto: bytes) -> pd.DataFrame:
    """Mesma leitura de ler_csv, a partir do conteúdo já carregado (usado pela página web)."""
    try:
        texto = bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = bruto.decode("latin-1")  # codificação comum em planilhas antigas do Excel

    texto = texto.rstrip("\r\n")
    if not texto.strip():
        raise ErroDeUso("O arquivo CSV está vazio.")

    cabecalho = texto.splitlines()[0]
    if ";" in cabecalho:
        separador = ";"
    elif "," in cabecalho:
        separador = ","
    else:
        raise ErroDeUso("Não consegui identificar o separador do CSV (esperado ';' ou ',').")

    try:
        tabela = pd.read_csv(
            io.StringIO(texto),
            sep=separador,
            dtype=str,
            keep_default_na=False,
            skip_blank_lines=False,
        )
    except pd.errors.EmptyDataError:
        raise ErroDeUso("O arquivo CSV está vazio.")
    except pd.errors.ParserError:
        raise ErroDeUso("Alguma linha do CSV tem mais colunas que o cabeçalho. Confira os separadores.")

    tabela = tabela.fillna("")
    tabela.columns = [str(c).strip() for c in tabela.columns]
    for coluna in tabela.columns:
        tabela[coluna] = tabela[coluna].astype(str).str.strip()

    if len(tabela) == 0:
        raise ErroDeUso("O arquivo CSV tem apenas o cabeçalho, sem dados para analisar.")
    return tabela


# ============================================================================
# Regras (TOML) e regras automáticas
# ============================================================================

TIPOS = ("texto", "numero")


def carregar_regras(caminho) -> dict:
    """Lê o arquivo TOML de regras e devolve as regras já validadas."""
    arquivo = Path(caminho)
    try:
        bruto = arquivo.read_bytes()
    except FileNotFoundError:
        raise ErroDeUso(f"Arquivo de regras não encontrado: {arquivo.name}")
    except OSError:
        raise ErroDeUso(f"Não consegui ler o arquivo de regras: {arquivo.name}")
    return carregar_regras_bytes(bruto)


def carregar_regras_bytes(bruto: bytes) -> dict:
    """Mesma leitura de carregar_regras, a partir do conteúdo já carregado."""
    try:
        texto = bruto.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ErroDeUso("Não consegui ler o arquivo de regras (salve-o como UTF-8).")
    try:
        dados = tomllib.loads(texto)
    except tomllib.TOMLDecodeError as erro:
        achou = re.search(r"line (\d+)", str(erro))
        onde = f" perto da linha {achou.group(1)}" if achou else ""
        raise ErroDeUso(f"O arquivo de regras não é um TOML válido{onde}.")
    return validar_regras(dados)


def _numero_ou_none(valor, nome_coluna: str, campo: str):
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ErroDeUso(f"Regras: '{campo}' da coluna '{nome_coluna}' deve ser um número.")
    return float(valor)


def _booleano(valor, nome_coluna: str, campo: str) -> bool:
    if valor is None:
        return False
    if not isinstance(valor, bool):
        raise ErroDeUso(f"Regras: '{campo}' da coluna '{nome_coluna}' deve ser true ou false.")
    return valor


def validar_regras(bruto) -> dict:
    """Confere a estrutura das regras e preenche os valores padrão.

    'outliers' pode ser um bloco [outliers] ou vários blocos [[outliers]]; o resultado é sempre uma lista.
    """
    if not isinstance(bruto, dict) or not isinstance(bruto.get("colunas"), dict) or not bruto["colunas"]:
        raise ErroDeUso("Regras: o arquivo precisa ter a seção 'colunas' com pelo menos uma coluna.")

    colunas = {}
    for nome, spec in bruto["colunas"].items():
        nome = str(nome)
        if not isinstance(spec, dict):
            raise ErroDeUso(f"Regras: a coluna '{nome}' deve ter suas opções em um bloco [colunas.{nome}].")
        tipo = spec.get("tipo")
        if tipo not in TIPOS:
            raise ErroDeUso(f"Regras: a coluna '{nome}' precisa de 'tipo' igual a 'texto' ou 'numero'.")
        minimo = _numero_ou_none(spec.get("min"), nome, "min")
        maximo = _numero_ou_none(spec.get("max"), nome, "max")
        if tipo == "texto" and (minimo is not None or maximo is not None):
            raise ErroDeUso(f"Regras: 'min' e 'max' só valem para colunas numéricas (coluna '{nome}').")
        if minimo is not None and maximo is not None and minimo > maximo:
            raise ErroDeUso(f"Regras: na coluna '{nome}', 'min' é maior que 'max'.")
        colunas[nome] = {
            "tipo": tipo,
            "obrigatoria": _booleano(spec.get("obrigatoria"), nome, "obrigatoria"),
            "unica": _booleano(spec.get("unica"), nome, "unica"),
            "min": minimo,
            "max": maximo,
        }

    outliers = []
    brutos = bruto.get("outliers")
    if brutos is not None:
        for cfg in brutos if isinstance(brutos, list) else [brutos]:
            if not isinstance(cfg, dict) or "coluna" not in cfg:
                raise ErroDeUso("Regras: cada bloco de 'outliers' precisa informar a 'coluna' a analisar.")
            coluna = str(cfg["coluna"])
            if coluna not in colunas or colunas[coluna]["tipo"] != "numero":
                raise ErroDeUso(f"Regras: a coluna de 'outliers' ('{coluna}') deve existir em 'colunas' e ser numérica.")
            agrupar = cfg.get("agrupar_por")
            if agrupar is not None:
                agrupar = str(agrupar)
                if agrupar not in colunas:
                    raise ErroDeUso(f"Regras: 'agrupar_por' ('{agrupar}') deve existir em 'colunas'.")
            outliers.append({"coluna": coluna, "agrupar_por": agrupar})

    return {"colunas": colunas, "outliers": outliers}


LIMITE_NUMERICO = 0.8       # fração mínima de números para a coluna ser tratada como numérica
LIMITE_PREENCHIDA = 0.9     # coluna quase sempre preenchida: célula vazia vira suspeita
MAX_GRUPOS = 10
_PALAVRAS_DE_ID = {"id", "cod", "codigo", "identificador"}


def _normalizar(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return sem_acento.lower().strip()


def _parece_identificador(nome: str) -> bool:
    partes = [p for p in re.split(r"[_\s\-]+", _normalizar(nome)) if p]
    return bool(partes) and (partes[0] in _PALAVRAS_DE_ID or partes[-1] in _PALAVRAS_DE_ID)


def inferir_regras(df) -> dict:
    """Descobre tipos, colunas obrigatórias, identificadores únicos e grupos a partir da própria planilha."""
    total = len(df)
    colunas = {}
    for nome in df.columns:
        preenchidos = [v for v in df[nome].tolist() if v != ""]
        numericos = sum(1 for v in preenchidos if para_float(v) is not None)
        eh_numero = bool(preenchidos) and numericos / len(preenchidos) >= LIMITE_NUMERICO
        colunas[nome] = {
            "tipo": "numero" if eh_numero else "texto",
            "obrigatoria": total > 0 and len(preenchidos) / total >= LIMITE_PREENCHIDA,
            "unica": _parece_identificador(nome),
        }

    # Coluna de grupos: texto, não identificador, com poucos valores diferentes (ex.: controle/tratamento).
    melhor, menor = None, None
    for nome, spec in colunas.items():
        if spec["tipo"] != "texto" or spec["unica"]:
            continue
        distintos = len({v for v in df[nome].tolist() if v != ""})
        if 2 <= distintos <= min(MAX_GRUPOS, max(2, total // 2)) and (menor is None or distintos < menor):
            melhor, menor = nome, distintos

    outliers = [
        {"coluna": nome, "agrupar_por": melhor}
        for nome, spec in colunas.items() if spec["tipo"] == "numero"
    ]
    return validar_regras({"colunas": colunas, "outliers": outliers})


def _chave(nome: str) -> str:
    return nome if re.fullmatch(r"[A-Za-z0-9_-]+", nome) else json.dumps(nome, ensure_ascii=False)


def _valor(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def regras_para_toml(regras: dict, comentario: bool = True) -> str:
    """Escreve as regras no formato TOML, para a pessoa baixar, editar e reutilizar."""
    linhas = []
    if comentario:
        linhas += [
            "# Regras geradas automaticamente. Revise e ajuste antes de reutilizar.",
            "# Exemplo de ajuste: acrescente  min = 0  e  max = 14  na coluna de pH.",
            "",
        ]
    for nome, spec in regras["colunas"].items():
        linhas.append(f"[colunas.{_chave(nome)}]")
        linhas.append(f'tipo = "{spec["tipo"]}"')
        if spec["obrigatoria"]:
            linhas.append("obrigatoria = true")
        if spec["unica"]:
            linhas.append("unica = true")
        if spec["min"] is not None:
            linhas.append(f"min = {_valor(spec['min'])}")
        if spec["max"] is not None:
            linhas.append(f"max = {_valor(spec['max'])}")
        linhas.append("")
    for cfg in regras["outliers"]:
        linhas.append("[[outliers]]")
        linhas.append(f"coluna = {json.dumps(cfg['coluna'], ensure_ascii=False)}")
        if cfg["agrupar_por"]:
            linhas.append(f"agrupar_por = {json.dumps(cfg['agrupar_por'], ensure_ascii=False)}")
        linhas.append("")
    return "\n".join(linhas)


# ============================================================================
# Verificações V01 a V07
# ============================================================================

_NOME = {",": "vírgula", ".": "ponto"}

_MESES = "jan|fev|feb|mar|abr|apr|mai|may|jun|jul|ago|aug|set|sep|out|oct|nov|dez|dec"
_DATA_ABREVIADA = re.compile(rf"^(\d{{1,2}}-({_MESES})|({_MESES})-\d{{1,2}})$", re.IGNORECASE)


def verificar_decimal_misto(df, regras) -> list[Achado]:
    """V01: a mesma coluna numérica usa vírgula e ponto como separador decimal."""
    achados = []
    for coluna, spec in regras["colunas"].items():
        if spec["tipo"] != "numero":
            continue
        valores = df[coluna].tolist()
        com_virgula = [i for i, v in enumerate(valores) if separador_decimal(v) == ","]
        com_ponto = [i for i, v in enumerate(valores) if separador_decimal(v) == "."]
        if not com_virgula or not com_ponto:
            continue
        # Os valores do formato menos usado é que são marcados (empate: marca o ponto).
        if len(com_virgula) < len(com_ponto):
            minoria, sep_minoria, sep_maioria = com_virgula, ",", "."
        else:
            minoria, sep_minoria, sep_maioria = com_ponto, ".", ","
        for i in minoria:
            achados.append(Achado(
                "V01", "erro", i + 2, coluna, valores[i],
                f"A maior parte desta coluna usa {_NOME[sep_maioria]} como separador decimal, "
                f"mas este valor usa {_NOME[sep_minoria]}. Misturar os dois pode fazer o programa "
                f"de análise ler o número errado.",
            ))
    return achados


def verificar_data_em_gene(df, regras) -> list[Achado]:
    """V02: texto no formato de data abreviada (ex.: 2-Sep), sinal de que o Excel converteu um nome."""
    achados = []
    for coluna, spec in regras["colunas"].items():
        if spec["tipo"] != "texto":
            continue
        for i, valor in enumerate(df[coluna].tolist()):
            if _DATA_ABREVIADA.match(valor):
                achados.append(Achado(
                    "V02", "erro", i + 2, coluna, valor,
                    "Este valor parece uma data. O Excel costuma transformar nomes de genes ou códigos "
                    "(como SEPT2 ou MARCH1) em datas sem avisar. Confira o valor original.",
                ))
    return achados


def verificar_duplicados(df, regras) -> list[Achado]:
    """V03: identificador repetido em coluna marcada como 'unica'."""
    achados = []
    for coluna, spec in regras["colunas"].items():
        if not spec["unica"]:
            continue
        posicoes: dict[str, list[int]] = {}
        for i, valor in enumerate(df[coluna].tolist()):
            if valor != "":
                posicoes.setdefault(valor, []).append(i + 2)
        for valor, linhas in posicoes.items():
            if len(linhas) > 1:
                achados.append(Achado(
                    "V03", "erro", linhas[0], coluna, valor,
                    f"O identificador '{valor}' aparece nas linhas {lista_humana(linhas)}, "
                    f"mas deveria ser único.",
                ))
    return achados


def verificar_vazios(df, regras) -> list[Achado]:
    """V04: célula vazia em coluna obrigatória."""
    achados = []
    for coluna, spec in regras["colunas"].items():
        if not spec["obrigatoria"]:
            continue
        for i, valor in enumerate(df[coluna].tolist()):
            if valor == "":
                achados.append(Achado(
                    "V04", "erro", i + 2, coluna, "(vazio)",
                    "Esta coluna é obrigatória, mas a célula está vazia.",
                ))
    return achados


def verificar_numerico(df, regras) -> list[Achado]:
    """V06: texto onde deveria haver número."""
    achados = []
    for coluna, spec in regras["colunas"].items():
        if spec["tipo"] != "numero":
            continue
        for i, valor in enumerate(df[coluna].tolist()):
            if valor != "" and para_float(valor) is None:
                achados.append(Achado(
                    "V06", "erro", i + 2, coluna, valor,
                    "Esta coluna deveria conter apenas números, mas o valor não é um número válido.",
                ))
    return achados


def verificar_faixa(df, regras) -> list[Achado]:
    """V05: número fora do mínimo/máximo aceitável."""
    achados = []
    for coluna, spec in regras["colunas"].items():
        if spec["tipo"] != "numero" or (spec["min"] is None and spec["max"] is None):
            continue
        for i, valor in enumerate(df[coluna].tolist()):
            numero = para_float(valor)
            if numero is None:
                continue  # vazio ou texto: tratado por V04 e V06
            if spec["min"] is not None and numero < spec["min"]:
                achados.append(Achado(
                    "V05", "erro", i + 2, coluna, valor,
                    f"Valor abaixo do mínimo aceitável ({spec['min']:g}). Pode ser erro de digitação.",
                ))
            elif spec["max"] is not None and numero > spec["max"]:
                achados.append(Achado(
                    "V05", "erro", i + 2, coluna, valor,
                    f"Valor acima do máximo aceitável ({spec['max']:g}). Pode ser erro de digitação "
                    f"(por exemplo, a vírgula esquecida).",
                ))
    return achados


MINIMO_POR_GRUPO = 5
LIMITE = 3.5  # escore z modificado (Iglewicz e Hoaglin)


def verificar_outliers(df, regras) -> list[Achado]:
    """V07: valor muito distante do restante do grupo (mediana e desvio absoluto mediano, MAD)."""
    achados = []
    for config in regras.get("outliers") or []:
        achados.extend(_analisar_coluna(df, config["coluna"], config["agrupar_por"]))
    return achados


def _analisar_coluna(df, coluna, agrupar_por) -> list[Achado]:
    valores = df[coluna].tolist()
    grupos_da_linha = df[agrupar_por].tolist() if agrupar_por else [""] * len(valores)

    grupos: dict[str, list[tuple[int, float]]] = {}
    for i, texto in enumerate(valores):
        numero = para_float(texto)
        if numero is None:
            continue
        if agrupar_por and grupos_da_linha[i] == "":
            continue
        grupos.setdefault(grupos_da_linha[i], []).append((i, numero))

    achados = []
    for nome_grupo, itens in grupos.items():
        if len(itens) < MINIMO_POR_GRUPO:
            continue
        numeros = [n for _, n in itens]
        mediana = median(numeros)
        mad = median(abs(n - mediana) for n in numeros)
        if mad == 0:
            continue  # sem variação suficiente para julgar
        for i, numero in itens:
            escore = 0.6745 * (numero - mediana) / mad
            if abs(escore) > LIMITE:
                onde = f" do grupo '{nome_grupo}'" if agrupar_por else ""
                achados.append(Achado(
                    "V07", "aviso", i + 2, coluna, valores[i],
                    f"Valor muito distante dos demais{onde} (mediana {str(round(mediana, 4)).replace(".", ",")}). "
                    f"Pode ser um erro de digitação ou uma medida realmente diferente: confira.",
                ))
    return achados


VERIFICACOES = [
    verificar_decimal_misto,   # V01
    verificar_data_em_gene,    # V02
    verificar_duplicados,      # V03
    verificar_vazios,          # V04
    verificar_faixa,           # V05
    verificar_numerico,        # V06
    verificar_outliers,        # V07
]


def auditar(df, regras) -> list[Achado]:
    """Roda todas as verificações e devolve os achados ordenados por linha."""
    achados: list[Achado] = []
    for verificacao in VERIFICACOES:
        achados.extend(verificacao(df, regras))
    return sorted(achados, key=lambda a: (a.linha, a.coluna, a.id))


# ============================================================================
# Relatório
# ============================================================================

TITULOS = {
    "V01": "Decimal misto (vírgula e ponto)",
    "V02": "Valor parecido com data",
    "V03": "Identificador repetido",
    "V04": "Célula obrigatória vazia",
    "V05": "Valor fora da faixa",
    "V06": "Texto em coluna numérica",
    "V07": "Valor muito distante do grupo",
}

SUGESTOES = {
    "V01": "Escolha um único separador decimal e padronize toda a coluna.",
    "V02": "Volte ao dado original e redigite o nome. No Excel, formate a coluna como Texto antes de colar.",
    "V03": "Veja se houve erro de digitação ou se são amostras diferentes que receberam o mesmo código.",
    "V04": "Preencha a célula ou, se o dado não existe, avalie se a coluna realmente deve ser obrigatória.",
    "V05": "Confira o valor no caderno de laboratório ou no equipamento. Verifique vírgula esquecida e unidade.",
    "V06": "Substitua por um número ou deixe a célula vazia (e registre o motivo em outra coluna).",
    "V07": "Revise a medida original. Se for real, mantenha e anote; se for erro, corrija na fonte.",
}


def _celula(texto: str) -> str:
    return texto.replace("|", "\\|").replace("\n", " ")


def gerar_relatorio(achados: list[Achado], total_linhas: int, nome_arquivo: str) -> str:
    erros = sum(1 for a in achados if a.severidade == "erro")
    avisos = len(achados) - erros

    linhas = [
        "# Relatório de auditoria da planilha",
        "",
        f"- Arquivo analisado: `{nome_arquivo}`",
        f"- Linhas de dados: {total_linhas}",
        f"- Total de achados: {len(achados)} (erros: {erros}, avisos: {avisos})",
        "",
        "> Este relatório aponta **suspeitas**, não verdades. A conferência final é sempre humana. "
        "O arquivo original não foi alterado.",
        "",
    ]

    if not achados:
        linhas += ["## Resultado", "", "Nenhum problema encontrado pelas verificações automáticas.", ""]
        return "\n".join(linhas)

    linhas += [
        "## Achados",
        "",
        "A coluna *Linha* é a linha da planilha (o cabeçalho é a linha 1).",
        "",
        "| Linha | Coluna | Valor | Verificação | Gravidade | Explicação |",
        "|---|---|---|---|---|---|",
    ]
    for a in achados:
        linhas.append(
            f"| {a.linha} | {_celula(a.coluna)} | `{_celula(a.valor)}` | {a.id} · {TITULOS[a.id]} | "
            f"{a.severidade} | {_celula(a.mensagem)} |"
        )

    linhas += ["", "## O que fazer", ""]
    for id_ in sorted({a.id for a in achados}):
        linhas.append(f"- **{id_} · {TITULOS[id_]}:** {SUGESTOES[id_]}")
    linhas.append("")
    return "\n".join(linhas)


# ============================================================================
# Página local de demonstração (servidor + página)
# ============================================================================

EXEMPLO = RAIZ / "data"
LIMITE_CORPO = 25 * 1024 * 1024   # bytes aceitos em um envio
LINHAS_NA_PREVIA = 300


def _decodificar(campo, descricao: str) -> bytes:
    try:
        return base64.b64decode(campo, validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise ValueError(f"Não consegui ler {descricao} enviado pelo navegador.")


def processar(corpo: dict) -> tuple[int, dict]:
    """Recebe o pedido da página e devolve (código HTTP, resposta). Não depende de rede: fácil de testar."""
    try:
        if not isinstance(corpo, dict):
            raise ValueError("Pedido inválido.")
        if corpo.get("exemplo"):
            if not (EXEMPLO / "germinacao.csv").is_file():
                raise ErroDeUso("Os arquivos de exemplo não foram encontrados na pasta data/exemplo.")
            bruto_csv = (EXEMPLO / "germinacao.csv").read_bytes()
            bruto_regras = (EXEMPLO / "regras.toml").read_bytes()
            nome, origem = "germinacao.csv (exemplo)", "exemplo"
        else:
            if not isinstance(corpo.get("csv"), str):
                raise ValueError("Nenhuma planilha foi enviada.")
            bruto_csv = _decodificar(corpo["csv"], "a planilha")
            bruto_regras = _decodificar(corpo["regras"], "o arquivo de regras") if corpo.get("regras") else None
            nome = re.split(r"[\\/]", str(corpo.get("nome") or "planilha.csv"))[-1][:100] or "planilha.csv"
            origem = "enviadas" if bruto_regras is not None else "automáticas"
    except ValueError as erro:
        return 400, {"erro": str(erro)}
    except ErroDeUso as erro:
        return 422, {"erro": str(erro)}

    try:
        tabela = ler_csv_bytes(bruto_csv)
        if bruto_regras is not None:
            regras = carregar_regras_bytes(bruto_regras)
            regras_toml = bruto_regras.decode("utf-8-sig")
        else:
            regras = inferir_regras(tabela)
            regras_toml = regras_para_toml(regras)
        ausentes = [c for c in regras["colunas"] if c not in tabela.columns]
        if ausentes:
            raise ErroDeUso(
                "As regras citam colunas que não existem na planilha: " + ", ".join(ausentes)
                + ". Colunas da planilha: " + ", ".join(tabela.columns)
            )
        achados = auditar(tabela, regras)
    except ErroDeUso as erro:
        return 422, {"erro": str(erro)}

    erros = sum(1 for a in achados if a.severidade == "erro")
    previa = tabela.head(LINHAS_NA_PREVIA)
    return 200, {
        "nome": nome,
        "regras_origem": origem,
        "total_linhas": len(tabela),
        "erros": erros,
        "avisos": len(achados) - erros,
        "achados": [dict(asdict(a), titulo=TITULOS[a.id], sugestao=SUGESTOES[a.id]) for a in achados],
        "colunas": list(tabela.columns),
        "linhas": previa.values.tolist(),
        "previa_cortada": len(tabela) > LINHAS_NA_PREVIA,
        "relatorio_md": gerar_relatorio(achados, len(tabela), nome),
        "regras_toml": regras_toml,
    }


class Manipulador(BaseHTTPRequestHandler):
    server_version = "AuditorLocal"

    def log_message(self, formato, *args):  # silencioso: não registra nomes de arquivos
        pass

    # --- respostas -----------------------------------------------------------
    def _enviar(self, status: int, tipo: str, dados: bytes):
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'",
        )
        self.end_headers()
        self.wfile.write(dados)

    def _json(self, status: int, objeto: dict):
        self._enviar(status, "application/json; charset=utf-8", json.dumps(objeto, ensure_ascii=False).encode("utf-8"))

    def _origens_permitidas(self) -> set[str]:
        porta = self.server.server_address[1]
        return {f"127.0.0.1:{porta}", f"localhost:{porta}"}

    # --- rotas ---------------------------------------------------------------
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            if self.headers.get("Host") not in self._origens_permitidas():
                return self._json(403, {"erro": "Acesso negado."})
            self._enviar(200, "text/html; charset=utf-8", PAGINA_HTML.encode("utf-8"))
        elif self.path == "/ping":
            if self.headers.get("Host") not in self._origens_permitidas():
                return self._json(403, {"erro": "Acesso negado."})
            self._json(200, {"ok": True})
        elif self.path == "/favicon.ico":
            self._enviar(204, "image/x-icon", b"")
        else:
            self._json(404, {"erro": "Página não encontrada."})

    def do_POST(self):
        permitidas = self._origens_permitidas()
        origem = self.headers.get("Origin")
        if self.headers.get("Host") not in permitidas or (
            origem is not None and origem not in {f"http://{p}" for p in permitidas}
        ):
            return self._json(403, {"erro": "Acesso negado: este endereço só aceita pedidos da própria página."})
        if self.path != "/auditar":
            return self._json(404, {"erro": "Rota não encontrada."})
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._json(415, {"erro": "Formato de envio não aceito."})
        try:
            tamanho = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self._json(400, {"erro": "Pedido inválido."})
        if tamanho <= 0 or tamanho > LIMITE_CORPO:
            return self._json(413, {"erro": "Arquivo grande demais (limite de cerca de 18 MB)."})
        try:
            corpo = json.loads(self.rfile.read(tamanho).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._json(400, {"erro": "Pedido inválido."})
        status, resposta = processar(corpo)
        self._json(status, resposta)


def criar_servidor(porta: int = 0) -> ThreadingHTTPServer:
    """Cria o servidor preso ao endereço 127.0.0.1 (só este computador acessa)."""
    return ThreadingHTTPServer(("127.0.0.1", porta), Manipulador)


def iniciar_pagina(porta: int = 8765, abrir_navegador: bool = True) -> int:
    """Abre o servidor local (só 127.0.0.1) e, se pedido, o navegador."""
    servidor = None
    for tentativa in range(porta, porta + 20):
        try:
            servidor = criar_servidor(tentativa)
            break
        except OSError:
            continue
    if servidor is None:
        print("Erro: não encontrei uma porta livre. Feche outros programas ou use --porta.", file=sys.stderr)
        return 2
    endereco = f"http://127.0.0.1:{servidor.server_address[1]}"
    print(f"Página de demonstração em: {endereco}")
    print("Seus arquivos não saem deste computador. Para encerrar, aperte Ctrl+C (ou o botão Stop do VS Code).")
    if abrir_navegador:
        threading.Timer(0.6, webbrowser.open, args=[endereco]).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nEncerrado.")
    finally:
        servidor.server_close()
    return 0


PAGINA_HTML = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Auditor de Planilhas de Bancada</title>
<style>
  :root {
    --bg: #f5f7fa; --card: #ffffff; --texto: #1b2430; --suave: #566274; --borda: #dde2ea;
    --acento: #1d5fd1; --acento-fundo: #e7effc;
    --erro: #b42318; --erro-fundo: #fdeceb;
    --aviso: #8a5a00; --aviso-fundo: #fff3d1;
    --ok: #13663f; --ok-fundo: #e5f5ec;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #11151b; --card: #1a2029; --texto: #e7ebf1; --suave: #9ba7b8; --borda: #2b3441;
      --acento: #79adff; --acento-fundo: #1a2943;
      --erro: #ff9c93; --erro-fundo: #3b1f1d;
      --aviso: #ffd37a; --aviso-fundo: #3a2f12;
      --ok: #74d9a3; --ok-fundo: #15322a;
    }
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--texto);
    font: 16px/1.55 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  }
  main { max-width: 980px; margin: 0 auto; padding: 28px 18px 60px; }
  h1 { font-size: 1.7rem; margin: 0 0 4px; }
  h2 { font-size: 1.15rem; margin: 0 0 12px; }
  .sub { color: var(--suave); margin: 0 0 14px; }
  .selo {
    display: inline-block; background: var(--ok-fundo); color: var(--ok);
    border-radius: 999px; padding: 3px 12px; font-size: .85rem; margin-bottom: 20px;
  }
  .card {
    background: var(--card); border: 1px solid var(--borda); border-radius: 14px;
    padding: 20px; margin-bottom: 18px;
  }
  .passo { color: var(--acento); font-weight: 700; margin-right: 6px; }
  #zona {
    display: block; width: 100%; user-select: none; border: 2px dashed var(--borda); border-radius: 12px;
    background: transparent; color: var(--texto); padding: 30px 16px; text-align: center;
    cursor: pointer; font: inherit;
  }
  #zona:hover, #zona.sobre, #zona:focus-visible { border-color: var(--acento); background: var(--acento-fundo); outline: none; }
  #zona strong { display: block; font-size: 1.05rem; }
  #zona span { color: var(--suave); font-size: .92rem; }
  #nome-arquivo { margin: 10px 0 0; font-weight: 600; min-height: 1.5em; }
  .linha-botoes { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 14px; }
  button.acao, button.sec {
    font: inherit; border-radius: 10px; padding: 10px 18px; cursor: pointer; border: 1px solid var(--acento);
  }
  button.acao { background: var(--acento); color: #fff; font-weight: 600; }
  button.acao:disabled { opacity: .45; cursor: not-allowed; }
  button.sec { background: transparent; color: var(--acento); }
  button:focus-visible { outline: 3px solid var(--acento); outline-offset: 2px; }
  fieldset { border: 1px solid var(--borda); border-radius: 10px; margin: 0; padding: 12px 16px; }
  legend { padding: 0 6px; font-weight: 600; }
  fieldset label { display: block; margin: 6px 0; }
  fieldset small { display: block; color: var(--suave); margin-left: 24px; }
  #erro-caixa {
    background: var(--erro-fundo); color: var(--erro); border: 1px solid var(--erro);
    border-radius: 10px; padding: 12px 16px; margin-bottom: 18px;
  }
  .resumo { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin: 12px 0 16px; }
  .num { border: 1px solid var(--borda); border-radius: 12px; padding: 12px 16px; }
  .num b { display: block; font-size: 1.8rem; line-height: 1.2; }
  .num.e b { color: var(--erro); } .num.a b { color: var(--aviso); }
  .veredito { border-radius: 10px; padding: 12px 16px; font-weight: 600; }
  .veredito.bom { background: var(--ok-fundo); color: var(--ok); }
  .veredito.ruim { background: var(--aviso-fundo); color: var(--aviso); }
  .filtros { display: flex; gap: 8px; margin: 14px 0 8px; flex-wrap: wrap; }
  .filtros button {
    font: inherit; border: 1px solid var(--borda); background: transparent; color: var(--texto);
    border-radius: 999px; padding: 4px 14px; cursor: pointer;
  }
  .filtros button[aria-pressed="true"] { background: var(--acento); border-color: var(--acento); color: #fff; }
  .rolagem { overflow: auto; max-height: 440px; border: 1px solid var(--borda); border-radius: 10px; }
  table { border-collapse: collapse; width: 100%; font-size: .92rem; }
  th, td { text-align: left; padding: 7px 10px; border-bottom: 1px solid var(--borda); vertical-align: top; }
  th { position: sticky; top: 0; background: var(--card); z-index: 1; }
  td.valor, td.num-linha { font-family: ui-monospace, Consolas, monospace; }
  .selo-gravidade { border-radius: 6px; padding: 1px 8px; font-size: .8rem; font-weight: 700; white-space: nowrap; }
  .selo-gravidade.erro { background: var(--erro-fundo); color: var(--erro); }
  .selo-gravidade.aviso { background: var(--aviso-fundo); color: var(--aviso); }
  tr.clicavel { cursor: pointer; }
  tr.clicavel:hover td { background: var(--acento-fundo); }
  td.m-erro { background: var(--erro-fundo); color: var(--erro); font-weight: 700; outline: 2px solid var(--erro); outline-offset: -2px; }
  td.m-aviso { background: var(--aviso-fundo); color: var(--aviso); font-weight: 700; outline: 2px solid var(--aviso); outline-offset: -2px; }
  tr.destaque td { animation: piscar 1.6s ease-out; }
  @keyframes piscar { from { background: var(--acento-fundo); } to { background: transparent; } }
  .nota { color: var(--suave); font-size: .9rem; margin: 10px 0 0; }
  details summary { cursor: pointer; font-weight: 600; }
  [hidden] { display: none !important; }
</style>
</head>
<body>
<main>
  <h1>Auditor de Planilhas de Bancada</h1>
  <p class="sub">Um corretor ortográfico para planilhas de laboratório: Aponta o que parece errado, em português.</p>
  <span class="selo">🔒 Tudo roda neste computador. Seus arquivos NÃO são enviados à internet.</span>

  <p id="conexao" class="nota" role="status"></p>
  <div id="erro-caixa" role="alert" hidden></div>

  <section class="card" aria-labelledby="t1">
    <h2 id="t1"><span class="passo">1</span>Escolha a planilha (CSV)</h2>
    <div id="zona" role="button" tabindex="0" aria-label="Escolher a planilha CSV">
      <strong>Arraste o arquivo CSV até aqui ou clique para escolher</strong>
      <span>No Excel: Arquivo &gt; Salvar como &gt; “CSV (separado por ponto e vírgula)”.</span>
    </div>
    <input type="file" id="arquivo" accept=".csv,.txt,text/csv" hidden>
    <p id="nome-arquivo" aria-live="polite"></p>

    <details style="margin-top:14px">
      <summary>Regras de verificação (opcional)</summary>
      <fieldset style="margin-top:10px">
        <legend>Como o programa deve decidir o que é suspeito?</legend>
        <label><input type="radio" name="modo" value="auto" checked> Regras automáticas (bom para começar)</label>
        <small>O programa descobre sozinho quais colunas são números ou texto, quais códigos não podem repetir e quais costumam estar sempre preenchidas.</small>
        <label><input type="radio" name="modo" value="arquivo"> Usar o meu arquivo de regras (.toml)</label>
        <small>Permite limites como “pH entre 0 e 14”. Dica: depois de uma auditoria automática, baixe as regras usadas, ajuste e reenvie aqui.</small>
        <input type="file" id="arquivo-regras" accept=".toml,.txt" style="margin:6px 0 0 24px" disabled>
      </fieldset>
    </details>

    <div class="linha-botoes">
      <button type="button" class="acao" id="auditar">Auditar planilha</button>
      <button type="button" class="sec" id="exemplo">Experimentar com a planilha de exemplo</button>
    </div>
  </section>

  <section id="resultado" hidden aria-live="polite">
    <div class="card">
      <h2><span class="passo">2</span>Resultado para <span id="r-nome"></span></h2>
      <div class="resumo">
        <div class="num"><b id="r-linhas">0</b>linhas analisadas</div>
        <div class="num e"><b id="r-erros">0</b>erros</div>
        <div class="num a"><b id="r-avisos">0</b>avisos</div>
      </div>
      <div id="veredito" class="veredito"></div>
      <p class="nota" id="r-regras"></p>

      <div id="bloco-achados">
        <div class="filtros" role="group" aria-label="Filtrar achados">
          <button type="button" data-f="todos" aria-pressed="true">Todos</button>
          <button type="button" data-f="erro" aria-pressed="false">Só erros</button>
          <button type="button" data-f="aviso" aria-pressed="false">Só avisos</button>
        </div>
        <div class="rolagem">
          <table>
            <thead><tr><th>Linha</th><th>Coluna</th><th>Valor</th><th>O que foi visto</th><th>Gravidade</th><th>Explicação e sugestão</th></tr></thead>
            <tbody id="tb-achados"></tbody>
          </table>
        </div>
        <p class="nota">Clique em um achado para ver a linha na planilha abaixo. A “Linha” é a da planilha (o cabeçalho é a linha 1).</p>
      </div>

      <div class="linha-botoes">
        <button type="button" class="sec" id="baixar-rel">Baixar relatório (.md)</button>
        <button type="button" class="sec" id="baixar-regras">Baixar regras usadas (.toml)</button>
      </div>
    </div>

    <div class="card">
      <h2>Sua planilha, com as suspeitas marcadas</h2>
      <div class="rolagem"><table><thead id="th-previa"></thead><tbody id="tb-previa"></tbody></table></div>
      <p class="nota" id="nota-previa"></p>
      <p class="nota">Este relatório aponta <strong>suspeitas</strong>, não verdades: A conferência final é sempre humana. A planilha original não foi alterada.</p>
    </div>
  </section>
</main>

<script>
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };
  var arquivoCsv = null, arquivoRegras = null, ultimo = null, filtro = "todos";

  function mostrarErro(msg) {
    var caixa = $("erro-caixa");
    caixa.textContent = msg; caixa.hidden = !msg;
    if (msg) caixa.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function modoArquivo() { return document.querySelector('input[name="modo"]:checked').value === "arquivo"; }

  function escolherCsv(f) {
    arquivoCsv = f || null;
    $("nome-arquivo").textContent = f ? "Arquivo escolhido: " + f.name : "";
    mostrarErro("");
    if (f && !modoArquivo()) auditar();   // regras automáticas: já audita sozinho
    else if (f) $("nome-arquivo").textContent += " (agora escolha o arquivo de regras e clique em Auditar planilha)";
  }

  // --- escolha de arquivos ---
  $("zona").addEventListener("click", function () { $("arquivo").click(); });
  $("zona").addEventListener("keydown", function (e) {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("arquivo").click(); }
  });
  // Soltar um arquivo fora da área não deve abrir o CSV no navegador (e substituir esta página).
  ["dragover", "drop"].forEach(function (ev) { window.addEventListener(ev, function (e) { e.preventDefault(); }); });
  $("arquivo").addEventListener("change", function (e) {
    escolherCsv(e.target.files[0]);
    e.target.value = "";   // permite escolher o mesmo arquivo de novo
  });
  ["dragenter", "dragover"].forEach(function (ev) {
    $("zona").addEventListener(ev, function (e) { e.preventDefault(); $("zona").classList.add("sobre"); });
  });
  ["dragleave", "drop"].forEach(function (ev) {
    $("zona").addEventListener(ev, function (e) { e.preventDefault(); $("zona").classList.remove("sobre"); });
  });
  $("zona").addEventListener("drop", function (e) {
    var arq = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if (arq) escolherCsv(arq);
  });
  document.querySelectorAll('input[name="modo"]').forEach(function (r) {
    r.addEventListener("change", function () {
      var usar = document.querySelector('input[name="modo"]:checked').value === "arquivo";
      $("arquivo-regras").disabled = !usar;
    });
  });
  $("arquivo-regras").addEventListener("change", function (e) { arquivoRegras = e.target.files[0] || null; });

  // --- envio ---
  function paraBase64(arquivo) {
    return arquivo.arrayBuffer().then(function (buf) {
      var bytes = new Uint8Array(buf), bloco = 0x8000, texto = "";
      for (var i = 0; i < bytes.length; i += bloco) {
        texto += String.fromCharCode.apply(null, bytes.subarray(i, i + bloco));
      }
      return btoa(texto);
    });
  }

  function enviar(corpo) {
    mostrarErro("");
    $("auditar").disabled = true; $("exemplo").disabled = true;
    $("conexao").textContent = "Auditando…";
    return fetch("/auditar", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corpo)
    }).then(function (r) {
      return r.json().then(function (dados) {
        if (!r.ok) throw new Error(dados.erro || "Não foi possível auditar a planilha.");
        return dados;
      });
    }).then(mostrarResultado).catch(function (e) {
      if (e instanceof TypeError) {
        mostrarErro("Não consegui falar com o programa. Ele ainda está rodando no terminal? Se não, rode \"python auditor.py --web\" de novo e abra o endereço mostrado lá.");
      } else {
        mostrarErro(e.message || "Não foi possível auditar a planilha.");
      }
    }).then(function () { $("exemplo").disabled = false; $("auditar").disabled = false; verConexao(); });
  }

  function auditar() {
    if (!arquivoCsv) { mostrarErro("Escolha primeiro uma planilha CSV (clique ou arraste o arquivo na área acima) ou use a planilha de exemplo."); return; }
    var usarArquivo = modoArquivo();
    if (usarArquivo && !arquivoRegras) { mostrarErro("Escolha o arquivo de regras (.toml) ou volte para as regras automáticas."); return; }
    var tarefas = [paraBase64(arquivoCsv), usarArquivo ? paraBase64(arquivoRegras) : Promise.resolve(null)];
    return Promise.all(tarefas).then(function (r) {
      return enviar({ nome: arquivoCsv.name, csv: r[0], regras: r[1] });
    }).catch(function (e) { mostrarErro("Não consegui ler o arquivo escolhido: " + (e && e.message ? e.message : e)); });
  }
  $("auditar").addEventListener("click", auditar);

  function verConexao() {
    fetch("/ping").then(function (r) {
      $("conexao").textContent = r.ok ? "● Conectado ao programa que está rodando neste computador." : "⚠ O programa respondeu com erro.";
    }).catch(function () {
      $("conexao").textContent = "⚠ Sem conexão com o programa. Ele ainda está aberto no terminal?";
    });
  }
  window.addEventListener("error", function (e) { mostrarErro("Erro inesperado na página: " + (e.message || "veja o console do navegador (F12).")); });
  verConexao();
  $("exemplo").addEventListener("click", function () { enviar({ exemplo: true }); });

  // --- exibição ---
  function el(tag, texto, classe) {
    var e = document.createElement(tag);
    if (texto !== undefined && texto !== null) e.textContent = texto;
    if (classe) e.className = classe;
    return e;
  }

  function mostrarResultado(d) {
    ultimo = d;
    $("resultado").hidden = false;
    $("r-nome").textContent = d.nome;
    $("r-linhas").textContent = d.total_linhas;
    $("r-erros").textContent = d.erros;
    $("r-avisos").textContent = d.avisos;
    var total = d.erros + d.avisos, v = $("veredito");
    v.className = "veredito " + (total ? "ruim" : "bom");
    v.textContent = total
      ? total + (total === 1 ? " ponto merece" : " pontos merecem") + " conferência."
      : "Nenhum problema encontrado pelas verificações automáticas.";
    var origem = { "exemplo": "regras do exemplo", "enviadas": "o seu arquivo de regras", "automáticas": "regras automáticas" }[d.regras_origem];
    $("r-regras").textContent = "Regras usadas: " + origem + ".";
    $("bloco-achados").hidden = total === 0;
    filtro = "todos";
    document.querySelectorAll(".filtros button").forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.f === "todos")); });
    desenharAchados();
    desenharPrevia();
    $("resultado").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function desenharAchados() {
    var tb = $("tb-achados"); tb.textContent = "";
    ultimo.achados.filter(function (a) { return filtro === "todos" || a.severidade === filtro; }).forEach(function (a) {
      var tr = el("tr", null, "clicavel");
      tr.appendChild(el("td", a.linha, "num-linha"));
      tr.appendChild(el("td", a.coluna));
      tr.appendChild(el("td", a.valor, "valor"));
      tr.appendChild(el("td", a.id + " · " + a.titulo));
      var g = el("td"); g.appendChild(el("span", a.severidade, "selo-gravidade " + a.severidade)); tr.appendChild(g);
      var ex = el("td"); ex.appendChild(el("div", a.mensagem));
      var sug = el("div", "Sugestão: " + a.sugestao, "nota"); ex.appendChild(sug); tr.appendChild(ex);
      tr.addEventListener("click", function () {
        var alvo = document.getElementById("linha-" + a.linha);
        if (!alvo) return;
        alvo.scrollIntoView({ behavior: "smooth", block: "center" });
        alvo.classList.remove("destaque"); void alvo.offsetWidth; alvo.classList.add("destaque");
      });
      tb.appendChild(tr);
    });
  }

  document.querySelectorAll(".filtros button").forEach(function (b) {
    b.addEventListener("click", function () {
      filtro = b.dataset.f;
      document.querySelectorAll(".filtros button").forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
      desenharAchados();
    });
  });

  function desenharPrevia() {
    var marcas = {};  // "linha|coluna" -> {classe, texto}
    ultimo.achados.forEach(function (a) {
      var chave = a.linha + "|" + a.coluna, atual = marcas[chave];
      var texto = a.id + ": " + a.mensagem;
      if (!atual) marcas[chave] = { classe: a.severidade, texto: texto };
      else { atual.texto += "\n" + texto; if (a.severidade === "erro") atual.classe = "erro"; }
    });
    var cab = $("th-previa"); cab.textContent = "";
    var trc = el("tr"); trc.appendChild(el("th", "Linha"));
    ultimo.colunas.forEach(function (c) { trc.appendChild(el("th", c)); });
    cab.appendChild(trc);
    var corpo = $("tb-previa"); corpo.textContent = "";
    ultimo.linhas.forEach(function (linha, i) {
      var n = i + 2, tr = el("tr"); tr.id = "linha-" + n;
      tr.appendChild(el("td", n, "num-linha"));
      linha.forEach(function (valor, j) {
        var td = el("td", valor === "" ? "" : valor), m = marcas[n + "|" + ultimo.colunas[j]];
        if (m) { td.className = "m-" + m.classe; td.title = m.texto; if (valor === "") td.textContent = "(vazio)"; }
        tr.appendChild(td);
      });
      corpo.appendChild(tr);
    });
    $("nota-previa").textContent = ultimo.previa_cortada
      ? "Mostrando as primeiras " + ultimo.linhas.length + " linhas. O relatório baixado inclui todos os achados."
      : "Passe o mouse em cima de uma célula marcada para ver a explicação.";
  }

  // --- downloads (feitos no próprio navegador) ---
  function baixar(nome, texto, tipo) {
    var url = URL.createObjectURL(new Blob([texto], { type: tipo }));
    var a = document.createElement("a"); a.href = url; a.download = nome;
    document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }
  $("baixar-rel").addEventListener("click", function () { if (ultimo) baixar("relatorio.md", ultimo.relatorio_md, "text/markdown;charset=utf-8"); });
  $("baixar-regras").addEventListener("click", function () { if (ultimo) baixar("regras.toml", ultimo.regras_toml, "text/plain;charset=utf-8"); });
})();
</script>
</body>
</html>
"""


# ============================================================================
# Linha de comando
# ============================================================================

def _criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python auditor.py",
        description="Audita uma planilha CSV de laboratório e gera um relatório em português.",
    )
    parser.add_argument("csv", nargs="?", help="planilha CSV a ser analisada")
    parser.add_argument("--regras", help="arquivo TOML com as regras de cada coluna")
    parser.add_argument("--saida", default="relatorio.md", help="arquivo do relatório (padrão: relatorio.md)")
    parser.add_argument("--web", action="store_true", help="abre a página de demonstração no navegador")
    parser.add_argument("--porta", type=int, default=8765, help="porta local da página (padrão: 8765)")
    parser.add_argument("--sem-navegador", action="store_true", help="não abre o navegador automaticamente")
    return parser


def _executar(args) -> int:
    if args.web:
        return iniciar_pagina(args.porta, not args.sem_navegador)
    if not args.csv or not args.regras:
        raise ErroDeUso(
            "informe a planilha e o arquivo de regras. Exemplo: "
            "python auditor.py dados.csv --regras regras.toml"
        )

    tabela = ler_csv(args.csv)
    regras = carregar_regras(args.regras)

    ausentes = [c for c in regras["colunas"] if c not in tabela.columns]
    if ausentes:
        raise ErroDeUso(
            "as regras citam colunas que não existem na planilha: "
            + ", ".join(ausentes)
            + ". Colunas da planilha: "
            + ", ".join(tabela.columns)
        )

    saida = Path(args.saida)
    if saida.resolve() == Path(args.csv).resolve() or saida.resolve() == Path(args.regras).resolve():
        raise ErroDeUso("o arquivo de saída não pode ser o mesmo da planilha ou das regras.")

    achados = auditar(tabela, regras)
    texto = gerar_relatorio(achados, len(tabela), Path(args.csv).name)
    try:
        saida.write_text(texto, encoding="utf-8")
    except OSError:
        raise ErroDeUso(f"não consegui gravar o relatório em: {saida}")

    erros = sum(1 for a in achados if a.severidade == "erro")
    print(f"Auditoria concluída: {len(achados)} achados (erros: {erros}, avisos: {len(achados) - erros}).")
    print(f"Relatório salvo em: {saida}")
    return 1 if achados else 0


def main(argv=None) -> int:
    args = _criar_parser().parse_args(argv)
    try:
        return _executar(args)
    except ErroDeUso as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
