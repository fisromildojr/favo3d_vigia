# Design: Flashforge Creator 5

## Perfil

`flashforge-creator-5` usa o driver `flashforge` com `lan_api.required: true`
(`profiles.lan_required()`), que:

- força `lan_mode` ao salvar (`_lan_fields` em `app/routers/api.py`);
- faz `make_driver` criar o `FlashforgeHttpClient` com `tcp_port=None`;
- mostra `host:http_port` como conexão (`PrinterConfig.connection_label`);
- na tela, deixa o Somente LAN marcado e travado e usa o campo Porta como `http_port`.

`defaults.port` é 8898 só para o campo da tela; o `port` salvo continua 8899 e não é usado.

## Driver (`app/printer/flashforge_http.py`)

- `tcp_port=None`: sem `FlashforgeClient`. O número de série vem de `discover()`, um pacote UDP
  qualquer para a porta 48899. A resposta tem 280 bytes: nome em 0..131, porta TCP em 0x84, VID
  0x2B71 e PID 0x28 em 0x86/0x88, porta da API em 0x90 e número de série em 0x92..0xB1, texto
  terminado em zero (`parse_discovery`). `info()` usa o `/detail`. Ajuste de temperatura dá `Refused`.
- `parse_detail`: se houver `nozzleTemps`, usa a cabeça `matlStationInfo.currentSlot` (1 a 4), senão
  a de maior alvo; `leftTemp`/`rightTemp` na Creator 5 são só a primeira cabeça.
- O `/product` informa `nozzleTempCtrlState` e `platformTempCtrlState` = 1, então deve haver comando
  de temperatura pela API; fica para quando for testado na máquina.

## Testes

Respostas reais em `tests/captures/` (`/detail` e `/product` com Somente LAN ligado, pacote da
descoberta; MAC e número de série trocados). `FakePrinter(creator5=True)` não abre o TCP, responde à
descoberta UDP e monta o `/detail` a partir da captura. `python -m tests.fake_printer --creator5`.
