# Requirements: Flashforge Creator 5

**Status:** Implementada; testada na máquina só com leituras
**Depende de:** 10_somente_lan

## Contexto

A Creator 5 (toolchanger de 4 cabeças, firmware 2.0.0) não tem o protocolo TCP 8899 da AD5X e da
Adventurer 5M: a 8899 recusa a conexão. Ela tem a API HTTP 8898 do modo Somente LAN, a descoberta UDP
48899 (nome e número de série) e a câmera MJPEG na porta 8080. Com o perfil de "Flashforge pela 8899",
o teste de conexão falhava com "Connection refused".

## User Stories

### US-13.1: acompanhar a Creator 5 pela rede

Como dono de uma Creator 5, eu quero cadastrá-la com o IP e o código de acesso, para ver estado,
progresso, camada, temperaturas e tempo restante no painel e no Telegram.

#### Critérios de aceitação (EARS)

- QUANDO o modelo for Creator 5, O SISTEMA DEVE ligar o modo Somente LAN sem opção de desligar e pedir
  o código de acesso; o campo Porta passa a ser o da API (8898).
- QUANDO salvar ou testar, O SISTEMA DEVE ler o número de série pela descoberta UDP (porta 48899), sem
  usar o TCP 8899, e conferir o código na API.
- SE a impressora não responder à descoberta, ENTÃO O SISTEMA DEVE mostrar "não respondeu à descoberta".
- ENQUANTO imprime, O SISTEMA DEVE mostrar a temperatura da cabeça em uso
  (`matlStationInfo.currentSlot` em `nozzleTemps`); sem ela, a cabeça com o maior alvo.
- O SISTEMA DEVE oferecer pausar, retomar, cancelar, luz e os ajustes de velocidade, ventoinha e Z pela
  API, e recusar os ajustes de bico e mesa.

## Fora de escopo

- Ajustar temperaturas pela API (falta confirmar o comando na máquina).
- Mostrar as 4 cabeças ao mesmo tempo e as cores dos filamentos.
- Câmera da impressora como fonte própria: por enquanto entra como câmera IP
  (`http://<ip>:8080/?action=stream`).
