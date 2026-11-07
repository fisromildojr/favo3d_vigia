# Requirements: Modo Somente LAN (API da Flashforge)

**Status:** Implementada; falta testar na AD5X
**Depende de:** `01_fundacao`, `06_ajustes`, `09_tempo_restante`

## Contexto

O Vigia fala com a AD5X pela porta 8899 (protocolo antigo), que só dá estado, % lido do arquivo,
camada, temperaturas e pausa/retoma/cancela/luz. Por isso a AD5X não tem, no painel, os ajustes de
velocidade, ventoinha e Z que a Ender tem (spec 06), e o tempo restante é estimado pelo Vigia (spec 09).

Com o modo **Somente LAN** ligado na impressora, ela abre a API HTTP (porta 8898), a mesma que o
Orca usa, que pede o **número de série** e o **código de acesso** mostrado na tela. Essa API informa o
tempo restante calculado pela impressora e aceita velocidade, ventoinha e Z durante a impressão.

## User Stories

### US-10.1: ligar o modo Somente LAN

Como dono de uma AD5X, eu quero ligar o "Somente LAN" nas Configurações do Vigia e informar o código,
para o Vigia usar a API da impressora.

- O SISTEMA DEVE mostrar a opção "Modo Somente LAN" só nos modelos que têm a API (AD5X).
- QUANDO a opção é ligada, O SISTEMA DEVE exigir o código de acesso; SE ele faltar, ENTÃO NÃO DEVE salvar.
- QUANDO salva com a opção ligada, O SISTEMA DEVE conferir o código na impressora (o número de série
  vem sozinho pela porta 8899) e só salvar se ela aceitar; SE recusar, ENTÃO DEVE dizer se foi código
  errado, "Somente LAN" desligado na impressora ou impressora sem resposta.
- O SISTEMA NÃO DEVE devolver o código pela API nem mostrá-lo na tela depois de salvo (só "código
  salvo"); campo vazio mantém o código salvo.
- QUANDO a opção é desligada, O SISTEMA DEVE apagar o código e voltar ao protocolo antigo.

### US-10.2: o que muda com a API

- ENQUANTO o modo está ligado, O SISTEMA DEVE ler o estado pela API (`/detail`) e mandar pausar,
  retomar, cancelar e luz por ela (`/control`).
- ENQUANTO o modo está ligado e há impressão, O SISTEMA DEVE mostrar o tempo restante informado pela
  impressora (congelado em pausa e aquecimento, sem hora do fim nesses casos).
- ENQUANTO o modo está ligado e há impressão, O SISTEMA DEVE oferecer velocidade, ventoinha da peça e
  Z no painel e no Telegram, com os valores atuais lidos da impressora.
- SE a impressora responder com erro de código ou de modo, ENTÃO O SISTEMA DEVE mostrar a mensagem como
  erro de conexão da impressora (sem o código).

## Fora de escopo

- Enviar arquivos pela API (é o Orca que faz) e escolher cores da estação de material.
- Ligar o "Somente LAN" na impressora pelo Vigia (só na tela dela).
- Adventurer 5M: tem a mesma API, mas não foi testada; entra quando alguém testar.
