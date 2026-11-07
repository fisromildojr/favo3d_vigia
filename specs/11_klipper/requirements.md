# Requirements: Klipper pelo Moonraker

**Status:** Implementada; falta testar numa impressora real
**Depende de:** `02_multi_impressoras`, `03_timelapse`, `06_ajustes`, `09_tempo_restante`

## Contexto

Quem usa Klipper (Voron, Ender com Raspberry Pi, Sovol SV06/SV07 Klipper, impressoras com Mainsail ou
Fluidd) não consegue usar o Vigia: o perfil Marlin pelo USB não serve, porque a porta USB da placa é do
próprio Klipper e ele não fala G-code por ela. Toda instalação com Mainsail/Fluidd tem o **Moonraker**,
uma API HTTP (porta 7125) com o estado da impressão e comandos. Um usuário da comunidade já vai usar o
Vigia com Klipper.

## User Stories

### US-11.1: cadastrar uma impressora Klipper

Como dono de uma impressora com Klipper, eu quero escolher "Klipper (Moonraker)" e informar o endereço,
para o Vigia acompanhar a impressora pela rede.

- O SISTEMA DEVE oferecer o modelo "Klipper (Moonraker)", com endereço (IP ou nome, como
  `mainsailos.local`) e porta (padrão 7125).
- O SISTEMA DEVE aceitar uma **chave de API** opcional, para Moonrakers que exigem login; ela NÃO DEVE
  sair pela API nem aparecer de novo na tela depois de salva, e campo vazio mantém a salva.
- QUANDO o usuário testa a conexão, O SISTEMA DEVE mostrar o nome do computador do Klipper, a versão e o
  estado; SE o Moonraker pedir login, ENTÃO DEVE dizer que falta (ou está errada) a chave de API.

### US-11.2: acompanhar e controlar

- O SISTEMA DEVE mostrar estado, arquivo, progresso, camada, temperaturas do bico e da mesa, tempo
  decorrido e tempo restante, como nas outras impressoras.
- O SISTEMA DEVE pausar, retomar e cancelar pelo Moonraker, com os mesmos avisos no Telegram.
- QUANDO o Klipper estiver desligado, em erro ou reiniciando (`shutdown`, `error`, `startup`), O SISTEMA
  DEVE mostrar isso como erro/ocupada e avisar, em vez de dizer que a impressora sumiu.
- O SISTEMA DEVE oferecer, com impressão ativa, temperatura do bico e da mesa, velocidade, fluxo,
  ventoinha da peça e Z (por baby-step, somando nesta impressão), com os valores atuais.

### US-11.3: camada e tempo restante

- QUANDO o fatiador informa as camadas (`SET_PRINT_STATS_INFO`), O SISTEMA DEVE usá-las.
- SE não informa, ENTÃO O SISTEMA DEVE calcular a camada pela altura do bico e pelos dados do arquivo
  (altura de camada e da primeira camada), como o Mainsail, sem voltar de camada num z-hop.
- QUANDO o arquivo traz o tempo estimado pelo fatiador, O SISTEMA DEVE mostrar o tempo restante a partir
  dele; senão, vale a estimativa do Vigia (spec 09).
- O timelapse DEVE tirar uma foto por camada sem nenhuma linha extra no fatiador.

## Fora de escopo

- Luz (cada Klipper liga a sua de um jeito: `output_pin`, `led`, dispositivo de energia do Moonraker).
- Enviar arquivos, mover eixos, macros e calibração: ficam no Mainsail/Fluidd.
- Impressoras com Klipper fechado e sem Moonraker (AD5X, Creality K1 sem root).
- Login por usuário e senha do Moonraker (só chave de API).
