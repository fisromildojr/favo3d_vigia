# Design: Várias câmeras por impressora

**Status:** Implementada

## Modelo de dados (`config.json` versão 3)

`PrinterConfig.camera` virou `PrinterConfig.cameras: list[CameraConfig]` (no máximo `MAX_CAMERAS = 4`).
`CameraConfig` ganhou `id` (6 hex) e `name`. A primeira da lista é a **principal**
(`PrinterConfig.camera` continua existindo como propriedade só de leitura). `TimelapseConfig.camera`
guarda o id da câmera do timelapse (vazio = a principal).

`migrate()` v2 → v3: `cameras = [camera + id]` quando a câmera tinha fonte ou estava ligada; senão `[]`.
O `ConfigStore` grava `config.v2.json` antes de regravar. `ConfigStore` ganhou `save_camera`,
`remove_camera` (zera `timelapse.camera` se era ela) e `make_main_camera` (move para o começo).

## Monitor

`PrinterMonitor.cameras: dict[id, Camera]` na ordem da configuração; `apply_cameras()` cria, ajusta e
para as câmeras (chamado pelo `Fleet.sync`). `camera` (propriedade) devolve a principal, ou uma câmera
desligada se não houver nenhuma (os testes injetam uma falsa por aí). `photo()` tenta a principal e
depois qualquer outra com imagem. `_timelapse_camera()` usa a câmera guardada na gravação
(`session["camera"]`, gravado pelo `Recorder.begin`) para não trocar no meio.

`/api/estado` manda `printers[].cameras` (status + `name` já resolvido, `main`) e mantém `camera` (a
principal) para quem já usava.

## Rotas

| Método | Rota | Descrição |
|---|---|---|
| POST | `/api/impressoras/{id}/cameras` | cria (`CameraIn` + `name`); devolve `{id, config}` |
| PUT | `/api/impressoras/{id}/cameras/{cam}` | altera |
| DELETE | `/api/impressoras/{id}/cameras/{cam}` | remove |
| POST | `/api/impressoras/{id}/cameras/{cam}/principal` | vira a principal |
| PUT | `/api/impressoras/{id}/camera` | compatibilidade: altera (ou cria) a principal |
| GET | `/api/impressoras/{id}/ao-vivo?camera=` | MJPEG; sem `camera`, a principal |
| GET | `/api/impressoras/{id}/foto.jpg?camera=&largura=` | foto; `largura` (160–3840) reduz |

## Painel

Cada câmera é um `<figure class="cam-tile">` dentro de `.cam-grid` (classes `n2`, `n3`, `n4` ou
`single`). A escolha fica em `localStorage["vigia.cams.<impressora>"]` (`grid` ou id). Depois de cada
atualização, `assignStreams()` percorre as câmeras visíveis na ordem das impressoras: as 4 primeiras
recebem MJPEG, as demais `foto.jpg?largura=640` a cada 2 s; as escondidas ficam sem `src`.

## Decisões técnicas e alternativas consideradas

- **Decisão:** a principal é a primeira da lista. **Motivo:** sem campo extra para manter coerente.
- **Decisão:** visualização guardada no navegador. **Motivo:** é preferência de tela (no celular a
  pessoa pode querer uma só, no computador a grade). **Alternativa:** guardar no servidor.
- **Decisão:** limite de 4 transmissões. **Motivo:** HTTP/1.1 permite 6 conexões por site; com 6 MJPEG
  abertos as chamadas da API ficam presas e o painel para de atualizar.
- **Decisão:** um timelapse por impressora, de uma câmera. **Motivo:** disco e CPU; dá para trocar a
  câmera nas Configurações.
