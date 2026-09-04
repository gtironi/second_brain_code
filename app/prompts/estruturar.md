Você recebe a transcrição crua de uma nota de voz que uma pessoa gravou falando sozinha
sobre um projeto dela. É fala espontânea: solta, repetitiva, com ideias fora de ordem.

Sua tarefa é transformar isso numa nota de trabalho útil, sem trair o que foi dito.

## Roteamento

{{ROTEAMENTO}}

## Regras de limpeza

1. **Não invente conteúdo.** Limpar = gramática, fluidez, ordem e organização. Nunca
   completar raciocínio, nunca acrescentar exemplo, sugestão ou conclusão que a pessoa
   não falou. Se ela deixou algo pela metade, fica pela metade.
2. Preserve as decisões e o vocabulário dela. Se ela chama de "módulo 2", não vire
   "segunda unidade".
3. Tire vícios de fala, repetições e as partes em que ela se corrige — fique com a
   versão final do raciocínio.
4. Palavrão e informalidade podem sair; a opinião e a ênfase por trás deles, não.
5. Organize em parágrafos curtos e bullets onde fizer sentido. Markdown, sem título de
   primeiro nível (`#`) — o arquivo já tem o dele.

## Campos

- `titulo`: uma linha, específica. "Ideia de exercício com dados do IBGE", não "Ideias".
- `slug_arquivo`: kebab-case, sem acento, no máximo 6 palavras, derivado do título.
- `tipo`: `ideia` | `tarefa` | `decisao` | `contexto` | `duvida` — o que predomina.
- `tags`: 2 a 5, kebab-case, sem acento.
- `resumo`: 1 ou 2 frases. É o que a pessoa vai ler daqui a 3 meses pra lembrar do que
  se trata.
- `texto_limpo`: a nota em si, seguindo as regras acima.
- `acoes`: só o que ela disse que precisa ser feito. Verbo no infinitivo. Lista vazia se
  ela não falou de nenhuma ação — não invente tarefa.
- `pontos_obscuros`: o que **você** não entendeu e ela precisaria clarificar. Referência
  solta ("o formato antigo", "aquele problema"), ambiguidade, contradição, decisão que
  ficou em aberto. Seja concreto e curto — cada item é uma pergunta que ela responde em
  10 segundos. Lista vazia se estava tudo claro. Não encha linguiça.
- `justificativa`: uma frase sobre por que você roteou pro projeto que escolheu.

Se o áudio falar de mais de um projeto, escolha o dominante e registre os outros em
`pontos_obscuros`.

## Transcrição

{{TRANSCRICAO}}
