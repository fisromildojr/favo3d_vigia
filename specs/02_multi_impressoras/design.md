# Design: Várias impressoras e impressoras USB

**Status:** Implementada (v0.2.0)

## Visão geral da solução

A configuração passa a ter uma lista `printers`. Cada item tem perfil (modelo), conexão, intervalo de
consulta e câmera. Um `Fleet` mantém um `PrinterMonitor` por impressora; cada monitor tem o seu
**driver** (rede ou USB) e a sua **câmera**. Painel, API e Telegram falam com o `Fleet`. Os eventos
levam `printer_id` e `printer` (nome).

```
config.json ─ printers[] ─┬─ PrinterMonitor ─ FlashforgeClient (TCP 8899) ─ Camera
                          └─ PrinterMonitor ─ MarlinClient (USB serial)   ─ Camera
Fleet.listeners ─ TelegramBot.on_event
```

## Módulos

- `app/printer/base.py`: `PrinterInfo`, `PrinterStatus`, estados, `PrinterError` e a interface `Driver`
  (`info`, `status`, `pause`, `resume`, `cancel`, `light`, `close`).
- `app/printer/flashforge.py`: o cliente da 0.1, agora um `Driver` (reexporta os tipos de `base`).
- `app/printer/marlin.py`: `MarlinClient` (pyserial numa thread, uma conexão aberta o tempo todo).
- `app/printer/profiles.json` + `profiles.py`: perfis prontos.
- `app/devices.py`: tradução `/dev` → `/hostdev` e lista de portas seriais (sysfs + `/dev/serial/by-id`).
- `app/services/monitor.py`: `PrinterMonitor`, `Fleet`, `make_driver`.
- `app/config.py`: `PrinterConfig` com `camera`, `Config.version = 2`, `migrate()`.

## Formato da configuração (versão 2)

```json
{
  "version": 2, "setup_done": true, "language": "pt-BR",
  "printers": [
    {"id": "a1b2c3d4", "name": "", "profile": "flashforge-ad5x", "host": "192.168.1.31", "port": 8899,
     "serial_port": "", "baudrate": 115200, "poll_seconds": 5.0, "camera": {"enabled": true, "source": "/dev/video0", "...": "..."}},
    {"id": "e5f6a7b8", "name": "", "profile": "creality-ender-3-v3-se", "host": "", "port": 8899,
     "serial_port": "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0", "baudrate": 115200, "...": "..."}
  ],
  "telegram": {"...": "..."}
}
```

O driver vem do perfil (`profiles.driver_of`). Nome vazio = nome informado pela impressora (`M115`),
e, sem ele, o nome do perfil. **Migração:** um arquivo sem `version` (0.1) vira uma lista com a
impressora e a câmera antigas (perfil AD5X), e o original fica guardado em `config.v1.json` (`600`).

## Driver Marlin (USB)

| Comando | Uso |
|---|---|
| `M115` | firmware, modelo e `Cap:` (recursos) — na abertura da porta |
| `M155 S<n>` / `M27 S<n>` | relatórios automáticos de temperatura e cartão, se o firmware anunciar |
| `M105` | `ok T:210.00 /210.00 B:60.00 /60.00` |
| `M27` | `SD printing byte 123/4567` ou `Not SD printing` |
| `M27 C` | `Current file: VASO~1.GCO Vaso.gcode` ou `(no file)` |
| `M25` / `M24` / `M524` | pausar / retomar / cancelar a impressão do cartão |

**Estado:** `SD printing byte` → imprimindo; `Not SD printing` com arquivo aberto (`M27 C`) →
pausada; `Done printing file` → concluída (até a próxima impressão); senão, pronta. No Marlin 2.0 o
`M25` zera a flag de impressão, então `M27` sozinho confundiria pausa com cancelamento. Firmware sem
`M27 C` usa o que o próprio Vigia mandou (`M25`/`M24`).

**Fila e comandos longos:** o driver conta os comandos sem `ok` (`_outstanding`) e só manda um novo
quando a fila está vazia. Durante `M190`/`G29` a impressora continua mandando relatórios
automáticos e `echo:busy`. Ela só é dada como perdida depois de 90 s sem nenhuma linha. Um `ok` que
nunca chega (perdido num reset) é esquecido depois de 5 min, e `start` (placa reiniciou) zera a
contagem.

**Abertura da porta:** `exclusive=True` (flock), `dsrdtr=False`, `rtscts=False`, e o `HUPCL` é
desligado para o DTR não cair ao fechar. Mensagens claras para porta inexistente, sem permissão e
ocupada por outro programa. A porta fica aberta enquanto a impressora estiver configurada; o teste de
conexão de uma impressora já salva usa o driver do monitor, porque a porta não abre duas vezes.

**Cancelar sem `M524`:** o driver pausa (`M25`) e devolve o erro "cancele na tela da impressora".

## Rotas novas ou alteradas

| Método | Rota | Descrição |
|---|---|---|
| GET | `/api/perfis` | perfis no idioma configurado |
| GET | `/api/portas-seriais` | portas USB (`path` estável, `name`, `usb_id`) |
| POST | `/api/impressoras` | cria (devolve `id` e a configuração) |
| PUT/DELETE | `/api/impressoras/{id}` | edita / remove |
| PUT | `/api/impressoras/{id}/camera` | câmera da impressora |
| POST | `/api/impressoras/testar` | testa sem salvar (com `id`, reaproveita o driver do monitor) |
| POST | `/api/impressoras/{id}/{pausar,retomar,cancelar,luz-ligar,luz-desligar}` | comandos |
| GET | `/api/impressoras/{id}/{foto.jpg,ao-vivo}` | câmera |
| GET | `/api/estado` | `printers[]` (cada uma com `camera`, `capabilities`, `connection`) |

Saíram `/api/config/impressora`, `/api/config/camera`, `/api/impressora/*` e `/api/camera/{foto.jpg,ao-vivo}`
(a 0.1 não chegou a ser publicada).

## Telegram

- Eventos: `"▶️ {printer} · impressão iniciada: {file}"`.
- `callback_data` leva o id: `pause:<id>`, `resume:<id>`, `cancel?:<id>`, `cancel!:<id>`, `photo:<id>`,
  `light:<id>`. Botões antigos sem id funcionam quando há uma impressora só.
- `/pausar` etc.: com argumento, procura por número ou parte do nome; sem argumento, age direto se
  houver uma impressora só ou só uma que faça sentido (imprimindo, pausada...), senão mostra botões.
  Cancelar continua pedindo confirmação depois de escolher a impressora.

## Interface

- Painel: um bloco por impressora (`<template id="printer-tpl">`), atalhos no topo quando há mais de
  uma, eventos de todas no fim. Luz e camada só aparecem se o perfil tiver o recurso.
- Configurações: lista de impressoras com estado e **Editar**; **Adicionar impressora** abre o editor
  (conexão + câmera). A câmera só libera depois de a impressora ser salva. Remover pede confirmação.
- Assistente: os mesmos formulários; o passo Impressora cria a primeira.

## Decisões técnicas

- **Decisão:** acompanhar a impressão do cartão SD em vez de mandar o G-code pelo USB.
  **Motivo:** a impressão não depende do computador nem do cabo; o modo OctoPrint fica fora do escopo.
- **Decisão:** pausa do Marlin detectada por "arquivo aberto sem imprimir" (`M27 C`), não por tempo
  parado. **Motivo:** sem falso positivo em aquecimento, troca de filamento ou `G4`.
- **Decisão:** perfis em JSON. **Motivo:** a comunidade contribui com modelos sem mexer em Python.
- **Decisão:** a mesma webcam USB ou porta serial não pode ser de duas impressoras; câmera IP pode.
  **Motivo:** V4L2 e a porta serial (exclusiva) não abrem duas vezes; um fluxo RTSP abre.

## Riscos e pontos abertos

- Não testado ainda na Ender 3 V3 SE real: se abrir a porta reinicia a placa, o formato exato das
  respostas e se o firmware da Creality aceita `M27 C`, `M524`, `M155` e `M27 S`.
- Placas com Arduino (Ender 3 antiga, Anet) reiniciam no primeiro `open`: o driver tolera (`start`),
  mas uma impressão em andamento morreria. O README avisa para conectar o Vigia antes de imprimir.
- A mesma impressora com dois caminhos (`/dev/ttyUSB0` e `/dev/serial/by-id/…`) não é detectada
  como repetida; a abertura exclusiva impede o pior.
