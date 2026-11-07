# Tasks: Timelapse

**Status:** Implementada; falta testar a marcação na Ender real

- [x] Conferir no firmware da Creality que o `M118` existe e sai pela USB (`gcode.cpp`, `M118.cpp`)
- [x] Conferir os placeholders do Orca (`{layer_num+1}`, `[total_layer_count]`) e o nome do campo em pt-BR
- [x] Marlin: marcação `VIGIA_LAYER`, `tick()` só de leitura, camada no status _(US-03.2)_
- [x] `timelapse.py`: gravação em disco, retomada, troca de modo, MP4 com ffmpeg (WebM sem ele),
      miniatura, limpeza dos antigos, limite de disco _(US-03.1, US-03.4)_
- [x] Monitor: quando fotografar, fim/cancelamento, sobras de quando o Vigia caiu, um vídeo por vez _(US-03.1)_
- [x] Config e API (`PUT .../timelapse`, lista, vídeo com `Range`, miniatura, apagar) _(US-03.3)_
- [x] Configurações › Timelapse: opções, linha para copiar, onde colar em cada fatiador, confirmação
      de que as camadas chegaram _(US-03.2)_
- [x] Painel: selo "Timelapse · N fotos"/"Montando o vídeo", camada da Ender; página Timelapses _(US-03.3)_
- [x] Telegram: `sendVideo` com aviso quando foi por tempo; texto quando passa de 50 MB _(US-03.3)_
- [x] Textos em pt-BR e inglês
- [x] Testes: gravação, vídeo real, marcação no Marlin falso, monitor (marcação, tempo, cancelamento,
      AD5X), API e Telegram
- [x] E2E no navegador com a Ender falsa e câmera de vídeo (claro, escuro, celular)
- [ ] Colocar a linha no perfil da Ender no Orca e confirmar numa impressão real
- [ ] Ver o vídeo de uma impressão real da AD5X
