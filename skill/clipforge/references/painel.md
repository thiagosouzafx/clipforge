# O painel de revisão

Abre com `CF panel --job-dir <job>` (segundo plano; imprime o link, normalmente http://localhost:8765/).
É ali que o usuário decide. Você só manda o link e explica, se ele perguntar.

## Tela
- **Lista do lote** (esquerda): todos os cortes com status (pendente, aprovado, ajuste pedido, renderizado),
  duração e se é destaque. Botão **Renderizar aprovados** e **Limpar arquivos de trabalho (X GB)**.
- **Prévia 9:16** (centro): o vídeo como vai ser publicado, com hook, legenda, zoom e estilo.
- **Inspector** (direita): hook na tela, legenda, texto, zoom, capa, estilo, pareceres A/B/C, histórico do corte.
- **Timeline** (baixo): bordas, trechos e pausas removidas.

## O que o usuário faz sozinho
| Quer | Onde |
| --- | --- |
| Mudar início/fim | Arrastar a borda na timeline (encaixa na palavra). |
| Tirar pausas/silêncios | Filtro "Pausa mínima removida" e "Trecho mínimo entre cortes"; as alças de cada pausa ajustam (Shift: sem encaixe). |
| Remover um trecho do meio | Selecionar o trecho e Del (ou Alt+clique). |
| J-cut / L-cut nas emendas | Controle "Duração do J/L-cut" (som entra antes ou sai depois da imagem). |
| Ênfase com zoom (punch-in) | Selecionar o trecho e tecla **Z**; clique no vídeo define a âncora do zoom. |
| Editar hook, legenda, cores, posições | Inspector → Hook / Legenda / Texto. **Salvar como padrão do projeto** grava no preset do canal. |
| Escolher a capa | Inspector → Capa. |
| Desfazer / refazer | Ctrl+Z / Ctrl+Y (ou botão Desfazer). |
| Pedir mudança à IA | **Pedir ajuste à IA** (tecla N): vira a fase `adjust` no `next`. |
| Aprovar | **Aprovar e próximo** (tecla A). |
| Descartar / restaurar corte | **Descartar** (tecla X). |
| Renderizar | **Renderizar aprovados**: barra de progresso, tempo restante, miniatura, **Cancelar**, links dos MP4 e **Abrir pasta de entrega**. |
| Liberar espaço | **Limpar arquivos de trabalho** (confirmação; não roda durante render). |

## Regras que valem para você
- Qualquer mudança de fala/borda tira a aprovação daquele corte (ele volta a pendente). É proposital.
- Você nunca aprova nem clica no painel pelo usuário.
- Se o painel "não abre": `CF panel --job-dir <job> --restart`.
