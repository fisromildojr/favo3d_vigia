# Requirements: Bambu Lab A1 e A1 mini

**Status:** Implementada; falta testar numa A1 real
**Depende de:** `02_multi_impressoras`, `03_timelapse`, `06_ajustes`, `08_varias_cameras`, `09_tempo_restante`

## Contexto

A comunidade pediu as Bambu Lab A1 e A1 mini. Elas conversam na rede local por **MQTT com TLS**
(porta 8883, usuário `bblp`, senha = código de acesso da tela) e têm uma câmera própria que manda JPEG
pela porta 6000. Desde 2025 o firmware só aceita comandos de programas de terceiros com o
**Modo Somente LAN + Modo Desenvolvedor** ligados na impressora (Configurações › Rede); sem isso ela
continua informando o estado, mas recusa pausar, cancelar e ajustar.

## User Stories

### US-12.1: cadastrar uma A1 / A1 mini

- O SISTEMA DEVE oferecer os modelos "Bambu Lab A1" e "Bambu Lab A1 mini", pedindo IP, número de série e
  código de acesso (os dois aparecem na tela da impressora).
- O código de acesso NÃO DEVE sair pela API nem aparecer de novo na tela; campo vazio mantém o salvo.
- QUANDO o usuário testa a conexão, O SISTEMA DEVE mostrar o modelo, o firmware e o estado; SE o código
  ou o número de série estiverem errados, ENTÃO DEVE dizer qual dos dois conferir.
- A tela DEVE explicar que, para pausar, cancelar e ajustar, a impressora precisa do Modo Somente LAN e
  do Modo Desenvolvedor.

### US-12.2: acompanhar e controlar

- O SISTEMA DEVE mostrar estado, arquivo, progresso, camada, temperaturas e o tempo restante informado
  pela impressora.
- O SISTEMA DEVE pausar, retomar e cancelar; SE a impressora recusar (sem Modo Desenvolvedor), ENTÃO
  DEVE dizer isso, em vez de fingir que deu certo.
- O SISTEMA DEVE oferecer, com impressão ativa, temperatura do bico e da mesa, ventoinha da peça e
  velocidade nos quatro níveis da Bambu (silencioso 50 %, padrão 100 %, esportivo 124 %, turbo 166 %).
- O timelapse DEVE tirar uma foto por camada, pela camada que a impressora informa.

### US-12.3: câmera da impressora

- O SISTEMA DEVE oferecer a "Câmera da impressora" como fonte de câmera das A1, sem pedir endereço nem
  senha de novo (usa o IP e o código já salvos).
- A câmera da impressora DEVE funcionar no painel, nas fotos do Telegram e no timelapse, como as outras.

## Fora de escopo

- Modelos X1, P1, H2 (outros protocolos de câmera, AMS de outros modelos); entram depois, com testes.
- Enviar arquivos, AMS (trocar filamento), calibrações e luz.
- Conexão pela nuvem da Bambu ou pelo Bambu Connect.
