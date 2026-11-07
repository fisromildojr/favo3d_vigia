# Tasks: Ajustes durante a impressão

**Status:** Implementada; falta testar nas máquinas imprimindo

- [x] `base.py`: `Driver.adjust`, campos `speed`/`flow`/`fan`/`z_offset` _(US-06.1)_
- [x] Marlin: comandos e leitura de `M220`/`M221`/`FAN0@`; Z por impressão com `P0` _(US-06.1, US-06.4)_
- [x] Flashforge: `~M104`/`~M140` com controle
- [ ] Testar na AD5X parada (`~M104`, `~M140`) e ver se ela aceita `~M220`, `~M221`, `~M106`
- [x] Perfis: `adjust` com limites por modelo _(US-06.1)_
- [x] Monitor: validação, evento `adjusted` _(US-06.1, US-06.3)_
- [x] API `ajustar`; painel com a seção Ajustes _(US-06.1)_
- [x] Telegram `/ajustar` _(US-06.2)_
- [x] Testes contra as impressoras falsas, monitor, API e Telegram
- [x] Testar na Ender imprimindo
- [ ] Testar na AD5X (só parada; ela imprimindo, não)
- [x] Velocidade e fluxo mudados pelo Vigia voltam a 100% no fim da impressão (Marlin)
- [x] Painel junta cliques seguidos num ajuste só
