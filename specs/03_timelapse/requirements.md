# Requirements: Timelapse

**Status:** Implementada; falta testar a marcação de camada na Ender real
**Depende de:** `01_fundacao`, `02_multi_impressoras`

## Contexto

Quem imprime gosta de ver a peça crescendo e de mostrar o vídeo. Hoje o Vigia só mostra a câmera ao
vivo e manda fotos. O timelapse bom tira **uma foto por camada**, e não por tempo: assim a peça cresce
sem "pulos" e o vídeo tem o mesmo ritmo do começo ao fim.

As impressoras Flashforge informam a camada pela rede. A Ender 3 V3 SE (Marlin pelo USB) não informa,
e o Vigia não manda o G-code (a impressão vem do cartão SD), então ele não sabe quando a camada muda.
O jeito sem mexer no firmware é o **fatiador** colocar no G-code de troca de camada um `M118`, que faz a
impressora escrever um texto na USB, mesmo imprimindo do cartão.

## User Stories

### US-03.1: vídeo de cada impressão

Como quem imprime em casa, eu quero um vídeo com uma foto por camada de cada impressão, para ver e
mostrar a peça crescendo.

- QUANDO o timelapse da impressora está ativo e uma impressão começa, O SISTEMA DEVE gravar uma foto a
  cada camada nova (Flashforge: número da camada; Marlin: marcação `VIGIA_LAYER` do G-code).
- ENQUANTO a impressão está pausada, O SISTEMA NÃO DEVE tirar fotos, e a gravação continua ao retomar.
- QUANDO a impressão termina ou é cancelada, O SISTEMA DEVE montar um vídeo MP4 (H.264) que toca no
  navegador, no celular e no Telegram, e registrar o evento "timelapse pronto".
- SE a gravação tiver menos de 10 fotos, ENTÃO O SISTEMA DEVE descartá-la sem vídeo.
- SE o Vigia reiniciar no meio da impressão, ENTÃO O SISTEMA DEVE continuar a mesma gravação; se a
  impressão já tiver acabado quando ele voltar, DEVE montar o vídeo com o que foi gravado.

### US-03.2: impressora que não informa a camada

Como dono de uma Ender 3 V3 SE, eu quero saber exatamente o que colocar no fatiador, para ter uma foto
por camada.

- QUANDO o usuário abre o timelapse de uma impressora Marlin sem camada no perfil, O SISTEMA DEVE mostrar
  a linha `M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]` com botão de copiar e onde colar no
  OrcaSlicer/Bambu Studio/Creality Print, PrusaSlicer e Cura.
- QUANDO a impressora manda a marcação, O SISTEMA DEVE mostrar nas Configurações que as camadas
  chegaram (com a hora) e mostrar a camada no painel e no Telegram.
- SE a impressão não tem a marcação, ENTÃO O SISTEMA DEVE tirar uma foto a cada N segundos (padrão 30,
  ajustável) e avisar, no vídeo e no Telegram, que as fotos foram por tempo.
- SE a marcação aparece no meio, ENTÃO O SISTEMA DEVE descartar as fotos por tempo (aquecimento) e
  seguir por camada.

### US-03.3: ver, baixar e apagar

- O SISTEMA DEVE ter uma página **Timelapses** com os vídeos do mais novo ao mais antigo (filtro por
  impressora), miniatura, arquivo, data, resultado, fotos, duração e tamanho, com tocar, baixar e apagar
  (apagar pede confirmação).
- QUANDO o vídeo fica pronto e o Telegram está ativo com "fim da impressão" e a opção da impressora,
  O SISTEMA DEVE mandar o vídeo; SE passar de 50 MB, ENTÃO DEVE mandar só o texto dizendo para ver no painel.

### US-03.4: não encher o disco

- O SISTEMA DEVE guardar só os 30 vídeos mais recentes de cada impressora.
- SE o disco tiver menos de 1 GB livre, ENTÃO O SISTEMA NÃO DEVE começar a gravar (e para de tirar
  fotos abaixo de 0,5 GB).

## Fora de escopo

- Afastar o cabeçote antes de cada foto (exige pausas no G-code e aumenta o tempo de impressão).
- Editar o vídeo, música, marca d'água.
- Timelapse sem câmera configurada.
