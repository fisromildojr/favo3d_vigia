# Tasks: Várias impressoras e impressoras USB

**Status:** Implementada (v0.2.0)

## Drivers e dados

- [x] `app/printer/base.py`: tipos comuns e interface `Driver`; Flashforge vira um `Driver` _(US-02.3)_
- [x] `app/printer/marlin.py`: USB com fila por `ok`, relatórios automáticos, pausa por arquivo aberto,
      `M524` com plano B, porta exclusiva sem mexer no DTR _(US-02.3)_
- [x] `app/printer/profiles.json`: AD5X, Adventurer 5M, Ender 3 V3 SE, Marlin genérico _(US-02.4)_
- [x] `app/devices.py`: `/hostdev` e portas seriais por `/dev/serial/by-id` _(US-02.3, US-02.6)_
- [x] Configuração versão 2 com `printers[]`, migração da 0.1 com cópia em `config.v1.json` _(US-02.1, US-02.2)_

## Serviços

- [x] `PrinterMonitor` por impressora e `Fleet`; eventos com `printer_id` e `printer` _(US-02.1, US-02.5)_
- [x] Telegram: nome nos avisos, `/status` e `/foto` de todas, escolha por botão, nome ou número _(US-02.5)_

## API e interface

- [x] Rotas `/api/impressoras…`, `/api/perfis`, `/api/portas-seriais`; conflito de porta e webcam _(US-02.1)_
- [x] Painel com um bloco por impressora e atalhos; luz e camada só com o recurso _(US-02.4, US-02.5)_
- [x] Configurações com lista, editor (conexão + câmera) e remoção com confirmação _(US-02.1)_
- [x] Assistente cria a primeira impressora com o perfil escolhido _(US-02.1)_

## Deploy

- [x] Compose com `c 188:*`, `c 166:*` e `DIALOUT_GID`; `HOST_DEV_DIR`; `PRINTER_PROFILE` e `PRINTER_SERIAL` _(US-02.6)_

## Testes

- [x] Ender falsa num pty (`tests/fake_marlin.py`): imprimir, pausar (também pela tela), retomar,
      cancelar, fim, sem `M524`, sem `M27 C`, ocupada aquecendo, reset, porta ocupada e inexistente
- [x] Migração da 0.1, CRUD de impressoras, variáveis de ambiente
- [x] Telegram com duas impressoras: age direto, pergunta qual, por nome/número, cancelar confirma
- [x] API: impressora USB de ponta a ponta, conflitos, editar/remover, perfis
- [x] Chrome: assistente → painel → adicionar Ender → painel com as duas → pausar/retomar; celular escuro

## Pendente na máquina real

- [ ] Ender 3 V3 SE pelo USB: abrir a porta não reinicia a placa? Respostas de `M115`, `M27 C`, `M524`
- [ ] Pausar e retomar a Ender durante uma impressão real
- [ ] Container com a Ender plugada (grupo `dialout`, `/dev/serial/by-id` dentro do `/hostdev`)
