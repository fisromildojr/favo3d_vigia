# Design: Klipper pelo Moonraker

**Status:** Implementada; falta testar numa impressora real

## Visão geral da solução

Novo driver `app/printer/moonraker.py` (`MoonrakerClient`, driver `moonraker`) e perfil `klipper` em
`profiles.json`. Referência: documentação da API do Moonraker (moonraker.readthedocs.io, "Printer
Administration" e "File Manager").

- `GET /printer/info`: `hostname` e `software_version` (versão do Klipper) → `PrinterInfo`.
- `GET /printer/objects/query?webhooks&print_stats&virtual_sdcard&display_status&extruder&heater_bed&gcode_move&fan`
  → `PrinterStatus`. Objetos que a impressora não tem (sem `fan`, por exemplo) simplesmente não vêm.
  - `webhooks.state` ≠ `ready` (`startup`, `shutdown`, `error`): `startup` → ocupada, os outros → erro,
    com `state_message` no log.
  - `print_stats.state`: `standby` → pronta, `printing` → imprimindo, `paused` → pausada, `complete` →
    concluída, `cancelled` → pronta (o monitor vê "ativa → pronta" abaixo de 99 % e avisa cancelamento),
    `error` → erro.
  - Progresso: `display_status.progress` (M73 do fatiador) quando > 0; senão `virtual_sdcard.progress`.
  - `print_stats.print_duration` → tempo decorrido (sem pausas).
  - Ajustes: `gcode_move.speed_factor` e `extrude_factor` (× 100), `fan.speed` (× 100) e
    `gcode_move.homing_origin[2]` menos o valor do começo da impressão (Z somado nesta impressão).
- Se a consulta falhar com 503 (Klipper desconectado do Moonraker), o driver lê `GET /server/info` e
  devolve o `klippy_state` como erro, em vez de "sem conexão".
- Ações: `POST /printer/print/pause|resume|cancel`. Ajustes: `POST /printer/gcode/script` com
  `M104 S`, `M140 S`, `M220 S`, `M221 S`, `M106 S` (0–255) e `SET_GCODE_OFFSET Z_ADJUST=<diferença> MOVE=1`.
- Chave de API: cabeçalho `X-Api-Key`. 401/403 → "o Moonraker pediu login: confira a chave de API".

## Camada e tempo restante

`GET /server/files/metadata?filename=<arquivo>` uma vez por arquivo (guardado em memória): `estimated_time`,
`layer_height`, `first_layer_height`, `object_height`, `layer_count`.

- Camada: `print_stats.info.current_layer`/`total_layer` quando vêm (`SET_PRINT_STATS_INFO`). Senão,
  como o Mainsail: `ceil((z - primeira) / altura + 1)` com o `z` de `gcode_move.gcode_position`, e total
  `layer_count` ou `ceil((altura_do_objeto - primeira) / altura + 1)`. A camada calculada só sobe dentro
  do mesmo arquivo (um z-hop não faz voltar nem gera foto a mais).
- Tempo restante: `estimated_time - print_duration` (como o "slicer" do Mainsail), congelado na pausa.
  Sem `estimated_time`, o Vigia estima pela velocidade do progresso (spec 09).

## Configuração

`PrinterConfig.api_key` (segredo; a API devolve `api_key_set`), com `host` e `port` (7125). `configured`
pede o `host`; `connection_key` = `("moonraker", host, port, api_key)`. No formulário, a parte de rede
(endereço e porta) é a mesma das Flashforge (`data-driver="flashforge moonraker"`), com o rótulo
"Endereço (IP ou nome)" e o teclado comum no celular; a chave fica num bloco só do Moonraker.

## Decisões técnicas e alternativas consideradas

- **Decisão:** HTTP com consulta a cada `poll_seconds`, como as outras. **Alternativa:** WebSocket com
  inscrição nos objetos. **Motivo:** mesmo modelo do resto do Vigia e nada a manter aberto; 5 s basta.
- **Decisão:** Z por `Z_ADJUST` (diferença), porque o `homing_origin` pode já ter um valor da macro de
  início; o painel mostra só o que foi somado nesta impressão, como nas Marlin.
- **Decisão:** sem luz no perfil: não há um jeito único no Klipper.

## Riscos e pontos abertos

- Testado só contra o Moonraker falso dos testes; falta uma impressora real (o usuário da comunidade).
- `display_status.progress` depende de o fatiador gravar M73; sem ele, o progresso por bytes do arquivo
  anda menos linear e a estimativa do Vigia oscila mais.
- Moonraker atrás do Mainsail na porta 80 (`/printer/...` via proxy) funciona trocando a porta para 80.
