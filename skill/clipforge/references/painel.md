# O painel de revisão

Abre com `CF panel --job-dir <job>` (segundo plano; imprime o link, normalmente http://127.0.0.1:8765/).
É ali que o usuário decide. Você só manda o link e explica, se ele perguntar.

## Tela
- **Lista do lote** (esquerda): todos os cortes com status (pendente, aprovado, ajuste pedido, renderizado,
  rejeitado pela curadoria), duração e se é destaque. Rejeitados continuam assistíveis: o usuário decide. Botão **Renderizar aprovados** e **Limpar arquivos de trabalho (X GB)**.
- **Prévia 9:16** (centro): o vídeo como vai ser publicado, com hook, legenda, zoom e estilo.
- **Inspector** (direita): hook na tela, legenda, texto, zoom, capa, estilo, pareceres A/B/C, histórico do corte.
- **Timeline** (baixo): bordas, trechos e pausas removidas.

## O que o usuário faz sozinho
Padrões de um corte novo (preset `ivp-culto`): emenda **J-cut 350 ms**, pausas a partir de **500 ms** removidas, zoom **Intercalar nas emendas** ligado com âncora no **rosto**, intensidade **25%** e efeito **Fixo**. A troca de zoom cai no mesmo quadro da troca de imagem (com J-cut, ~350 ms depois do áudio).

| Quer | Onde |
| --- | --- |
| Mudar início/fim | Arrastar a borda na timeline (encaixa na palavra). |
| Tirar pausas/silêncios | Filtro "Pausa mínima removida" e "Trecho mínimo entre cortes"; as alças de cada pausa ajustam (Shift: sem encaixe). |
| Remover um trecho do meio | Selecionar o trecho e Del (ou Alt+clique). |
| Dividir um bloco (slice) sem cortar nada | Levar o cursor ao ponto e tecla **S** (ou botão **Dividir** na barra da timeline). O bloco vira dois, colados: nada sai do corte, mas cada lado aceita ênfase/zoom (Z), enquadramento e transição próprios, e a divisão conta como emenda (zoom intercalado, transições nas emendas). Linha tracejada na timeline; o ✕ embaixo dela junta os blocos de novo. Precisa de 0,2 s de cada lado. Fica em `presentation.splits` (tempo de fonte), vale depois de recalcular pausas ou restaurar trechos; ajuste técnico (não tira a aprovação), entra no desfazer. No render o áudio segue contínuo (os blocos colados viram uma fatia só do master). |
| J-cut / L-cut nas emendas | Controle "Duração do J/L-cut" (som entra antes ou sai depois da imagem). |
| Ênfase na legenda em várias palavras | Na transcrição: Shift+clique seleciona um trecho, Ctrl+clique soma palavras soltas; tecla **E** (ou botão Ênfase) aplica em todas. |
| Ênfase com zoom (punch-in) | Selecionar palavras na transcrição (ou o trecho na timeline) e tecla **Z**; cada bloco selecionado vira um zoom. Clique no vídeo define a âncora. |
| Ênfase intercalada nas emendas | Inspector → Zoom → **Intercalar nas emendas**: depois de cada pausa ou palavra removida, alterna ênfase e plano normal (disfarça o corte, combina com o J-cut). Os trechos marcados com Z continuam valendo. |
| Frase inteira com visual próprio | Selecionar as palavras na transcrição e tecla **F**: a frase sai da legenda e entra maior, com animação, cor, fontes e mesclagem próprias (aba **Legenda** → Frase em destaque). |
| Animação da frase e do hook | Aba **Legenda** → Animação da frase, aba **Hook** → Animação do hook: presets (Subida, Máscara, Foco, Abertura, Batida, Lateral, Letra a letra, Seco) que viram ajustes; por letra, palavra, linha ou bloco; entrada e saída com duração, curva, intervalo, máscara, posição, escala, rotação, opacidade, desfoque e espaçamento. Justificado em Alinhar (frase e hook). Spec gravada em `textStyle.<hook|phrase>.motion`. |
| Ocultar palavra da legenda sem cortar | Selecionar a palavra (duplicada ou inventada pela transcrição) e tecla **H**: some da legenda, o vídeo e os tempos não mudam (Del corta o vídeo; H não). H de novo mostra. |
| Frase em destaque sozinha e posição | Enquanto a frase está na tela, a legenda normal some e a linha anterior quebra antes dela. Altura, âncora, alinhamento e palavras por linha em **Legenda → Frase em destaque → Posição** (arrastável no player). |
| Capa (thumbnail) caprichada | Aba **Corte** → Capa: frame ("Usar este frame"), imagem com zoom e posição (sliders ou arrastando/rolando na prévia da capa; nunca descobre a borda), degradê, e o texto com os mesmos ajustes do hook (âncora, vertical, alinhar com justificado, largura, tamanho, fonte, efeitos, cores, mesclagem, pill). Sem ajuste próprio, segue o hook; "Igual ao hook" volta. Fica em `textStyle.cover`; o enquadramento da imagem não vai para os outros cortes em "Usar em todos". |
| Reabrir corte renderizado (ajuste ou segunda versão) | Corte com status Renderizado → **Reabrir para editar** (rodapé, no lugar de Aprovar). O MP4 e a capa atuais são copiados para `entrega/versões anteriores/NN - Título - versão K` (a entrega nova não mexe nessa pasta) e o corte volta a "editado": ajustar, aprovar e renderizar de novo. |
| Levar os ajustes para outro computador | Cabeçalho → **Exportar / importar ajustes**. Exportar abre a lista de TUDO o que dá para levar, em seções com "Selecionar todas" / "Limpar" (e por seção): **Visual padrão do projeto** (estilo; elementos como duas câmeras, enquadramento e flash; visual do hook com ocultar a legenda durante o hook, da legenda, da frase e da capa; selo; zoom; emendas; regra das transições), **Ajustes de cada corte** (bordas/pausas/divisões, hook, legenda, ênfases, frases, capa, estilo, enquadramento, zoom, emendas, transições inclusive as escolhidas por emenda, trilha, imagens da tela dividida com os arquivos, efeitos sonoros, palavras corrigidas/ocultas, título e textos de postagem; com a contagem de cortes que têm cada um e a escolha de quais cortes) e **Fontes** fora do git. Só o marcado vai no código `CLIPFORGE1:…` (copiar, ou Salvar como arquivo quando fica grande, por exemplo com imagens; até 30 MB de imagens por código). Importar: colar ou abrir o .txt; mostra o que veio (o resto aparece apagado como "não veio"), marcar o que aplicar e quais cortes; cada item marcado substitui só aquele item no destino. Cortes entram só num lote do mesmo vídeo (sha256 da fonte; por id ou pelo trecho), renderizados ficam como estão; vídeo diferente leva o visual e as fontes (opção de usar o visual nos cortes do lote). Ctrl+Z desfaz os cortes; o preset anterior fica em `_trabalho/importacoes/`. Códigos antigos continuam valendo (trazem tudo). Não viajam: a análise automática do enquadramento (refeita no outro PC; o enquadramento à mão vai), aprovações e status de render, arquivos de trilha da pasta `~/.clipforge/trilhas` do outro PC (as trilhas do ClipForge existem em todos), as partes do preset fora do bloco do painel (estão no git). "Salvar como padrão do projeto" agora guarda também a regra das transições. Código: `clipforge/settings_transfer.py`. |
| Legenda some enquanto o hook aparece | Aba **Legenda** → "Ocultar a legenda enquanto o hook está na tela" (desligado por padrão). Do momento em que o hook entra até ele sair (Hook → Posição e tempo → Entra em / Sai em) não aparece legenda nem frase em destaque; depois ela volta. Prévia e render iguais; ajuste técnico (não tira a aprovação), entra no desfazer e no "Salvar como padrão do projeto". |
| Mesclagem (blend mode) | Aba **Hook** ou **Legenda** → Texto: "Mesclar" separado para as linhas e o destaque do hook, as palavras e a ênfase da legenda, e a frase. |
| Corrigir uma palavra da transcrição | Duplo clique na palavra (ou selecionar e **F2** / botão **Corrigir**), digitar e Enter; Esc cancela. Muda só o texto da legenda daquele corte (o tempo da palavra fica); entra no desfazer. |
| Efeito do zoom de ênfase | Inspector → Zoom → **Efeito**: Pulso (entra e sai animado), Fixo (sem animação), Entrada (só a entrada animada, com duração e curva), Empurrão (aproximação lenta pelo trecho todo), Impacto (punch rápido com tremor curto). |
| Duas câmeras no plano aberto | Padrão: quando a câmera aberta mostra duas pessoas, em cima fica quem fala (enquadrado, com espaço para onde olha) e embaixo o quadro 16:9 inteiro. Desligar ou ligar em **Movimento → Efeitos → Duas câmeras no plano aberto** (vale por corte; "Salvar como padrão" leva para o canal). |
| Tela dividida com imagem da internet | Aba **Imagens**: escrever o que mostrar e **Buscar** (Wikimedia Commons, Openverse e Internet Archive sem chave; Unsplash, Pexels e Google com chave no `.env`: `UNSPLASH_ACCESS_KEY`, `PEXELS_API_KEY`, `GOOGLE_API_KEY` + `GOOGLE_CSE_ID`). Escolher a miniatura, **Em cima / Embaixo / Tela cheia**, duração, e **Colocar no cursor** (entra no ponto atual da prévia). **Do computador** usa uma imagem própria. A lista embaixo troca a posição, vai até a imagem ou tira; crédito no vídeo liga/desliga. Arquivos em `_trabalho/imagens/<corte>/`. Com `"imagens": "auto"` no briefing, a IA já deixa as imagens postas (id `auto-…`); aqui o usuário troca, muda a posição ou tira. |
| Transições com efeito e som | Padrão: **Sem** (corte seco, nenhuma transição nem o flash antigo dos cortes) até o usuário escolher. **Movimento → Transições com som**: Flash, Chicote, Zoom, Glitch ou Preto; onde entram sozinhas (entrada/saída das imagens, trocas de câmera, emendas espaçadas); som (automático combina com o efeito, ou Whoosh, Swish, Estalo, Impacto, Glitch, Obturador, Zip, sem som), volume e ouvir. **Marcar no cursor** (tecla **T**) põe uma transição à mão. **Tirar a do cursor** (ou T perto dela, até 0,4 s) tira só aquela transição, marcada à mão ou automática (entrada/saída de imagem, troca de câmera, emenda); as outras do corte ficam. As automáticas tiradas ficam em `transitions.skip` e **Restaurar automáticas** devolve todas. Com `"transicoes": "auto"` no briefing, os cortes já chegam com Flash e som nas imagens e trocas de câmera. |
| Transição de uma emenda (estilo NLE) | Na timeline, cada emenda tem um losango no topo: palavra/pausa tirada, divisão manual (S), troca de câmera e entrada/saída de imagem. Clicar abre a escolha só daquele ponto: **Automática** (segue a regra de Movimento → Transições com som), **Sem** (corte seco ali), Flash, Chicote, Zoom, Glitch ou Preto; com efeito escolhido aparecem som (automático, Whoosh, Swish, Estalo, Impacto, Glitch, Obturador, Zip, sem som, com ▶ para ouvir) e volume próprios. Losango laranja = escolhida à mão, branco = automática, vazio = nenhuma, contorno vermelho = tirada à mão. Com J/L-cut a transição cai na troca de imagem. Fica em `transitions.marks` (efeito/som/volume) e `transitions.skip`, em tempo de fonte; ajuste técnico, entra no desfazer. Esc ou clique fora fecha. |
| Trilha sonora (só manual) | **Movimento → Trilha sonora**: lista as trilhas da biblioteca (as 9 da Meta Sound Collection que vêm com o ClipForge + as da pasta `~/.clipforge/trilhas` desta máquina, inclusive .mp4 só de áudio; ouvir com ▶), clicar numa põe no corte (é copiada para `_trabalho/trilhas/` do job), liga/desliga e volume (padrão 12%, fade curto na entrada e na saída). Com a trilha ligada, aparece uma faixa laranja embaixo da waveform do vídeo: arraste para os lados para escolher o trecho que toca (o selo mostra "trilha a partir de m:ss"); **Voltar ao início** zera. Se a trilha acabar antes do corte, ela repete. É ajuste técnico (não tira a aprovação) e entra no desfazer. A IA nunca põe trilha sozinha. |
| Editar hook, legenda, cores, posições | Inspector → Hook / Legenda / Texto. **Salvar como padrão do projeto** grava no preset do canal. |
| Escolher a capa | Inspector → Capa: **Usar este frame** e **Ver capa** (mostra a capa desenhada: frame sem legenda + hook diagramado, com a área 3:4 da grade do perfil em tracejado). |
| Desfazer / refazer | Ctrl+Z / Ctrl+Y (ou botão Desfazer). |
| Pedir mudança à IA | **Pedir ajuste à IA** (tecla N): vira a fase `adjust` no `next`. |
| Aprovar | **Aprovar e próximo** (tecla A). |
| Descartar / restaurar corte | **Descartar** (tecla X). Num corte rejeitado pela curadoria, **Restaurar** traz de volta; depois o `next` pede só o criativo dele. |
| Renderizar | **Renderizar aprovados**: barra de progresso, tempo restante, miniatura, **Cancelar**, links dos MP4 e **Abrir pasta de entrega**. |
| Liberar espaço | **Limpar arquivos de trabalho** (confirmação; não roda durante render). |

## Enquadramento 9:16 (automático)
Motor 4: quem fala vem da **separação de vozes** (diarização local, `models/diarizacao`, baixada pelo `CF setup-models`)
casada com o movimento da boca; sem o modelo, só a boca. O rosto fica no terço contrário ao lado para onde a pessoa
olha (direção do rosto, não a posição no quadro). Se o enquadramento falhar (modelo do detector ausente, vídeo
ilegível), o painel mostra um aviso amarelo embaixo do player com o que fazer (`CF doctor`), em vez de centralizar calado.

Se o automático seguir a pessoa errada no plano aberto, o usuário abre **Avançado: corrigir o enquadramento** (embaixo do player) e usa **Quem aparece**: Esquerda,
Direita ou Auto, no corte todo ou "daqui em diante".

Com "Enquadramento automático (rosto e quem fala)" ligado (padrão), o ClipForge recorta sozinho a partir do vídeo:
centraliza o rosto em cada plano, acompanha as trocas de câmera no quadro exato e, no plano aberto com duas ou mais
pessoas, enquadra quem está falando (troca seca, como num switcher). Não precisa pedir à IA nem escrever `scenes` ou
`staticCameraX`. A IA nunca escreve esses campos à mão: quando existem, desligam o automático naquele corte e ficam
fora de sincronia se a borda mudar depois. Se o `--validate` avisar planos fora de sincronia, o render já usa o
automático naquele corte; `clip-editor --refazer-enquadramento <n>` limpa (com o OK do usuário, o corte volta a pendente).

## Regras que valem para você
- Qualquer mudança de fala/borda tira a aprovação daquele corte (ele volta a pendente). É proposital.
- Você nunca aprova nem clica no painel pelo usuário.
- Se o painel "não abre": `CF panel --job-dir <job> --restart`.
