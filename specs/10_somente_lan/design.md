# Design: Modo Somente LAN (API da Flashforge)

**Status:** Implementada; falta testar na AD5X

## Visão geral da solução

Novo driver `app/printer/flashforge_http.py` (`FlashforgeHttpClient`), escolhido por `make_driver`
quando a impressora tem `lan_mode`. Referência do protocolo: documentação da comunidade
([Parallel-7/flashforge-api-docs](https://github.com/Parallel-7/flashforge-api-docs), AD5X 1.2.1).

- `POST http://IP:8898/<rota>` com JSON `{serialNumber, checkCode, ...}`; a resposta é sempre HTTP 200
  com `code` (0 = ok, 1 = código errado, -2 = "Somente LAN" desligado, -1 = parâmetros).
- Estado: `/detail` → `PrinterStatus`. `status`: `ready`→pronta, `printing`/`heating`/`pausing`→
  imprimindo, `pause`→pausada, `completed`→concluída, `error`→erro, o resto (`busy`, `canceling`,
  `cancel`, `calibrate_doing`, `downloading`)→ocupada. `printProgress` é 0–1. Também `printLayer`/
  `targetPrintLayer`, temperaturas (`rightTemp` ou `leftTemp`, `platTemp`), `lightStatus`,
  `printSpeedAdjust`, `coolingFanSpeed`, `zAxisCompensation` e `estimatedTime` (segundos que faltam).
- Ações: `/control` com `jobCtl_cmd` (`pause`/`continue`/`cancel`, `jobID` vazio),
  `lightControl_cmd` (`open`/`close`) e `printerCtl_cmd` só com o campo que muda (`speed` %,
  `coolingFan` 0–100, `zAxisCompensation` mm absoluto). Mandar um campo com 0 sem querer mudaria o
  valor, então cada ajuste manda só o seu.
- Temperaturas continuam pelo 8899 (`~M104`/`~M140`), como na spec 06; a chave do bico na API
  (`rightNozzle`/`leftNozzle`) ainda não foi confirmada na AD5X.
- Informações (`info`): `~M115` pelo 8899 (só leitura), que também dá o número de série.

## Configuração

`PrinterConfig`: `lan_mode`, `check_code` (segredo), `serial_number` (lido no `~M115` ao salvar),
`http_port` (8898). A API devolve `check_code_set` no lugar do código. `connection_key` inclui o modo,
para trocar de driver ao salvar. Perfil: `lan_api.adjust` com os ajustes extras do modo (AD5X:
velocidade 50–150 %, ventoinha 0–100 %, Z ±0,3 mm), somados aos do perfil enquanto o modo está ligado.

Ao salvar com o modo ligado e algo da conexão mudou (IP, código, modo), o servidor lê o número de série
(`~M115`) e chama `/checkCode`; só grava se `code` = 0.

## Tempo restante

`PrinterStatus.remaining` (segundos, vindo da impressora). `PrinterMonitor.eta_snapshot()` usa esse
valor quando existe (e é > 0 ou a impressão está no fim); senão, o estimador da spec 09. A hora do fim
só aparece com a impressora de fato imprimindo (não em `heating`/`pausing`/pausa), porque o firmware
congela o `estimatedTime` nesses estados.

## Decisões técnicas e alternativas consideradas

- **Decisão:** número de série automático pelo `~M115`. **Motivo:** um campo a menos; o 8899 continua
  respondendo com o "Somente LAN" (verificado em 06/11/2026).
- **Decisão:** código guardado em texto no `config.json` (permissão 600), como o token do Telegram.
- **Decisão:** ajustes extras no perfil antes do teste na máquina, por pedido do usuário; o teste fica
  nas tarefas.

## Riscos e pontos abertos

- Escala da ventoinha: a wiki diz 0–100 e o YAML diz 0–255. Conferir na AD5X.
- `zAxisCompensation` pode continuar valendo na impressão seguinte (é absoluto). Conferir.
- A AD5X recusa envio de arquivo durante a impressão pela API ("Printer is busy"); não afeta o Vigia.
