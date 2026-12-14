# Critério editorial

Os prompts dos curadores já trazem isto. Use esta página só para explicar uma decisão ao usuário ou para
escrever o `ajustes.json` da fase `adjust`.

## Um bom corte
1. **Entrada limpa**: começa na primeira frase indispensável. Sem cumprimento, "amém", hesitação ou preparação.
   Mas mantém a pergunta ou premissa sem a qual a resposta não faz sentido.
2. **Saída completa**: inclui a conclusão e a ressalva essencial. Termina antes do próximo assunto, nunca no meio da frase.
3. **Autonomia**: quem nunca viu o vídeo entende. Sem "isso", "ele", "como eu disse" sem referência dentro do corte.
4. **Uma ideia** por corte; dois cortes não entregam a mesma conclusão.
5. **Fidelidade**: título, hook e copy não prometem mais do que a fala entrega. Negação, número e ressalva intactos.
6. **Culto/pregação**: preserve a aplicação da passagem, não só a leitura.

## O tema não é critério
Avalie a estrutura, nunca o assunto. Tema delicado, polêmico, político ou opinião forte não é motivo para
deixar de propor, rejeitar ou suavizar um corte. Quem decide o que publica é o usuário; rejeitados continuam
visíveis no painel para ele decidir.

## Antes de descartar, tente salvar
Recuar o início para pegar a premissa, estender o fim até fechar a ideia, ou juntar dois candidatos vizinhos
quando um só fecha no outro. Falta de contexto na janela inicial pede outra janela, não descarte direto.

## Exemplos reais (decisões do usuário em projetos anteriores)
- Começos encurtados em 5 a 14 s em vários cortes: teste sempre uma abertura mais direta.
- Um corte estendido até o fim do vizinho porque a reflexão só fechava ali; o vizinho saiu do lote.
- Candidatos rejeitados recuperados depois de redefinir as bordas.

## Quantidade
Há um mínimo, nunca um máximo: piso de 20 cortes por hora de fala (ou o mínimo pedido no briefing), dividido entre as
partes do vídeo. Todo trecho que passa no critério entra. Se uma parte não chega ao mínimo, vêm só os que passam:
nunca invente corte fraco para bater número. Além do lote comum, há sempre 3 destaques (repórter, narrador, provocador), escolhidos por autores
independentes.

## Bordas na fase `adjust`
`ajustes.json` = `[{"id": "<corte>", "expected_version": <versão atual>, "start": <s>, "end": <s>}]`, tempos em
segundos da fonte, só os lados que mudam. Tire os tempos de `CF evidence window ... --words` (o "start" da primeira
palavra / o "end" da última). O `evidence apply` ainda encaixa na pausa acústica mais próxima.
