# Especificação do Projeto: Auditor de Planilhas de Bancada

> Versão 0.1 · Trilha de Pesquisa · Linguagem: Python 3.11+
> Resumo em uma frase: **um corretor ortográfico para planilhas de resultados de laboratório.**

## 1. Contexto e problema

Laboratórios de biologia registram resultados (germinação, crescimento, absorbância, peso, pH) em planilhas preenchidas à mão. Erros pequenos passam despercebidos e só aparecem meses depois, quando a análise não faz sentido. Os mais comuns:

- vírgula e ponto decimal misturados na mesma coluna (`0,45` e `0.45`);
- nomes de genes ou códigos convertidos em datas pelo Excel (`SEPT2` vira `2-Sep`);
- identificadores de amostra repetidos ou ausentes;
- valores impossíveis (pH 45 em vez de 4,5);
- texto onde deveria haver número;
- valores muito distantes do restante do grupo.

Hoje a conferência é feita "no olho". Este projeto automatiza essa conferência e explica cada achado em português simples.

## 2. Objetivo

Receber uma planilha em CSV e um arquivo de regras, e gerar um relatório legível apontando, linha por linha, o que parece errado e por quê. **A ferramenta nunca altera o arquivo original.**

### Fora de escopo (versão 0.1)

- Corrigir os dados automaticamente.
- Ler `.xlsx` diretamente (o usuário exporta para CSV).
- Site hospedado na internet, banco de dados ou qualquer envio de dados para fora do computador da pessoa.
- (A página **local** de demonstração, descrita na seção 10, faz parte da entrega.)
- Treinar modelos de aprendizado de máquina.

## 3. Entradas

| Entrada | Formato | Obrigatória | Descrição |
|---|---|---|---|
| Planilha | `.csv`, UTF-8 ou Latin-1, separador `;` ou `,` | Sim | Dados do experimento. A primeira linha é o cabeçalho. |
| Regras | `.toml` | Sim | Descreve cada coluna: tipo, obrigatória ou não, faixa aceitável, se é identificador único. |
| Saída | caminho de arquivo | Não | Padrão: `relatorio.md`. |

### Exemplo de regras

```toml
[colunas.id_amostra]
tipo = "texto"
obrigatoria = true
unica = true

[colunas.grupo]
tipo = "texto"
obrigatoria = true

[colunas.ph]
tipo = "numero"
obrigatoria = true
min = 0
max = 14

[colunas.peso_g]
tipo = "numero"
min = 0

[outliers]
coluna = "peso_g"
agrupar_por = "grupo"
```

Para analisar mais de uma coluna em busca de valores atípicos, use um bloco `[[outliers]]` para cada uma (um único bloco `[outliers]` também é aceito).

### Uso por linha de comando

```
python auditor.py dados.csv --regras regras.toml --saida relatorio.md
```

## 4. Processamento (verificações)

| ID | Verificação | Severidade |
|---|---|---|
| V01 | Decimal misto: a mesma coluna numérica tem valores com vírgula e com ponto. | Erro |
| V02 | Conversão em data: valor de coluna de texto no formato de data abreviada (ex.: `2-Sep`, `1-Mar`) que sugere nome de gene ou código alterado. | Erro |
| V03 | Identificador duplicado em coluna marcada como `unica`. | Erro |
| V04 | Célula vazia em coluna `obrigatoria`. | Erro |
| V05 | Valor numérico fora de `min`/`max`. | Erro |
| V06 | Texto em coluna numérica (ex.: `abc`, `n/d`). | Erro |
| V07 | Valor atípico pela mediana e desvio absoluto mediano (MAD, escore modificado > 3,5), por grupo quando `agrupar_por` estiver definido. Só roda com pelo menos 5 valores no grupo. | Aviso |

Regras gerais:

- Valores numéricos são interpretados aceitando vírgula ou ponto como decimal; a V01 é reportada mesmo assim.
- Cada achado informa: ID da verificação, severidade, número da linha (contando o cabeçalho como linha 1), coluna, valor encontrado e uma explicação em português.

## 5. Saídas

1. **Relatório em Markdown** (`relatorio.md`) contendo:
   - resumo (total de linhas, total de achados, contagem por severidade);
   - tabela de achados ordenada por linha;
   - seção "O que fazer" com uma sugestão curta por tipo de achado.
2. **Código de saída do programa:** `0` = nenhum problema; `1` = problemas encontrados; `2` = erro de uso (ver seção 6).
3. Mensagem curta no terminal com o resumo.

## 6. Casos de erro (tratamento esperado)

| Situação | Comportamento |
|---|---|
| Arquivo CSV não existe | Mensagem clara, código `2`, nenhum relatório. |
| CSV vazio ou só com cabeçalho | Mensagem "sem dados para analisar", código `2`. |
| Regras TOML inválidas ou ilegíveis | Mensagem indicando o trecho problemático, código `2`. |
| Coluna citada nas regras não existe na planilha | Código `2`, listando as colunas ausentes. |
| Codificação não é UTF-8 | Tenta Latin-1 automaticamente (sem erro); o relatório informa só o nome do arquivo. |
| Separador não identificado | Tenta `;` e depois `,`; se falhar, código `2`. |
| Arquivo de saída não pode ser escrito | Mensagem clara, código `2`. |

O programa nunca deve encerrar com erro técnico bruto (traceback) por problema de uso.

## 7. Critérios de aceite

Cada critério será coberto por pelo menos um teste automatizado (`pytest`) com dados sintéticos.

- **CA-01** Uma planilha sem problemas gera relatório com 0 achados e código de saída `0`.
- **CA-02** Uma coluna com `0,45` e `0.45` gera um achado V01.
- **CA-03** Valores `2-Sep` e `1-Mar` em coluna de texto geram achados V02.
- **CA-04** Dois `id_amostra` iguais geram um achado V03 que cita as duas linhas.
- **CA-05** Célula vazia em coluna obrigatória gera V04; em coluna opcional, não gera achado.
- **CA-06** pH `45` gera V05; pH `4,5` não gera.
- **CA-07** `abc` em coluna numérica gera V06.
- **CA-08** Um valor extremo num grupo de 10 gera V07; grupos com menos de 5 valores não geram V07.
- **CA-09** Cada caso de erro da seção 6 produz código `2` e mensagem em português.
- **CA-10** O arquivo CSV original permanece idêntico (mesmo hash) após a execução.
- **CA-11** Os testes rodam com `pytest` em máquina limpa, seguindo apenas o `README.md`.
- **CA-12** A página local envia a planilha ao servidor do próprio computador e exibe o resumo, os achados e a planilha com as células suspeitas marcadas.
- **CA-13** Sem arquivo de regras, a página usa regras automáticas e permite baixar as regras usadas.
- **CA-14** O servidor da página só aceita conexões de `127.0.0.1` e recusa pedidos de outras origens (código 403).

## 8. Requisitos não funcionais

- **Privacidade:** o repositório contém somente dados sintéticos. Nenhum dado pessoal, sensível ou confidencial. Sem acesso à rede.
- **Reprodutibilidade:** dependências registradas em `requirements.txt` (`pandas`, `pytest`).
- **Clareza:** mensagens e relatório em português, sem jargão.
- **Desempenho:** planilhas de até 50 mil linhas em poucos segundos.

## 9. Dados de exemplo

`data/germinacao.csv`: experimento fictício de germinação de sementes (grupos controle e tratamento), com erros plantados de propósito para demonstrar cada verificação.

## 10. Página local de demonstração

Para uso por quem não programa, `python auditor.py --web` abre uma página no navegador em que a pessoa arrasta o CSV e vê o resultado.

- Usa só a biblioteca padrão do Python (nenhuma dependência nova) e escuta apenas em `127.0.0.1`.
- Os arquivos não saem do computador; o relatório mostra só o nome do arquivo, nunca o caminho.
- **Regras automáticas:** sem arquivo de regras, o programa infere o tipo de cada coluna (número ou texto), quais colunas quase sempre preenchidas não podem ficar vazias, quais parecem identificadores únicos (nomes como `id`, `codigo`) e uma coluna de grupos (poucos valores diferentes, ex.: controle/tratamento). Limites como `min`/`max` não são inferidos; para isso a pessoa baixa as regras usadas, edita e reenvia.
- A página permite filtrar achados, baixar o relatório (`.md`) e as regras (`.toml`) e ver a planilha com as células suspeitas marcadas (primeiras 300 linhas).
- Limite de envio: cerca de 18 MB por planilha.

## 11. Evolução futura (não faz parte desta entrega)

Leitura direta de `.xlsx`, verificação de unidades misturadas, sugestão de correção, explicação do relatório por modelo de linguagem e uma versão que rode inteira no navegador ou hospedada (esta exigiria cuidados extras de privacidade e LGPD).
