# Design: Ajustes durante a impressão

## Tipos de ajuste

| Chave | O quê | Unidade | Marlin (USB) | Flashforge (TCP 8899) |
|---|---|---|---|---|
| `nozzle` | alvo do bico | °C | `M104 S<v>` | `~M104 S<v>` |
| `bed` | alvo da mesa | °C | `M140 S<v>` | `~M140 S<v>` |
| `speed` | velocidade | % | `M220 S<v>` | a verificar |
| `flow` | fluxo | % | `M221 S<v>` | a verificar |
| `fan` | ventoinha da peça | % | `M106 S<v·2,55>` / `M107` | a verificar |
| `z` | baby-step, total desta impressão | mm | `M290 Z<delta> P0` | a verificar |

Leitura dos valores atuais (Marlin): `M220` → `FR:100%`, `M221` → `echo:E0 Flow: 100%`, ventoinha no
`M105` (`FAN0@:128`, 0–255), consultados a cada ciclo só com impressão ativa. O Z é o total que o Vigia
mandou desde que a impressão começou (zera quando começa outra). `P0` no `M290` evita que o firmware
some o baby-step ao offset da sonda (`BABYSTEP_ZPROBE_OFFSET` na Ender 3 V3 SE).

Flashforge: `M104`/`M140` aparecem na documentação da comunidade do protocolo 8899 (com controle,
`~M601 S1`); velocidade, fluxo, ventoinha e Z só têm referência na API HTTP 8898, fechada na AD5X sem
modo LAN. Entram no perfil só depois de testados na máquina.

## Perfis

```json
"adjust": {
  "nozzle": {"min": 180, "max": 260, "step": 5},
  "bed":    {"min": 0,   "max": 100, "step": 5},
  "speed":  {"min": 50,  "max": 150, "step": 10},
  "flow":   {"min": 80,  "max": 120, "step": 5},
  "fan":    {"min": 0,   "max": 100, "step": 10},
  "z":      {"min": -0.3, "max": 0.3, "step": 0.02}
}
```

Ender 3 V3 SE: bico até 260 °C (`HEATER_0_MAXTEMP` 275 − 15), mesa até 100 °C (110 − 10), mínimo do
bico 180 °C (`EXTRUDE_MINTEMP`: abaixo disso ela para de extrudar e a peça se perde).

## Camadas

- `Driver.adjust(kind, value)`; `PrinterStatus` ganha `speed`, `flow`, `fan`, `z_offset` (None quando
  o driver não sabe).
- `PrinterMonitor.adjust(kind, value, by)` valida (impressão ativa, perfil, limites; arredonda para o
  passo), chama o driver e grava o evento `adjusted`.
- API `POST /api/impressoras/{id}/ajustar` `{kind, value}`; `snapshot()` traz `adjust` (limites).
- Painel: seção "Ajustes" no bloco, só com impressão ativa; − e + mandam o valor absoluto.
- Telegram: `/ajustar` com valor absoluto ou relativo; evento `adjusted` não é enviado ao chat.

## Decisões

- **Z só nesta impressão** (confirmado pelo usuário em 2026-11-04, depois do teste na Ender): o `P0`
  faz a tela da Ender continuar mostrando o offset salvo (ex.: −1.47) sem mudar; o total ajustado só
  aparece no painel do Vigia. Quem quiser guardar o valor passa para a tela da impressora.
- Testado na Ender imprimindo (2026-11-04): velocidade, fluxo, ventoinha, bico e Z aceitos; a tela da
  Ender mostra a velocidade alterada pelo USB.

- **Velocidade até 150%** (usuário, 2026-11-04), igual ao limite da tela da AD5X. A Ender aceita de 10% a
  999% pela tela e qualquer valor pelo USB, mas ela mesma limita os movimentos a 250 mm/s (`M203`).

## Fora do escopo

Mover eixos, home, nivelamento, PID, troca de filamento, parada de emergência.
