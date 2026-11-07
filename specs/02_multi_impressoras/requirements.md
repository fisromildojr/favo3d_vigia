# Requirements: Várias impressoras e impressoras USB

**Status:** Implementada (v0.2.0)
**Depende de:** 01_fundacao

## Contexto

Quem imprime em casa costuma ter mais de uma impressora, e nem todas estão na rede. O próprio autor tem
uma Flashforge AD5X (rede, TCP 8899) e uma Creality Ender 3 V3 SE, que só conversa pelo USB e imprime
do cartão SD. A versão 0.1.0 aceita uma única impressora Flashforge. Esta spec muda o modelo de dados
para uma **lista de impressoras**, cada uma com seu **driver** e sua **câmera**, e acrescenta o driver
**Marlin pelo USB**. Vem antes do timelapse e da IA para que eles já nasçam por impressora.

## User Stories

### US-02.1: cadastrar várias impressoras

Como dono de mais de uma impressora, eu quero cadastrar todas no mesmo Vigia, para acompanhar tudo
num só painel e num só bot.

- O SISTEMA DEVE guardar uma lista de impressoras, cada uma com nome, perfil, conexão, intervalo de
  consulta e câmera.
- QUANDO o usuário adiciona uma impressora, O SISTEMA DEVE pedir primeiro o **modelo** (perfil) e
  preencher sozinho o que o perfil já sabe (porta 8899, 115200 baud, recursos).
- O usuário DEVE poder editar, testar e remover cada impressora em Configurações.
- O assistente de primeiro uso DEVE cadastrar a primeira impressora; as outras entram por Configurações.
- SE o usuário escolher para uma impressora uma webcam ou porta USB já usada por outra, ENTÃO O SISTEMA
  DEVE recusar e dizer qual impressora a usa.

### US-02.2: atualizar sem perder nada

- QUANDO o Vigia 0.2 encontra um `config.json` da 0.1 (uma impressora e uma câmera), O SISTEMA DEVE
  convertê-lo sozinho numa lista com essa impressora e essa câmera, sem pedir nada ao usuário.

### US-02.3: impressora Marlin pelo USB

Como dono de uma Ender 3 V3 SE, eu quero ligá-la ao computador pelo USB e acompanhar a impressão que
roda do cartão SD.

- O SISTEMA DEVE listar as portas seriais do computador (preferindo `/dev/serial/by-id/…`, que não
  muda quando a impressora é plugada em outra porta) e sugerir a que combina com o perfil.
- ENQUANTO houver porta configurada, O SISTEMA DEVE ler a cada `poll_seconds` temperaturas (`M105`),
  progresso do cartão (`M27`) e nome do arquivo (`M27 C`).
- O SISTEMA DEVE pausar (`M25`), retomar (`M24`) e cancelar (`M524`) a impressão do cartão.
- SE o firmware não conhecer `M524`, ENTÃO O SISTEMA DEVE pausar a impressão e avisar que o
  cancelamento tem que ser feito na tela da impressora.
- ENQUANTO a impressora estiver presa num comando longo (aquecimento, nivelamento), O SISTEMA NÃO DEVE
  empilhar comandos novos nem considerá-la desconectada se ela continuar mandando sinais de vida.
- QUANDO a impressora avisar `Done printing file`, O SISTEMA DEVE gerar o evento de impressão concluída.
- QUANDO a impressora disser que não está imprimindo (`Not SD printing`) mas o arquivo continuar aberto
  (`M27 C`), O SISTEMA DEVE considerá-la pausada, inclusive quando a pausa foi feita na tela dela.
- O SISTEMA DEVE ligar os relatórios automáticos de temperatura e de cartão (`M155`, `M27 S`) quando o
  firmware os anunciar, para continuar acompanhando durante comandos longos.
- O SISTEMA DEVE abrir a porta sem mexer no sinal DTR e com acesso exclusivo, para não reiniciar a
  placa nem dividir a porta com outro programa.
- SE a porta estiver ocupada por outro programa (Cura, OctoPrint…), ENTÃO O SISTEMA DEVE dizer isso
  em vez de um erro genérico.

### US-02.4: perfis de impressora

- O SISTEMA DEVE trazer perfis prontos: Flashforge AD5X, Flashforge Adventurer 5M / 5M Pro, Creality
  Ender 3 V3 SE (USB) e "Outra impressora Marlin (USB)".
- Cada perfil DEVE declarar driver, valores padrão e recursos (luz, camadas). Os perfis ficam num
  arquivo de dados (`app/printer/profiles.json`), para a comunidade contribuir sem mexer em código.
- O painel e o Telegram NÃO DEVEM oferecer o que a impressora não tem (a Ender não tem luz controlável
  nem contagem de camadas).

### US-02.5: painel e Telegram com várias impressoras

- O painel DEVE mostrar um bloco por impressora (câmera, estado, progresso, temperaturas, botões) e
  o histórico de eventos de todas, com o nome da impressora em cada evento.
- Os avisos do Telegram DEVEM trazer o nome da impressora.
- QUANDO há mais de uma impressora, `/status` e `/foto` DEVEM responder todas; `/pausar`, `/retomar`,
  `/cancelar` e `/luz` DEVEM agir direto se só uma impressora fizer sentido e, se houver mais de uma,
  mostrar botões para escolher. Também DEVEM aceitar o nome ou o número da impressora
  (`/pausar ender`, `/pausar 2`).

### US-02.6: Docker com portas seriais

- O compose DEVE liberar portas seriais USB (`ttyUSB`, major 188; `ttyACM`, major 166) pela mesma
  técnica das webcams, sem `privileged`, e acrescentar o grupo `dialout` (`DIALOUT_GID`, padrão 20).
- Uma impressora USB ligada depois de o container subir DEVE aparecer na lista sem reiniciar.

## Fora de escopo

- Enviar o G-code linha a linha pelo USB (modo OctoPrint) e receber arquivos do fatiador.
- Iniciar uma impressão do cartão SD pelo Vigia.
- Drivers Moonraker/Klipper, OctoPrint e Bambu (ficam para depois; a interface de driver já os comporta).
- Avisos do Telegram configuráveis por impressora (continuam globais).
