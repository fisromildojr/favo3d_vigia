# Design: Bambu Lab A1 e A1 mini

**Status:** Implementada; falta testar numa A1 real

## Visão geral da solução

Novo driver `app/printer/bambu.py` (`BambuClient`, driver `bambu`), perfis `bambu-a1` e `bambu-a1-mini`.
Referência: protocolo documentado pela comunidade (OpenBambuAPI, ha-bambulab); não há documentação
oficial.

- **MQTT 3.1.1 sobre TLS** em `IP:8883`, usuário `bblp`, senha = código de acesso. O certificado é da
  própria Bambu (não confere com o IP), então o TLS não verifica o certificado, como fazem o
  Bambu Studio em modo LAN e o ha-bambulab. Biblioteca: `aiomqtt` (BSD) sobre `paho-mqtt` (EPL/EDL).
- Conexão **permanente**: a impressora empurra o estado em `device/<série>/report`; o driver mantém uma
  tarefa que assina esse tópico, pede o estado completo (`pushing.pushall`) ao conectar e a cada 5 min
  e junta as mensagens parciais (as A1 mandam só o que mudou). `status()` devolve o estado juntado.
- Pedidos em `device/<série>/request`. Comandos com `sequence_id`; a resposta com o mesmo
  `sequence_id` e `result: fail` vira erro ("a impressora recusou: ligue o Modo Desenvolvedor").
- Informações: `info.get_version` → `product_name` e `sw_ver` do módulo `ota`.

## Estado (`print`)

| Campo | Vigia |
|---|---|
| `gcode_state` | `IDLE` pronta, `PREPARE` imprimindo (aquecendo/nivelando; tempo congelado), `RUNNING` imprimindo, `PAUSE` pausada, `FINISH` concluída, `FAILED` pronta (cancelada ou falhou: o monitor avisa cancelamento abaixo de 99 %), `SLICING` ocupada |
| `subtask_name` | arquivo |
| `mc_percent` | progresso |
| `layer_num` / `total_layer_num` | camada |
| `mc_remaining_time` | tempo restante (minutos) |
| `nozzle_temper`, `nozzle_target_temper`, `bed_temper`, `bed_target_temper` | temperaturas |
| `spd_lvl` (1–4) | velocidade 50/100/124/166 % |
| `cooling_fan_speed` (0–15) | ventoinha da peça em % |
| `print_error` ≠ 0 | guardado no estado bruto (log) |

## Comandos

- `print.pause`, `print.resume`, `print.stop`.
- `print.print_speed` com `param` "1" a "4". O ajuste de velocidade aceita só os quatro níveis
  (`adjust.speed.levels` no perfil; o painel pula de nível em nível).
- `print.gcode_line`: `M104 S` (bico), `M140 S` (mesa), `M106 P1 S` 0–255 (ventoinha da peça).

## Câmera (porta 6000)

TLS sem verificar certificado; o cliente manda 80 bytes: `<IIII` (0x40, 0x3000, 0, 0), usuário `bblp`
em 32 bytes e o código de acesso em 32 bytes. A impressora responde em laço: cabeçalho de 16 bytes
(os 4 primeiros = tamanho, little-endian) seguido de um JPEG. Na configuração a fonte fica como
`bambu` ("câmera da impressora"); o monitor entrega o IP e o código à câmera na hora de ligar, e a fonte
salva e devolvida pela API continua só `bambu` (o código não vaza).

## Configuração

`PrinterConfig`: `host`, `serial_number` (já existe, da spec 10) e `access_code` (segredo; a API devolve
`access_code_set`). `connection_key` = `("bambu", host, serial_number, access_code)`.

## Testes

`tests/fake_bambu.py`: corretor MQTT 3.1.1 mínimo sobre TLS (certificado de teste em `tests/certs/`)
que responde como uma A1 (estado parcial, `pushall`, `get_version`, comandos, recusa sem Modo
Desenvolvedor) e a câmera da porta 6000. Também roda sozinho para desenvolver sem impressora.

## Riscos e pontos abertos

- Protocolo de engenharia reversa: o firmware pode mudar. Sem uma A1 real para testar.
- O que `FAILED` traz em `print_error` num cancelamento pelo usuário: conferir numa A1.
- Recusa de comandos sem Modo Desenvolvedor: o formato exato da resposta pode variar por firmware.
