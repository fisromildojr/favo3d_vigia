# Specs — Spec-Driven Development

Mesmo fluxo do Favo 3D: nenhuma feature entra no código sem antes ter o *o quê* (`requirements.md`),
o *como* (`design.md`) e o *passo a passo* (`tasks.md`) escritos aqui. Novas specs partem de
`_template/` (`cp -r specs/_template specs/<nn>_<nome>`). Os princípios estão em
[`constitution.md`](constitution.md).

| Pasta | Assunto | Status |
|---|---|---|
| `01_fundacao` | Docker com assistente, protocolo da impressora, painel, câmera e Telegram | Implementada |
| `02_multi_impressoras` | Várias impressoras, perfis e impressoras Marlin pelo USB (Ender 3 V3 SE) | Implementada |
| `03_timelapse` | Foto por camada e vídeo no fim da impressão | Implementada; falta testar a marcação na Ender real |
| `04_deteccao_falhas` | Detector rápido + confirmação por IA de visão local, só avisando | Planejada |
| `05_pausa_automatica` | Pausa automática calibrada, com foto e botões no Telegram | Planejada |
| `06_ajustes` | Ajustes durante a impressão: temperaturas, velocidade, fluxo, ventoinha e Z | Implementada e testada na Ender |
| `07_calibracao` | Nivelamento da mesa e PID do bico e da mesa pelo painel (Marlin) | Implementada; falta testar na máquina |
| `08_varias_cameras` | Até 4 câmeras por impressora; painel em grade ou uma só | Implementada |
| `09_tempo_restante` | Tempo restante e hora do fim no painel e no Telegram | Implementada; falta conferir numa impressão real |
| `10_somente_lan` | Modo Somente LAN da Flashforge: API 8898 com código, tempo da impressora, velocidade/ventoinha/Z na AD5X | Implementada; falta testar na AD5X |
| `11_klipper` | Impressoras Klipper pelo Moonraker: estado, pausa, ajustes, camada e tempo restante | Implementada; falta testar numa impressora real |
| `12_bambu` | Bambu Lab A1 e A1 mini: MQTT local, câmera da impressora, pausa e ajustes | Implementada; falta testar numa A1 real |
| `13_creator_5` | Flashforge Creator 5: só a API 8898, número de série pela descoberta UDP, cabeça em uso | Implementada; leitura testada na máquina, comandos não |
