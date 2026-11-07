# Requirements: Calibração pelo painel

**Status:** Implementada
**Depende de:** 02_multi_impressoras, 06_ajustes

## Contexto

Duas calibrações rodam sozinhas, sem ninguém mexer na impressora: o **nivelamento automático da mesa**
(sensor CR-Touch, malha 4×4 na Ender 3 V3 SE) e a **calibração de temperatura (PID)** do bico e da
mesa. Hoje só dá para fazer pela tela da impressora. O offset do Z (distância do bico com o papel)
fica de fora: precisa de alguém olhando o bico na mesa.

## User Stories

### US-07.1: nivelar a mesa pelo painel

- O SISTEMA DEVE oferecer "Nivelar a mesa" só para impressoras cujo perfil declara a calibração e que
  estejam **prontas** (online, sem impressão, sem outra calibração rodando).
- ANTES de começar, O SISTEMA DEVE pedir confirmação avisando que a cabeça e a mesa vão se mover e que
  a mesa precisa estar vazia.
- Ao terminar, O SISTEMA DEVE mostrar a malha medida (com cores) e a variação da mesa, e a malha fica
  salva na impressora.

### US-07.2: calibrar a temperatura do bico e da mesa

- O SISTEMA DEVE oferecer "Calibrar bico" e "Calibrar mesa" com a temperatura alvo (padrão do perfil,
  dentro dos limites), com confirmação.
- Durante a calibração, O SISTEMA DEVE mostrar o ciclo atual e o tempo, e permitir **interromper**.
- Ao terminar, O SISTEMA DEVE mostrar os valores encontrados (Kp, Ki, Kd) e salvá-los na impressora.
  SE a impressora informar falha, ENTÃO nada é salvo e o erro aparece.

### US-07.4: editar a malha salva

- O SISTEMA DEVE deixar tocar num ponto da malha e ajustá-lo com − e + (0,01 mm), mostrando o valor
  medido, sem mandar nada até o usuário tocar em **Salvar na impressora** (com confirmação).
- Cada ponto PODE mudar no máximo 0,3 mm do valor lido da impressora; só com a impressora parada.
- Depois de salvar, O SISTEMA DEVE ler a malha de volta e conferir os pontos. SE a impressora recusar um
  ponto, ENTÃO nada é salvo e a malha gravada é recarregada.

### US-07.5: sugestão de ajuste dos parafusos (como o Klipper)

- Com uma malha lida, O SISTEMA DEVE estimar a altura sobre cada parafuso da mesa e dizer quanto subir
  ou baixar cada um, em mm e em voltas no formato do Klipper (`00:15` = um quarto de volta), com um
  parafuso de referência que não se mexe. Abaixo de 0,05 mm, o canto está bom.

### US-07.3: avisos

- Início, fim e falha viram eventos. Fim e falha também vão para o Telegram (mesma opção dos avisos de
  fim de impressão), porque a calibração da mesa leva vários minutos.
