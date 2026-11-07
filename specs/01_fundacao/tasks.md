# Tasks: Fundação

**Status:** Implementada (v0.1.0)

## Protocolo e serviços

- [x] Cliente TCP 8899 com parsers e estados normalizados _(US-01.2, US-01.3)_
- [x] Monitor com transições e eventos `started/paused/resumed/finished/cancelled/error/offline/online` _(US-01.2)_
- [x] Câmera: webcam, IP e arquivo; reconexão; rotação/espelho; lista de webcams _(US-01.4)_
- [x] Bot do Telegram: token, pareamento, bloqueio, comandos, avisos com foto _(US-01.5)_
- [x] Configuração atômica em `DATA_DIR`, pré-preenchida por variáveis de ambiente _(US-01.1)_

## Interface

- [x] Assistente de 4 passos, com Pular _(US-01.1)_
- [x] Painel: câmera ao vivo, estado, progresso, temperaturas, botões, eventos _(US-01.2, US-01.3)_
- [x] Configurações com prévia da câmera e pareamento do Telegram _(US-01.4, US-01.5)_
- [x] Português e inglês; tema claro e escuro; celular sem rolagem lateral

## Deploy

- [x] Dockerfile (usuário sem privilégios, healthcheck) e docker-compose com volume e acesso a webcams _(US-01.1)_

## Testes

- [x] Parsers com respostas reais da AD5X; cliente contra impressora falsa
- [x] Ciclo completo de impressão, pausa na tela, cancelar × concluir, queda e volta
- [x] Telegram: pareamento, estranho sem acesso, bloqueio, cancelar com confirmação, avisos
- [x] API: primeiro acesso, assistente, Origin de outro site, token mascarado, idioma
- [x] Câmera com vídeo gerado no teste
- [x] Teste ponta a ponta no Chrome (assistente → painel → pausar/retomar → diálogo de cancelar, celular escuro)

## Pendente na máquina real

- [x] Luz na AD5X real: liga e desliga, `LED` acompanha (2026-11-03)
- [x] Pausar/retomar/cancelar com a AD5X ociosa: aceitos e ignorados, sem erro
- [x] Estado depois de uma impressão: `READY`, progresso `0/100`, sem arquivo
- [ ] Pausar e retomar durante uma impressão real
- [ ] Ver se ela passa por `COMPLETED` no fim (o log `vigia.monitor` registra cada estado bruto)
- [ ] Enviar do Orca com o Vigia consultando a impressora (os dois usam a porta 8899)
- [ ] Testar com a webcam real
