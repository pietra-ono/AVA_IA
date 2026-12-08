# AGENTS.md: instruções para agentes de IA neste repositório

Este arquivo diz a qualquer agente de IA (assistente de código, chat, etc.) **o que pode e o que não pode** fazer neste projeto. Ele existe para limitar o escopo, proteger dados e manter o trabalho verificável.

## 1. O que é este projeto

O **Auditor de Planilhas de Bancada** lê uma planilha CSV de laboratório e um arquivo de regras, e gera um relatório em português apontando erros comuns (decimal misto, nomes de genes convertidos em datas, IDs duplicados, valores impossíveis etc.).

A fonte da verdade é `docs/specs/project_spec.md`. **Leia a spec antes de qualquer alteração.** Se algo pedido contradiz a spec, pare e pergunte.

## 2. Limites de escopo

Pode:
- implementar as verificações V01 a V07 descritas na spec;
- escrever e melhorar testes em `tests/`;
- melhorar mensagens, `README.md` e documentação;
- manter a página local de demonstração (seção "Página local" de `auditor.py`);
- sugerir refatorações pequenas, explicando cada uma.

Não pode (sem autorização explícita do responsável):
- adicionar funcionalidades fora da spec (site hospedado na internet, banco de dados, leitura de `.xlsx`, treino de modelos);
- alterar, mover ou apagar o arquivo CSV de entrada do usuário (a ferramenta é somente leitura sobre os dados);
- acessar a internet, chamar APIs externas ou instalar dependências além das de `requirements.txt`;
- fazer o servidor da página escutar fora de `127.0.0.1` ou enviar dados da planilha para qualquer lugar;
- dividir o código em vários arquivos ou criar arquivos extras (configurações, scripts, cópias) sem autorização;
- mudar os critérios de aceite para fazer um teste passar.

## 3. Proteção de dados (obrigatório)

- Usar **somente dados sintéticos**, como `data/germinacao.csv`.
- **Nunca** colocar no repositório, em testes, em prompts ou em exemplos: dados pessoais, dados de pesquisa não publicados, resultados reais de laboratório, credenciais, chaves de API ou caminhos de computadores pessoais.
- Se o usuário colar dados que pareçam reais ou sensíveis, o agente deve avisar e **não** reutilizá-los em nenhum arquivo.
- Em conformidade com a LGPD, o projeto não coleta nem armazena dados pessoais.

## 4. Como trabalhar (fluxo)

1. Ler `docs/specs/project_spec.md`.
2. Escrever primeiro o teste que descreve o comportamento (um critério de aceite por vez).
3. Implementar o mínimo para o teste passar.
4. Rodar `pytest` e mostrar o resultado.
5. Explicar em poucas linhas o que mudou e por quê.

Mudanças pequenas e incrementais: uma verificação por vez.

## 5. Padrões de código

- Python 3.11+, código simples e legível, funções curtas com uma responsabilidade.
- Nomes e mensagens ao usuário em português; nomes de funções podem ser em português sem acento.
- Cada verificação é uma função pura em `auditor.py` (seção "Verificações V01 a V07"), que recebe dados e devolve uma lista de achados.
- O projeto é mantido **mínimo de propósito**: o código vive em um único arquivo (`auditor.py`) e os testes em `tests/test_auditor.py`. Não criar arquivos novos sem necessidade.
- Sem dependências além de `pandas` e `pytest`.
- Comentários explicam o "porquê", não o "o quê".

## 6. Comandos úteis

```
pip install -r requirements.txt
pytest -q
python auditor.py data/germinacao.csv --regras data/regras.toml
python auditor.py --web       # página local de demonstração
```

## 7. Skills (rotinas reutilizáveis)

**Skill "nova-verificacao"**: ao adicionar uma verificação:
1. Registrar o ID e a regra na spec.
2. Criar o teste com uma mini-planilha sintética (caso com erro e caso sem erro).
3. Implementar a função.
4. Atualizar o relatório e o `README.md`.

**Skill "revisar-codigo-gerado"**: antes de aceitar qualquer código escrito por IA:
1. Ler o código por inteiro e entender cada linha.
2. Conferir se atende à spec e não faz nada fora dela.
3. Rodar os testes e também um caso extra inventado pelo responsável.
4. Registrar no histórico de commits que houve apoio de IA.

## 8. Transparência e limites da automação

- O uso de IA neste projeto é declarado no `README.md` e no vídeo.
- O agente **sugere**; o responsável humano **decide e valida**.
- A ferramenta aponta suspeitas, não prova erros: o relatório sempre deve deixar claro que a conferência final é humana.
- Em caso de dúvida, o agente deve perguntar em vez de supor.
