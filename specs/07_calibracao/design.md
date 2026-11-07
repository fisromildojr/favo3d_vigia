# Design: Calibração pelo painel

## Comandos (Marlin; conferidos no código da Ender 3 V3 SE, `CrealityOfficial/Ender-3V3-SE`)

| Calibração | Sequência | Observações |
|---|---|---|
| `leveling` | `G28`, `G29`, `M500`, `M420 V` | O `G29` da Creality zera a malha, desliga aquecimento e ventoinha durante a medição, salva (`settings.save()`), faz `G28` e sobe o Z 10 mm. `M420 V` imprime a malha (`Bilinear Leveling Grid:`). |
| `pid_nozzle` | `M303 E0 S<t> C8 U1`, `M500` | Mesmo número de ciclos da tela (`C8`). `U1` aplica o resultado. |
| `pid_bed` | `M303 E-1 S<t> C8 U1`, `M500` | |

Saída do `M303`: `PID Autotune start`, uma linha ` bias: … min: … max: …` por ciclo,
` Kp: … Ki: … Kd: …`, `PID Autotune finished!` ou `PID Autotune failed! …`. Interromper: `M108`
(o firmware tem `EMERGENCY_PARSER`, então ele é lido mesmo com a impressora presa no `M303`), depois
`M104 S0`/`M140 S0`.

Durante a calibração a impressora fica presa num comando por minutos; ela manda `busy: processing`
a cada 2 s (`HOST_KEEPALIVE_FEATURE`). O driver relaxa o limite de "ok que nunca chegou" para 40 min
enquanto há calibração.

## Edição da malha

`M421 I<coluna> J<linha> Z<valor>` por ponto alterado, depois `M500` e `M420 V` para conferir. **Nunca
`G29 W`**: o `G29` da Creality zera a malha inteira logo no começo, antes de olhar os parâmetros, então
editar um ponto apagaria os outros 15. Se algum `M421` responder `Error`, o Vigia manda `M501`
(recarrega a EEPROM) e não salva.

## Parafusos da mesa

`app/printer/screws.py`: interpolação bilinear da malha nas posições dos parafusos (perfil
`bed_screws`). Na Ender 3 V3 SE: cantos a 30 mm das bordas (`LEVEL_CORNERS_INSET_LFRB`), área da malha
X 3–195,75 e Y 3–207 (margens do firmware + offset do sensor X −24,25 Y −15), rosca M4 (0,7 mm/volta,
a mais citada; não confirmada pela Creality). Referência: o parafuso que deixa o menor total para
girar (o Klipper usa o primeiro). É estimativa: o Klipper mede sobre o parafuso; aqui vem da malha.

## Camadas

- `Driver.calibrate(kind, temp)`, `Driver.calibration()` (estado), `Driver.stop_calibration()`.
- Marlin: máquina de estados no `_poll`: manda o próximo comando da fila quando o anterior respondeu
  `ok`; guarda as linhas recebidas; ao fim interpreta o resultado (malha ou Kp/Ki/Kd). Se o `M303`
  falhar, o `M500` não é mandado.
- Perfil: `calibrate: {leveling: {}, pid_nozzle: {default, min, max}, pid_bed: {default, min, max}}`.
  No Marlin genérico, o nivelamento só aparece se o `M115` anunciar `AUTOLEVEL`.
- Monitor: valida (perfil, pronta, sem calibração rodando, temperatura), emite `calibration_started`,
  `calibrated`, `calibration_failed`. Snapshot com `calibrate` (opções) e `calibration` (atual/última).
- API: `POST /api/impressoras/{id}/calibrar {kind, temp?}`, `POST …/calibrar/parar`.
- Painel: seção "Calibração" (fechada por padrão) com os botões, a confirmação, o andamento e o último
  resultado (malha em tabela com cores).

## Fora do escopo

Offset do Z (`M8015`/papel), calibração pela rede nas Flashforge (comandos não documentados), Telegram
para iniciar calibração.
