# Favo 3D Vigia

Câmera não oficial e assistente local para impressoras 3D: **Flashforge pela rede** (AD5X,
Adventurer 5M / 5M Pro, Creator 5), **Klipper pela rede** (qualquer uma com Moonraker: Mainsail ou Fluidd),
**Bambu Lab pela rede** (A1 e A1 mini, com a câmera delas) e **Marlin pelo USB** (Creality Ender 3 V3 SE
e afins), várias ao mesmo tempo.
Faz parte da linha **Favo 3D** de ferramentas para quem imprime em 3D.

- **Painel no navegador** (computador ou celular): um bloco por impressora, com imagem ao vivo,
  progresso, tempo restante e hora do fim, temperaturas, pausar, retomar, cancelar e luz (quando a
  impressora tem).
- **Qualquer câmera**, até 4 por impressora: webcam USB ligada ao computador, câmera IP (RTSP/MJPEG) ou
  a câmera da própria Bambu Lab A1.
- **Ajustes durante a impressão**: temperatura do bico e da mesa e, conforme a impressora, velocidade,
  fluxo, ventoinha e ajuste fino do Z, pelo painel ou pelo Telegram (`/ajustar bico 215`).
- **Calibração** (Ender 3 V3 SE e Marlin): nivelamento da mesa com a malha em cores e calibração de
  temperatura do bico e da mesa, com a impressora parada.
- **Avisos no Telegram** com foto e o nome da impressora: início, pausa, fim, cancelamento e queda de
  conexão. Pelo Telegram dá para pedir `/status` e `/foto`, ou mandar `/pausar`, `/retomar`,
  `/cancelar` e `/luz` (com mais de uma impressora: `/pausar ender`, `/pausar 2` ou pelos botões).
- **Tudo local**: nada passa por servidor de terceiros (só o Telegram, se você ativar).
- **Timelapse**: uma foto por camada e um vídeo MP4 no fim de cada impressão, para assistir e baixar
  no painel (menu Timelapses) e receber no Telegram. Ver abaixo como ativar na Ender.
- *Em breve:* IA local de visão que detecta impressão que "deu ruim" e pausa sozinha.

## Instalação

Precisa de Docker com o plugin Compose, num computador na mesma rede das impressoras Flashforge,
Klipper e Bambu Lab e/ou ligado pelo USB às impressoras Marlin.

```bash
git clone https://github.com/fisromildojr/favo3d_vigia.git favo3d-vigia
cd favo3d-vigia
docker compose up -d
```

Abra `http://<ip-deste-computador>:8090` e siga o assistente: idioma, primeira impressora, câmera e
Telegram. Câmera e Telegram podem ficar para depois. As outras impressoras entram em
**Configurações › Impressoras › Adicionar impressora**.

Toda a configuração fica no volume `vigia-data`. Atualizar ou recriar o container não apaga nada:

```bash
git pull && docker compose up -d --build
```

Quem vem da 0.1 não precisa refazer nada: a configuração é convertida sozinha, e o arquivo antigo
fica guardado como `config.v1.json` no volume.

### Opções (`.env`)

Copie `.env.example` para `.env` se quiser mudar algo:

| Variável | Padrão | Para quê |
|---|---|---|
| `VIGIA_PORT` | `8090` | Porta do painel |
| `TZ` | `America/Sao_Paulo` | Fuso dos eventos |
| `VIDEO_GID` | `44` | GID do grupo `video` (`getent group video`) |
| `DIALOUT_GID` | `20` | GID do grupo `dialout`, dono das portas USB (`getent group dialout`) |
| `PRINTER_PROFILE` | `flashforge-ad5x` | Modelo da primeira impressora no primeiro uso |
| `PRINTER_HOST` | — | IP da primeira impressora (Flashforge) no primeiro uso |
| `PRINTER_SERIAL` | — | Porta USB da primeira impressora (Marlin) no primeiro uso |
| `TELEGRAM_TOKEN` | — | Token do bot no primeiro uso |

### Webcams e impressoras USB

O compose monta o `/dev` do computador **só leitura** em `/hostdev` e libera apenas webcams
(`c 81:*`) e portas seriais USB (`c 188:*` para chips CH340/FTDI/CP210x, `c 166:*` para `ttyACM`), sem
`privileged`. Por isso o que for plugado depois de o container subir também aparece na lista. Se não
aparecer, confira `ls /dev/video* /dev/serial/by-id/` no computador, o `VIDEO_GID` e o `DIALOUT_GID`.

Dicas de câmera: de frente para a mesa, com a peça inteira no quadro e boa luz. Para a IA, 1280×720
já basta. Cada webcam USB só pode ser usada por uma câmera; uma câmera IP pode se repetir.

**Várias câmeras:** cada impressora aceita até 4 (Configurações › impressora › Câmera › *+ Adicionar
câmera*), por exemplo uma de fora mostrando a impressora inteira e outra só na mesa. No painel, os
botões embaixo da imagem mostram em **grade** ou **uma só**. A primeira é a principal (fotos dos
avisos); `/foto` no Telegram manda todas. Duas webcams no mesmo USB 2.0 podem não caber a 1080p:
use 1280×720.

### Telegram

1. No Telegram, fale com o [@BotFather](https://t.me/BotFather), mande `/newbot` e copie o token.
2. Cole o token em **Configurações › Telegram** e salve.
3. Toque em **Abrir o bot e parear**. Só chats pareados recebem avisos e podem dar comandos. O
   código é de uso único, e um chat que erra o código 5 vezes fica bloqueado por uma hora.

## Impressoras

| Impressora | Conexão | Status |
|---|---|---|
| Flashforge AD5X (firmware 3.1.8) | Rede, TCP 8899 ou API 8898 (Somente LAN) | Testada: status, luz. Pausar/retomar/cancelar testados só com ela parada. Modo Somente LAN ainda não testado na máquina |
| Flashforge Adventurer 5M / 5M Pro | Rede, TCP 8899 | Mesmo protocolo; não testada |
| Flashforge Creator 5 (firmware 2.0.0) | Rede, só API 8898 (Somente LAN obrigatório) | Testada: estado, progresso, camada, temperaturas (da cabeça em uso) e tempo restante. Pausar/retomar/cancelar e ajustes ainda não testados; temperatura não se ajusta pelo Vigia |
| Creality Ender 3 V3 SE (firmware Creality 1.0.9) | USB, 115200 baud | Testada: status, temperaturas, pausar, retomar e cancelar |
| Klipper com Moonraker (Voron, Ender/Sovol/Anycubic com Klipper, Mainsail, Fluidd) | Rede, HTTP 7125 | Testada com um Moonraker simulado; falta uma impressora real |
| Bambu Lab A1 e A1 mini | Rede, MQTT 8883 + câmera 6000 | Testada com uma A1 simulada; falta uma impressora real |
| Outras com Marlin 2 (Ender 3/5, Anycubic, Sovol…) | USB | Perfil genérico; não testadas |

**Flashforge:** o Vigia usa o protocolo de rede na porta 8899, o mesmo de fatiadores e apps de
terceiros. Não é preciso modo LAN, root nem trocar o firmware.

**Modo Somente LAN (opcional, AD5X):** ligando o "Somente LAN" na tela da impressora (Configurações ›
Rede) e também no Vigia (Configurações › impressora), com o código de acesso que a impressora mostra,
o Vigia passa a usar a API HTTP dela (porta 8898). Ganha o tempo restante calculado pela impressora e
os ajustes de velocidade, ventoinha e Z durante a impressão. O app e a nuvem da Flashforge deixam de
acessar a impressora; o Orca continua funcionando (com o mesmo código).

**Creator 5:** ela não tem a porta 8899, então o Somente LAN é obrigatório: ligue na tela da
impressora e informe o IP e o código de acesso. O número de série vem sozinho (descoberta UDP 48899).
A câmera dela entra como câmera IP: `http://<ip-da-impressora>:8080/?action=stream`.

**Klipper (Moonraker):** escolha "Klipper (Moonraker)" e informe o mesmo endereço que você abre no
navegador para ver o Mainsail ou o Fluidd (IP ou nome, como `mainsailos.local`), com a porta 7125. O
Vigia mostra estado, progresso, camada, temperaturas e tempo restante (pelo tempo estimado do fatiador),
pausa, retoma, cancela e ajusta bico, mesa, velocidade, fluxo, ventoinha e Z. A camada vem do
`SET_PRINT_STATS_INFO` do fatiador ou, sem ele, é calculada pela altura, então o timelapse sai com uma
foto por camada sem mexer no fatiador. Se o Moonraker pedir login, informe a chave de API ou libere o IP
do computador do Vigia em `trusted_clients` (seção `[authorization]` do `moonraker.conf`). Luz,
macros, envio de arquivos e calibração continuam no Mainsail/Fluidd. Impressoras com Klipper fechado
(AD5X, Creality K1 sem root) não têm Moonraker e não entram aqui.

**Bambu Lab A1 e A1 mini:** informe o IP, o número de série e o código de acesso, que aparecem na tela
da impressora (Configurações › Rede e › Dispositivo). O Vigia conversa com ela pela rede local, sem a
nuvem da Bambu, e mostra estado, progresso, camada, temperaturas e o tempo restante que ela calcula. Na
câmera, escolha **Câmera da impressora (Bambu)**: não precisa de webcam. Para **pausar, retomar,
cancelar e ajustar** (bico, mesa, ventoinha e velocidade nos 4 níveis da Bambu), ligue na impressora o
**Modo Somente LAN** e o **Modo Desenvolvedor** (Configurações › Rede); sem eles, os firmwares desde 2025
só deixam o Vigia acompanhar. Com o Somente LAN, o app Bambu Handy e a nuvem deixam de acessar a
impressora; o Bambu Studio e o Orca continuam pela rede. AMS, envio de arquivos e luz ficam no Bambu
Studio. O protocolo não é oficial (documentado pela comunidade) e pode mudar com o firmware.

**Marlin pelo USB:** você continua imprimindo pelo **cartão SD**, como sempre. O Vigia acompanha a
impressão (progresso, arquivo, temperaturas) e pode pausar (`M25`), retomar (`M24`) e cancelar
(`M524`). Ele nunca manda o G-code pelo cabo, então, se o computador desligar ou o cabo soltar, a
impressão continua. Enquanto o Vigia estiver conectado, outros programas (Cura, OctoPrint,
Pronterface) não conseguem abrir a mesma porta.

> Placas antigas com Arduino (Ender 3 de primeira geração, Anet...) **reiniciam** quando um programa
> abre a porta USB. Nelas, deixe o Vigia conectado **antes** de começar a imprimir. A Ender 3 V3 SE e
> as placas de 32 bits normalmente não têm esse problema.

**Ajustes durante a impressão:** só aparecem com uma impressão em andamento e respeitam os limites do
perfil (por exemplo, o bico da Ender não desce de 180 °C, abaixo disso ela para de extrudar). Nas
Flashforge, por enquanto só temperatura: velocidade, fluxo e Z só existem na API HTTP delas, que fica
fechada sem o modo LAN.

Quer seu modelo na lista? Os perfis ficam em [`app/printer/profiles.json`](app/printer/profiles.json):
copie um parecido, ajuste e mande um PR.

## Timelapse

Ative em **Configurações › impressora › Timelapse**. O Vigia tira uma foto a cada camada nova e, quando
a impressão termina (ou é cancelada), monta um vídeo MP4 (H.264) que toca no navegador, no celular e
no Telegram. Os 30 vídeos mais recentes de cada impressora ficam no volume (`/data/timelapse`); os mais
antigos são apagados sozinhos, e o Vigia não grava com menos de 1 GB livre.

- **Flashforge (AD5X, Adventurer 5M, Creator 5), Klipper e Bambu Lab:** a impressora informa a camada; não precisa
  fazer nada.
- **Ender 3 V3 SE e outras Marlin pelo USB:** a impressora não informa a camada. Coloque no G-code de
  troca de camada do perfil dela no fatiador a linha

  ```gcode
  M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]
  ```

  OrcaSlicer/Bambu Studio/Creality Print: *Editar predefinições › G-code da máquina › G-code de mudança
  de camada*. PrusaSlicer: *G-code personalizado › After layer change G-code*. Cura: script de
  pós-processamento *Insert at layer change* com `M118 VIGIA_LAYER`. A impressora devolve esse texto
  pela USB a cada camada, mesmo imprimindo do cartão, e a tela de Configurações confirma quando ele
  chegou. Sem a linha, o Vigia tira uma foto a cada tantos segundos (ajustável).

## Desenvolvimento

```bash
uv sync
uv run pytest
DATA_DIR=./data uv run uvicorn app.main:app --reload --port 8090
```

Sem impressora por perto, use as impressoras falsas (simulam uma impressão de 5 minutos):

```bash
uv run python -m tests.fake_printer --port 8899 --print "Teste.3mf" --seconds 300   # Flashforge
uv run python -m tests.fake_marlin --print "Teste.gcode" --seconds 300              # Marlin; mostra a porta (/dev/pts/N)
uv run python -m tests.fake_moonraker --port 7125 --print "Teste.gcode" --seconds 300  # Klipper
uv run python -m tests.fake_bambu --port 8883 --print "Benchy" --seconds 300           # Bambu A1 (mostra série e código)
```

O projeto segue **Spec-Driven Development**: comece por [`specs/README.md`](specs/README.md) e
[`specs/constitution.md`](specs/constitution.md).

## Segurança

O painel não tem senha nesta versão: use-o só na rede de casa, e não exponha a porta na internet.
Pedidos de outro site aberto no navegador são recusados (checagem de `Origin`). O token do Telegram,
os códigos de acesso das Flashforge e Bambu e a chave de API do Moonraker ficam no volume com permissão `600` e
nunca são devolvidos pela API.

## Licença

Copyright (C) 2026 Romildo Alves de Souza Junior <contato@romildo.dev>

Código sob a [GNU AGPL-3.0](LICENSE) (ou versão posterior). Você pode usar, estudar, modificar e
redistribuir o Vigia, inclusive em uso comercial (por exemplo, numa fazenda de impressão que vende
peças). Em troca, quem distribuir uma versão modificada, ou oferecê-la a outras pessoas pela rede
(como serviço online), tem que publicar o código-fonte dessa versão sob a mesma licença. Sem garantia.

- As fontes Inter e Sora (`app/static/fonts/`) seguem a [SIL Open Font License 1.1](app/static/fonts/OFL.txt).
- O nome **Favo 3D** e o logo (`app/static/brand/`) não fazem parte da licença: versões derivadas
  devem usar outro nome e outra marca.
- A imagem Docker inclui o FFmpeg baixado pelo pacote `imageio-ffmpeg`, com licença própria (LGPL/GPL).
- Projeto independente, sem ligação com a Flashforge ou a Creality; os nomes das impressoras são
  marcas dos seus donos.

---

## English

**Favo 3D Vigia** is an unofficial camera and local assistant for 3D printers: Flashforge over the
network (AD5X, Adventurer 5M, Creator 5), Klipper over the network (any printer with Moonraker: Mainsail or
Fluidd), Bambu Lab A1 / A1 mini over the local network (with their built-in camera; LAN Only + Developer
Mode needed to pause and adjust) and Marlin over USB (Creality Ender 3 V3 SE and similar), several at once. Live dashboard (progress, time left, pause, resume, cancel, light), up to 4 USB or IP cameras per printer (grid or
one at a time), and Telegram
alerts with photos and commands. Optional Flashforge LAN-only mode (printer API with the access code)
adds printer-side time left and speed, fan and Z adjustments on the AD5X. USB printers keep printing from the SD card; Vigia only follows and
controls the job. Per-layer timelapse with an MP4 at the end of each print (Marlin printers need one
line in the slicer's layer change G-code: `M118 VIGIA_LAYER {layer_num+1}/[total_layer_count]`).
Coming soon: local vision AI that pauses failed prints. Run
`docker compose up -d`, open `http://<this-computer>:8090` and follow the setup wizard (the interface
is available in English). Everything is stored in the `vigia-data` volume.

Copyright (C) 2026 Romildo Alves de Souza Junior <contato@romildo.dev>.
**License:** GNU AGPL-3.0 or later (see [`LICENSE`](LICENSE)): anyone who distributes a modified
version, or offers it to others over a network, must publish its source under the same license. The
Inter and Sora fonts are under the SIL Open Font License 1.1; the **Favo 3D** name and logo are not
covered by the license. The Docker image bundles FFmpeg (via `imageio-ffmpeg`) under its own license.
Not affiliated with Flashforge or Creality.
