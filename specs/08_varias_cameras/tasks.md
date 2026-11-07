# Tasks: Várias câmeras por impressora

**Status:** Implementada

- [x] `config.json` v3: lista `cameras`, `id`/`name`, migração da v2 com cópia, `timelapse.camera` _(US-08.1)_
- [x] `ConfigStore`: criar, alterar, remover e tornar principal; limite de 4 _(US-08.1)_
- [x] Monitor: uma `Camera` por câmera, principal, `photo()`, câmera do timelapse fixa na gravação _(US-08.3)_
- [x] API: rotas das câmeras, `?camera=` no vídeo e na foto, `largura` na foto, webcam repetida _(US-08.1)_
- [x] Telegram: `/foto` em álbum (`sendMediaGroup`), avisos com a principal ou a que tiver imagem _(US-08.3)_
- [x] Configurações: abas, nome, tornar principal, remover, câmera do timelapse _(US-08.1, US-08.3)_
- [x] Painel: grade/uma só embaixo da imagem, lembrada no navegador, limite de transmissões _(US-08.2)_
- [x] Testes: migração, CRUD, API com duas câmeras de vídeo, Telegram com álbum
- [x] E2E no navegador: 3 + 2 câmeras, grade, uma só, recarregar, Configurações, celular escuro
- [ ] Testar com duas webcams USB reais no mesmo computador (banda do USB 2.0: talvez 720p em MJPG)
