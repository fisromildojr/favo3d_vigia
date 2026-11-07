# Requirements: Fundação

**Status:** Implementada (v0.1.0)
**Depende de:** —

## Contexto

A AD5X não tem câmera, e o app oficial não avisa nem deixa controlar a impressão como o usuário quer.
A impressora já responde na rede (TCP 8899). Esta spec cria a base em que timelapse e IA vão se
apoiar: um container que se configura no primeiro acesso, conversa com a impressora, mostra a câmera
e avisa pelo Telegram.

## User Stories

### US-01.1: instalar e configurar no navegador

Como quem imprime em casa, eu quero subir o Vigia com um comando e configurá-lo pelo navegador, para
não editar arquivo nenhum.

- QUANDO o container sobe pela primeira vez, O SISTEMA DEVE criar `config.json` no volume com valores
  padrão (e os de `PRINTER_HOST`/`TELEGRAM_TOKEN`, se vierem) e abrir o assistente em `/configurar`.
- ENQUANTO o assistente não for concluído, O SISTEMA DEVE redirecionar `/` para `/configurar`.
- QUANDO o container é recriado, O SISTEMA DEVE manter toda a configuração e o histórico.
- O assistente DEVE ter os passos Geral, Impressora, Câmera e Telegram; os três últimos podem ser pulados.

### US-01.2: ver a impressora

Como dono da impressora, eu quero ver estado, arquivo, progresso, camada e temperaturas, no
computador e no celular.

- QUANDO o usuário informa o IP e toca em Testar conexão, O SISTEMA DEVE mostrar modelo, firmware e
  estado, ou o erro de conexão.
- ENQUANTO houver IP configurado, O SISTEMA DEVE consultar a impressora a cada `poll_seconds` (2–60 s).
- SE a impressora não responder 3 vezes seguidas, ENTÃO O SISTEMA DEVE mostrá-la como "Sem conexão".

### US-01.3: controlar a impressão

- QUANDO a impressora estiver imprimindo, O SISTEMA DEVE oferecer Pausar e Cancelar; pausada, Retomar e Cancelar.
- QUANDO o usuário tocar em Cancelar, O SISTEMA DEVE pedir confirmação antes de enviar o comando.
- O SISTEMA DEVE permitir acender e apagar a luz.

### US-01.4: câmera de terceiro

- O SISTEMA DEVE aceitar webcam USB (`/dev/videoN`), câmera IP (RTSP/HTTP MJPEG) e arquivo de vídeo.
- QUANDO uma webcam é plugada com o container ligado, O SISTEMA DEVE listá-la sem reiniciar.
- O SISTEMA DEVE oferecer imagem ao vivo (MJPEG), foto (JPEG), resolução, fps, rotação e espelhamento.
- SE a câmera cair, ENTÃO O SISTEMA DEVE tentar reconectar sozinho e mostrar o erro.

### US-01.5: avisos e comandos pelo Telegram

- QUANDO o usuário cola o token, O SISTEMA DEVE validá-lo no Telegram e mostrar o link de pareamento.
- QUANDO um chat envia o código de pareamento correto, O SISTEMA DEVE autorizá-lo e gerar outro código.
- SE um chat não pareado mandar comando, ENTÃO O SISTEMA DEVE recusar; após 5 códigos errados, bloquear o chat por 1 h.
- QUANDO a impressão começa, pausa, retoma, termina, é cancelada, dá erro ou a impressora cai/volta,
  O SISTEMA DEVE avisar os chats pareados (cada tipo pode ser desligado), com foto se houver câmera.
- O SISTEMA DEVE atender `/status`, `/foto`, `/pausar`, `/retomar`, `/cancelar` (com confirmação) e
  `/luz`, também em inglês.

## Fora de escopo

- Timelapse (spec 02) e IA (specs 03 e 04).
- Enviar arquivo para a impressora (o fatiador já faz).
- Senha no painel e acesso pela internet.
- API HTTP 8898 da Flashforge (exige modo LAN e código de verificação).
