# Bateria de enquadramento — antes e depois

17 cortes que o usuário mandou corrigir (culto 30, 31; Kenya 04, 05, 06, 27; Mestre Gil 16; Renan 01, 04, 09, 14,
19, 25; Vinicius 06, 08, 10, 15). Placar sem render, nos proxies: `python -m clipforge.framing_bench run --jobs <jobs>`.

| etapa (cumulativa)                        | certo | plano aberto | trocas erradas | terço (Gil 16) |
|-------------------------------------------|------:|-------------:|---------------:|---------------:|
| antes (motor 2)                           | 84,8% | 77,8%        | 30             | 0%             |
| boca (região da boca, larga para perfil)  | 86,6% | 80,8%        | 26             | 0%             |
| + voz (boca acompanhando o áudio)         | 86,2% | 80,2%        | 26             | — desligada    |
| + só o que fica no corte editado          | 86,7% | 81,0%        | 24             | 0%             |
| + troca só depois de 1,2 s                | 88,0% | 83,2%        | 17             | 0%             |
| + figurantes, pessoa principal no palco, olhar | 91,6% | 86,5%   | 13             | 17,9%          |

Culto 30 (pregador andando entre a banda): 54% → 83,5%, trocas erradas 4 → 0.
Culto 31 (entrevista no meio do povo): 86,9%, trocas erradas 1 (era 86,9% / 1).

O que não melhorou e por quê:
- "voz": o áudio do podcast é uma mistura só; sem separar quem fala (diarização) a correlação boca × energia não
  ajudou. Não há modelo de diarização nem de pontos do rosto instalado; não baixei nenhum.
- "olhar": sem modelo de pontos do rosto, o lado do olhar é estimado pelo espaço que a câmera deixa na frente da
  pessoa. Melhora pouco o terço no Gil 16 (0% → 17,9%).
- Renan 01/09/25 e Vinicius 08 seguem os piores (62–77% no plano aberto): perguntas curtas do host no meio da fala do
  convidado.
