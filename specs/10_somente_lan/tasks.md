# Tasks: Modo Somente LAN

**Status:** Implementada; falta testar na AD5X

- [x] Driver HTTP: `/detail`, `/control` (trabalho, luz, ajustes), `/checkCode`, erros por `code` _(US-10.2)_
- [x] Config: `lan_mode`, `check_code` (nunca sai pela API), `serial_number`, `http_port` _(US-10.1)_
- [x] API: salvar confere o código; campo vazio mantém; desligar apaga _(US-10.1)_
- [x] Perfil AD5X: `lan_api.adjust` (velocidade, ventoinha, Z)
- [x] Tempo restante da impressora no painel e no Telegram _(US-10.2)_
- [x] Configurações: opção, código (senha), ajuda; assistente também
- [x] Textos em pt-BR e inglês
- [x] Impressora falsa com a API HTTP; testes de driver, API e monitor
- [ ] Ligar no Vigia com o código real e conferir o `/detail` da AD5X (só leitura, pode ser imprimindo)
- [ ] Testar luz e, numa impressão autorizada, velocidade, ventoinha e Z
