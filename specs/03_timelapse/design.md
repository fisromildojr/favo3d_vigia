# Design: Timelapse

**Status:** Implementada

## Visão geral da solução

`app/services/timelapse.py` tem o `Recorder` (uma gravação por impressora, fotos em disco), a função
`render` (fotos → MP4) e a `Library` (vídeos prontos para a página e a API). Quem decide **quando**
fotografar é o `PrinterMonitor`, que já acompanha o estado de cada impressora: depois de cada consulta
ele chama `_timelapse_step`.

Três modos, guardados na gravação:

| Modo | Quando | Foto |
|---|---|---|
| `layers` | perfil com `capabilities.layers` (Flashforge) | quando `status.layer` muda (≥ 1) |
| `marks` | Marlin, depois da 1ª marcação `VIGIA_LAYER` | a cada marcação nova |
| `interval` | Marlin sem marcação (ainda) | a cada `interval_seconds` |

O Marlin começa em `interval`; a primeira marcação apaga as fotos por tempo e passa a `marks`.

## Marcação de camada no Marlin

O fatiador põe `M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]` no G-code de troca de camada. O
`M118` existe sempre no Marlin 2 (inclusive no firmware da Creality, `gcode.cpp: case 118`) e escreve
o texto em todas as portas seriais, mesmo com o comando vindo do cartão. O driver
(`_RE_LAYER_MARK`) aceita `VIGIA_LAYER`, `VIGIA_LAYER 12` e `VIGIA_LAYER 12/180`, com ou sem `echo:`;
sem número ele soma 1 (Cura). Ele guarda um **contador que só cresce** (`layer_mark()`), para o monitor
saber se chegou marcação nova sem depender do número. A camada e o total são apagados no fim da
impressão, não no começo: a marcação da 1ª camada pode chegar antes de o `M27` confirmar a impressão.

Latência: o monitor consulta a cada `poll_seconds` (5 s). Gravando por marcação, ele chama
`Driver.tick()` a cada 0,5 s entre as consultas; no Marlin isso só lê o que já chegou na USB (nada é
enviado), e a foto sai no máximo meio segundo depois da troca de camada.

## Módulos afetados

- `app/printer/base.py`: `Driver.tick()` e `Driver.layer_mark()` (padrão: nada).
- `app/printer/marlin.py`: marcação, `tick()`, `layer_mark()`, camada no `PrinterStatus`; cabo solto
  no `in_waiting` vira `PrinterError`.
- `app/services/timelapse.py` (novo).
- `app/services/monitor.py`: `_wait` com leitura rápida, `_timelapse_step`, `_finish_recording`,
  `_render` (um vídeo por vez no Vigia todo), `timelapse_snapshot`; resultado da impressão
  (`_job_result`) guardado nas transições.
- `app/config.py`: `TimelapseConfig` em cada impressora (`enabled`, `interval_seconds`, `fps`, `telegram`).
- `app/routers/api.py`, `app/routers/pages.py`, `app/templates/timelapses.html`, `config.html`,
  `painel.html`, `base.html`, `app/static/js/app.js`, `app/static/css/app.css`.
- `app/services/telegram.py`: `sendVideo` no evento `timelapse_ready`.

## Modelo de dados

```
/data/timelapse/<impressora>/
  state.json                    # marks_at: última vez que chegou marcação (Configurações)
  rec_<AAAAMMDD-HHMMSS>/        # gravação em andamento
    meta.json                   # id, file, mode, frames, last_layer, last_capture, ...
    frames/000001.jpg ...
  <AAAAMMDD-HHMMSS>.mp4         # vídeo pronto (ou .webm sem ffmpeg)
  <AAAAMMDD-HHMMSS>.jpg         # miniatura (última foto, 640 px)
  <AAAAMMDD-HHMMSS>.json        # dados do vídeo
```

O id público de um vídeo é `<impressora>_<AAAAMMDD-HHMMSS>` (validado por regex: nada de `..`).

## Rotas

| Método | Rota | Descrição |
|---|---|---|
| PUT | `/api/impressoras/{id}/timelapse` | salva `TimelapseIn` |
| GET | `/api/timelapses?impressora=` | vídeos, do mais novo ao mais antigo |
| GET | `/api/timelapses/{id}/video` | MP4 com `Range` (pular no vídeo); `?baixar=1` = anexo |
| GET | `/api/timelapses/{id}/miniatura.jpg` | miniatura |
| DELETE | `/api/timelapses/{id}` | apaga vídeo, miniatura e dados |
| GET | `/timelapses` | página |

`/api/estado` ganhou `printers[].timelapse` (config + `recording`, `frames`, `mode`, `rendering`,
`error`, `needs_marks`, `marks_at`, `mark_line`).

## Decisões técnicas e alternativas consideradas

- **Decisão:** vídeo pelo ffmpeg do pacote `imageio-ffmpeg` (libx264, `yuv420p`, `+faststart`).
  **Motivo:** MP4 H.264 toca em todo lugar (Safari/iPhone, Telegram `sendVideo`). O OpenCV do pip só
  grava VP8/VP9 em WebM. **Custo:** ~170 MB na imagem. **Alternativas:** `apt install ffmpeg` (maior);
  WebM pelo OpenCV — fica como plano B automático se o ffmpeg faltar.
- **Decisão:** marcação por `M118` no G-code. **Motivo:** funciona no firmware de fábrica, imprimindo
  do cartão, em qualquer fatiador. **Alternativas:** `M114` em laço para ver o Z (mais tráfego na USB e
  confunde com z-hop); `M73 L` (não sai pela serial na Creality).
- **Decisão:** fotos em JPEG no disco, não em memória. **Motivo:** impressões de 10 h+ e reinício do
  Vigia no meio. Uma foto Full HD tem ~250 KB; 1000 camadas ≈ 250 MB, apagados depois do vídeo.
- **Decisão:** o vídeo para 1,5 s na última foto (peça pronta).
- **Decisão:** gravar só com a câmera funcionando; sem câmera, nada a gravar.

## Riscos e pontos abertos

- Confirmar na Ender real que o `M118` vindo do cartão sai pela USB (o código-fonte diz que sim).
- Camadas muito rápidas (< 0,5 s) viram uma foto só; não faz falta num timelapse.
- A foto sai com o bico em cima da peça (não afastamos o cabeçote).
- Montar o vídeo usa CPU por alguns segundos a minutos (roda com `nice 10`, um por vez).
