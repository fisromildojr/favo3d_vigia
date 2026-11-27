# Changelog

## Não lançado

- **Flashforge Creator 5** (spec `13_creator_5`): novo modelo nas Configurações. Ela não tem o TCP 8899,
  então usa só a API 8898 com o modo Somente LAN obrigatório (código de acesso da tela); o número de
  série vem da descoberta UDP 48899. Estado, progresso, camada, temperatura da cabeça em uso (das 4),
  mesa, tempo restante, luz, pausar/retomar/cancelar e ajustes de velocidade, ventoinha e Z; bico e
  mesa não se ajustam pelo Vigia por enquanto. Leitura testada na máquina (firmware 2.0.0). Impressora
  falsa: `python -m tests.fake_printer --creator5`.
- **Bambu Lab A1 e A1 mini** (spec `12_bambu`): pela rede local (MQTT 8883 com número de série e código
  de acesso, que nunca volta pela API), com estado, progresso, camada, temperaturas e tempo restante da
  impressora. Com o Modo Somente LAN + Modo Desenvolvedor: pausar, retomar, cancelar e ajustar bico,
  mesa, ventoinha e velocidade nos 4 níveis da Bambu (o painel pula de nível em nível); sem eles, a
  recusa da impressora aparece como erro. Nova fonte de câmera **Câmera da impressora (Bambu)** (porta
  6000), usada no painel, no Telegram e no timelapse. A1 falsa para testes (`python -m tests.fake_bambu`).
  Nova dependência: `aiomqtt`.
- Configurações: depois de salvar uma impressora nova (ou trocar o modelo), a lista de câmeras se
  atualiza sem recarregar a página.
- **Impressoras Klipper pelo Moonraker** (spec `11_klipper`): novo modelo "Klipper (Moonraker)", com
  endereço (IP ou nome), porta 7125 e chave de API opcional (nunca volta pela API). Estado, progresso,
  camada (do `SET_PRINT_STATS_INFO` ou pela altura), temperaturas, tempo restante pelo tempo do
  fatiador, pausar/retomar/cancelar e ajustes de bico, mesa, velocidade, fluxo, ventoinha e Z. Klipper
  desligado ou em erro aparece como erro, e não como impressora fora da rede. Moonraker falso para
  testes (`python -m tests.fake_moonraker`).
- **Licença GNU AGPL-3.0 ou posterior** (`LICENSE`, `pyproject.toml`) e seção "Licença" no README;
  texto da SIL OFL 1.1 das fontes Inter e Sora em `app/static/fonts/OFL.txt`. Nome e logo Favo 3D
  ficam fora da licença.
- **Modo Somente LAN da Flashforge** (spec `10_somente_lan`): em Configurações › impressora, a AD5X
  ganhou a opção "Modo Somente LAN (API da impressora)". Ligada, ela exige o código de acesso da tela da
  impressora, que o Vigia confere ao salvar (o número de série vem sozinho) e nunca mostra de volta.
  Com ela o Vigia usa a API HTTP (porta 8898): tempo restante calculado pela impressora e ajuste de
  **velocidade, ventoinha e Z** durante a impressão, no painel e no Telegram. Desligar apaga o código.
  A impressora falsa dos testes também responde a API (código `12345`).
- **Tempo restante** (spec `09_tempo_restante`): painel e `/status` do Telegram mostram "faltam ~1h20 ·
  termina às 14:35". A estimativa vem da velocidade do progresso que o Vigia vê (pausas e aquecimento
  não contam), então funciona nas duas impressoras e volta sozinha depois de reiniciar o Vigia no meio
  da impressão; até ter medida suficiente aparece "calculando o tempo restante".
- Painel: o "há … imprimindo" só aparece depois do primeiro minuto (antes saía "há agora imprimindo").
- **Várias câmeras por impressora** (spec `08_varias_cameras`): até 4, cada uma com nome (por exemplo
  "Visão geral" e "Mesa"). No painel, embaixo da imagem, escolha **Grade** ou uma câmera só; a escolha
  fica guardada no navegador e tocar numa câmera da grade abre só ela. A primeira é a **principal**
  (fotos dos avisos do Telegram); `/foto` manda um álbum com todas. O timelapse pode usar qualquer uma.
  O `config.json` passa para a versão 3 sozinho (cópia em `config.v2.json`).
- **Timelapse** (spec `03_timelapse`): uma foto por camada durante a impressão e um vídeo MP4 (H.264)
  no fim, também quando a impressão é cancelada. Nova página **Timelapses** para assistir, baixar e
  apagar; o vídeo pronto chega no Telegram (até 50 MB). Ativa por impressora em Configurações.
  Flashforge usa a camada que a impressora informa; nas Marlin pelo USB (Ender 3 V3 SE) o fatiador põe
  `M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]` no G-code de troca de camada, e Configurações
  explica onde colar (Orca, Prusa, Cura) e confirma quando as camadas chegam. Sem a marcação, foto a
  cada N segundos. A gravação continua se o Vigia reiniciar no meio da impressão. Guarda os 30 vídeos
  mais recentes por impressora e não grava com menos de 1 GB livre. Nova dependência: `imageio-ffmpeg`.
- Painel e Telegram mostram a camada também na Ender quando o G-code tem a marcação.
- A transmissão ao vivo do painel sai com no máximo 1280 px de largura (a foto e o Telegram continuam
  na resolução da câmera). Duas câmeras Full HD a 15 fps travavam o navegador num quadro a cada 5 s.
- **Reiniciar o Vigia no meio de uma impressão da Ender não atrapalha** (testado na máquina): a porta
  USB fecha e reabre sem reiniciar a placa, e a impressão do cartão continua.
- Marlin: cabo USB solto no meio de uma leitura agora vira "sem conexão" em vez de um erro inesperado.
- Imagem Docker ~400 MB menor: o cache do `uv` não fica mais dentro dela (861 MB já com o ffmpeg).

- **Calibração pelo painel** (spec `07_calibracao`), nas impressoras Marlin com o perfil (Ender 3 V3 SE):
  nivelamento automático da mesa (mostra a malha com cores e a variação; dá para ver a malha salva sem
  medir de novo) e calibração de temperatura (PID) do bico e da mesa, com andamento por ciclo e botão
  de interromper. Só com a impressora parada e com confirmação. Fim e falha avisam no Telegram.
- **Editar a malha salva** ponto a ponto (até 0,3 mm do medido), com conferência depois de salvar, e
  **sugestão de ajuste dos parafusos da mesa** em mm e em voltas, como o `SCREWS_TILT_CALCULATE` do Klipper.
- **Ajustes durante a impressão** (spec `06_ajustes`), no painel e pelo Telegram (`/ajustar`):
  temperatura do bico e da mesa em todas as impressoras; na Ender 3 V3 SE e no Marlin genérico também
  velocidade, fluxo, ventoinha e ajuste fino do Z (baby-step que vale só para a impressão em andamento).
  Cada modelo mostra só o que aceita, com limites no perfil. Todo ajuste fica na lista de eventos.
  Velocidade e fluxo mudados pelo Vigia voltam a 100% no fim da impressão.
- **Flashforge:** o status é lido sem pedir o controle da impressora (`~M601`); o controle fica só para
  pausar, retomar, cancelar e luz. Antes, se o Vigia reiniciasse no meio de uma consulta, a AD5X
  passava a recusar o controle e o painel mostrava "sem conexão" durante a impressão.
- **Ender 3 V3 SE testada na máquina real** (firmware Creality `Marlin V1.0.9_F401`): identificação,
  temperaturas, cartão SD, pausar (`M25`, ela afasta a cabeça e a tela mostra a pausa), retomar
  (`M24`, também pela tela) e cancelar (`M524`).
- Ender 3 V3 SE: depois de cancelar pelo Vigia, a tela dela ficava presa em "imprimindo"; agora o
  Vigia manda `M79 S4` (comando da Creality) quando o cancelamento termina, e a tela volta ao menu sem
  repetir o movimento. Perfis Marlin ganharam `after_cancel` para isso. A porta abre sem reiniciar a placa. O simulador usa a resposta real dela.
- Marlin sem relatório automático do cartão SD (caso da Ender): enquanto ela está presa num comando
  longo (aquecendo no começo da impressão, home), o painel mostra "Ocupada" em vez de "Pronta".
- **Segurança:** os logs do container gravavam o token do bot do Telegram (o `httpx` registra a URL
  de cada requisição). Agora o `httpx` só registra avisos e um filtro esconde tokens em qualquer linha.
- Marlin: cancelar com a impressão **pausada** não desligava o aquecimento (nesse caso o `M524` só fecha
  o arquivo). Agora o Vigia desliga bico, mesa e ventoinha.
- O evento "cancelada" não era registrado quando a impressora ia direto de pausada para ocupada
  (rotina de fim da Ender).
- Pausada, a impressora Marlin continua mostrando o progresso de onde parou.
- Mensagem clara quando o USB falha ao abrir a porta (impressora desligada, cabo ou porta ruim).

## 0.2.0 — 2026-11-04

Spec `02_multi_impressoras`.

- **Várias impressoras** no mesmo Vigia, cada uma com sua conexão e sua câmera. Configurações ganhou
  lista de impressoras com adicionar, editar, testar e remover.
- **Impressoras Marlin pelo USB** (Creality Ender 3 V3 SE e outras): acompanha a impressão do cartão
  SD (progresso, arquivo, temperaturas) e pausa, retoma e cancela. Se o computador desligar, a
  impressão continua.
- **Perfis** de impressora (`app/printer/profiles.json`) preenchem porta, velocidade e recursos; luz e
  camadas só aparecem para quem tem.
- Painel com um bloco por impressora e atalhos no topo; eventos com o nome da impressora.
- Telegram: avisos com o nome da impressora; `/status` e `/foto` de todas; `/pausar ender`,
  `/pausar 2` ou botões para escolher.
- Docker: libera portas seriais USB (`ttyUSB`, `ttyACM`) sem `privileged`; nova variável `DIALOUT_GID`.
- A configuração da 0.1 é convertida sozinha (o original fica em `config.v1.json`).
- O teste de conexão avisa quando a porta da Flashforge não é a 8899.

## 0.1.0 — 2026-11-03

Primeira versão (spec `01_fundacao`).

- Container único com assistente no primeiro acesso e configuração persistida no volume `vigia-data`.
- Status da Flashforge AD5X / Adventurer 5M pela rede (TCP 8899): estado, arquivo, progresso, camada,
  temperaturas.
- Pausar, retomar, cancelar (com confirmação) e luz pelo painel.
- Câmera de terceiro: webcam USB (inclusive plugada depois), RTSP, MJPEG ou arquivo de vídeo, com
  prévia, rotação e espelhamento.
- Bot do Telegram com pareamento por código, avisos com foto e comandos.
- Interface em português e inglês, tema claro e escuro, pensada para celular.
