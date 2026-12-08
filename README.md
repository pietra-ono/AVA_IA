# Auditor de Planilhas de Bancada

**Um corretor ortográfico para planilhas de laboratório.**
Você entrega uma planilha CSV; o programa devolve um relatório em português apontando, linha por linha, o que parece errado (vírgula e ponto misturados, nomes de genes que o Excel transformou em datas, códigos repetidos, valores impossíveis etc.). **Ele nunca altera a sua planilha.**

> Projeto Final da disciplina de Desenvolvimento de Projetos com IA (Unesp) · Trilha de Pesquisa.
> Todos os dados deste repositório são **inventados** (sintéticos).

## O que ele verifica

| ID | O que procura |
|---|---|
| V01 | Vírgula e ponto decimal misturados na mesma coluna |
| V02 | Valores que parecem datas (ex.: `2-Sep`), sinal de que o Excel alterou um nome |
| V03 | Identificadores repetidos |
| V04 | Células vazias em colunas obrigatórias |
| V05 | Números fora da faixa aceitável (ex.: pH 45) |
| V06 | Texto onde deveria haver número |
| V07 | Valores muito distantes do restante do grupo (aviso) |

A descrição completa está em [`docs/specs/project_spec.md`](docs/specs/project_spec.md).

## Arquivos do projeto

```
auditor.py                 o programa inteiro (verificações, relatório, linha de comando e página)
requirements.txt           dependências (pandas e pytest)
README.md                  este guia
AGENTS.md                  regras para agentes de IA (escopo e proteção de dados)
docs/specs/project_spec.md especificação do projeto
tests/test_auditor.py      testes automatizados (dados sintéticos)
data/germinacao.csv        planilha de exemplo (inventada, com erros plantados)
data/regras.toml           regras da planilha de exemplo
```

## Como rodar no Visual Studio Code

**Antes de tudo, instale:** [Python 3.11 ou mais novo](https://www.python.org/downloads/) (no Windows, marque **"Add python.exe to PATH"**) e o [Visual Studio Code](https://code.visualstudio.com/) (ícone azul), com a extensão **Python** da Microsoft.

1. **Extraia** o `.zip` e, no VS Code, use **File > Open Folder** na pasta que contém o `auditor.py`.
2. Abra o terminal: **Terminal > New Terminal**.
3. Instale as dependências:

   **Windows (PowerShell):**
   ```
   py -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
   Se aparecer erro de "execução de scripts desabilitada", rode antes: `Set-ExecutionPolicy -Scope Process Bypass`

   **macOS / Linux:**
   ```
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
4. **Rode o exemplo:**
   ```
   python auditor.py data/germinacao.csv --regras data/regras.toml --saida relatorio.md
   ```
   Resultado esperado: `Auditoria concluída: 8 achados (erros: 7, avisos: 1).`
   Abra o `relatorio.md` e aperte `Ctrl+Shift+V` (Mac: `Cmd+Shift+V`) para vê-lo formatado.
5. **Rode os testes:**
   ```
   pytest
   ```

Se `python` não funcionar no Windows, use `py`.

## Página de demonstração (arrastar e soltar)

```
python auditor.py --web
```

O navegador abre em `http://127.0.0.1:8765`. Arraste o CSV (ou clique na área para escolher): com as regras automáticas, a auditoria já roda sozinha. Veja o resumo, os achados e a sua planilha com as células suspeitas marcadas. Sem planilha à mão, use **"Experimentar com a planilha de exemplo"**. Para encerrar: `Ctrl+C` no terminal.

- **Privacidade:** o servidor só aceita conexões do seu próprio computador. Nenhum arquivo vai para a internet.
- **Regras automáticas:** sem arquivo de regras, o programa descobre sozinho os tipos das colunas e quais códigos não podem repetir. Para limites como "pH de 0 a 14", baixe as regras usadas (botão na página), edite e reenvie.

## Usando com a sua própria planilha

1. No Excel, salve como **"CSV (separado por ponto e vírgula)"** ou "CSV UTF-8".
2. Use a página acima, ou na linha de comando copie `data/regras.toml` e adapte (um bloco `[colunas.nome_da_coluna]` por coluna: `tipo` texto ou numero, `obrigatoria`, `unica`, `min` e `max`) e rode:
   ```
   python auditor.py minha_planilha.csv --regras minhas_regras.toml
   ```

**Códigos de saída:** `0` = nenhum problema; `1` = problemas encontrados; `2` = erro de uso (arquivo ausente, regras inválidas etc.).
No depurador do VS Code (F5), o código `1` aparece como `SystemExit: 1`: é esperado, não é um erro do programa.

## Uso de IA, privacidade e limites

- **IA como ferramenta de desenvolvimento:** um assistente de IA ajudou no planejamento da especificação, na geração do código e dos testes e na revisão, guiado por `AGENTS.md`.
- **IA como componente da solução:** não. As verificações são regras claras e estatística simples (mediana e MAD), de propósito, para que cada resultado seja explicável. Nenhum modelo foi treinado.
- **Validação do código gerado por IA:** o código foi lido e entendido pelo responsável, coberto por testes automatizados e executado com casos extras.
- **Privacidade (LGPD):** o repositório contém apenas dados sintéticos; nenhum dado pessoal, sensível ou confidencial. O programa não usa internet e o relatório mostra só o nome do arquivo, não o caminho.
- **Limites:** o relatório aponta *suspeitas*. A decisão final sobre cada valor é humana.
