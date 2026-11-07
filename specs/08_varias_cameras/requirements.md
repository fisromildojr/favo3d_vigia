# Requirements: Várias câmeras por impressora

**Status:** Implementada
**Depende de:** `01_fundacao`, `02_multi_impressoras`, `03_timelapse`

## Contexto

Até a v0.2 cada impressora tinha uma câmera. Quem acompanha de perto quer mais de um ângulo: uma câmera
de fora mostrando a impressora inteira e outra só na mesa, ou uma perto do bico. Hoje isso exige
cadastrar a mesma impressora duas vezes.

## User Stories

### US-08.1: cadastrar mais de uma câmera

Como dono da impressora, eu quero cadastrar até 4 câmeras nela, cada uma com um nome, para ver a peça
de ângulos diferentes.

- QUANDO o usuário abre a câmera de uma impressora em Configurações, O SISTEMA DEVE mostrar uma aba por
  câmera (com o nome; sem nome, "Câmera N") e "+ Adicionar câmera" enquanto houver menos de 4.
- QUANDO o usuário escolhe uma aba, O SISTEMA DEVE carregar a câmera no formulário e na prévia.
- O SISTEMA DEVE permitir remover uma câmera (com confirmação) e tornar outra a **principal**.
- A câmera principal (a primeira) DEVE ser a das fotos dos avisos do Telegram.
- SE a mesma webcam USB já for usada por outra câmera (desta ou de outra impressora), ENTÃO O SISTEMA
  DEVE recusar e dizer quem usa. Câmera IP pode se repetir.
- QUANDO o Vigia carrega um `config.json` da v0.2, O SISTEMA DEVE transformar a câmera de cada
  impressora na primeira da lista (impressora sem câmera fica com a lista vazia) e guardar uma cópia
  do arquivo antigo.

### US-08.2: escolher como ver no painel

Como quem acompanha a impressão, eu quero ver as câmeras em grade ou uma só, para olhar o detalhe sem
perder a visão geral.

- QUANDO a impressora tem 2 ou mais câmeras ligadas, O SISTEMA DEVE mostrar embaixo da imagem os botões
  **Grade** e um por câmera.
- Em grade: 2 câmeras lado a lado (uma em cima da outra no celular), 3 com a principal grande e as
  outras duas ao lado, 4 em 2 × 2, cada uma com o nome. Tocar numa câmera DEVE mostrar só ela.
- O SISTEMA DEVE lembrar a escolha por impressora no navegador.
- Câmeras escondidas NÃO DEVEM transmitir. SE houver mais de 4 câmeras na tela, ENTÃO as que passarem
  DEVEM mostrar uma foto a cada 2 s (o navegador abre no máximo 6 conexões com o Vigia).
- Com uma câmera, o painel DEVE ficar como era.

### US-08.3: Telegram e timelapse

- `/foto` DEVE mandar uma foto de cada câmera funcionando (álbum quando há mais de uma, com o nome).
- SE a principal estiver sem imagem, ENTÃO os avisos DEVEM usar a foto da primeira câmera que tiver.
- O usuário DEVE poder escolher a câmera do timelapse (padrão: a principal). A gravação usa a mesma
  câmera do começo ao fim. SE a câmera escolhida for removida, ENTÃO o timelapse volta à principal.

## Fora de escopo

- Gravar timelapse de várias câmeras ao mesmo tempo.
- Mais de 4 câmeras por impressora.
- Uma câmera compartilhada entre impressoras aparecendo como uma só (cada impressora abre a sua).
