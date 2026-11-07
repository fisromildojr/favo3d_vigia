# Requirements: Tempo restante

**Status:** Implementada
**Depende de:** `01_fundacao`, `02_multi_impressoras`

## Contexto

O painel e o Telegram mostram o progresso (%) e a camada, mas não quanto falta. A pergunta mais comum
de quem imprime ("quando fica pronta?") hoje é feita de cabeça. Além disso, o "há X imprimindo" só
aparece se o Vigia viu a impressão começar: depois de reiniciar o container no meio de uma impressão,
ele não sabe nem o tempo decorrido.

Nenhuma das impressoras informa o tempo restante pelo canal que o Vigia usa: a AD5X (TCP 8899) dá só
o progresso em % e a camada; a Ender (USB) dá os bytes lidos do cartão. O G-code com a estimativa do
fatiador fica na impressora, não passa pelo Vigia.

## User Stories

### US-09.1: quanto falta

Como quem imprime em casa, eu quero ver quanto tempo falta e a que horas a impressão termina, no
painel e no Telegram, para me programar sem fazer conta.

- ENQUANTO uma impressão está em andamento e o progresso já avançou o bastante para medir, O SISTEMA
  DEVE mostrar no painel e no `/status` do Telegram o tempo restante aproximado ("faltam ~1h20") e a
  hora prevista do fim ("termina às 14:35"; com a data se não for hoje).
- ENQUANTO ainda não há medida suficiente, O SISTEMA DEVE dizer que está calculando.
- ENQUANTO a impressão está pausada, O SISTEMA DEVE congelar o tempo restante e não mostrar a hora do fim.
- QUANDO a estimativa chega a menos de 1 minuto, O SISTEMA DEVE dizer "termina em instantes".
- SE o Vigia reiniciar no meio da impressão, ENTÃO O SISTEMA DEVE voltar a estimar sozinho, sem saber
  a hora em que a impressão começou.

## Fora de escopo

- Ler a estimativa do fatiador no G-code (o arquivo não passa pelo Vigia).
- API HTTP da Flashforge (porta 8898, modo "Somente LAN"): exige número de série e código de acesso;
  fica para uma spec própria.
- Avisar no Telegram "faltam 10 minutos".
