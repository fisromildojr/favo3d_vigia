# Requirements: Ajustes durante a impressão

**Status:** Implementada
**Depende de:** 02_multi_impressoras

## Contexto

Vendo a impressão pela câmera, longe da máquina, às vezes dá para salvar a peça com um ajuste pequeno:
baixar a temperatura de um bico que está escorrendo, desacelerar uma parte delicada, ligar mais a
ventoinha numa ponte, subir um pouco o bico na primeira camada. Esta spec acrescenta **ajustes durante
a impressão** para todas as impressoras, no painel e no Telegram. Movimentos de eixo, home, nivelamento
e calibração ficam de fora de propósito: a tela da impressora já faz isso e é ali que dá para bater o
bico na mesa.

## User Stories

### US-06.1: ajustar pelo painel

Como quem acompanha uma impressão pelo painel, eu quero mudar temperatura do bico e da mesa,
velocidade, fluxo, ventoinha e o Z sem levantar da cadeira.

- O SISTEMA DEVE mostrar, no bloco da impressora, os ajustes **só enquanto há impressão ativa**
  (imprimindo ou pausada), cada um com o valor atual e botões − e +.
- O SISTEMA DEVE mostrar só os ajustes que o **perfil** da impressora declara (`adjust` em
  `profiles.json`), com mínimo, máximo e passo do perfil.
- SE a impressora não estiver imprimindo, ou o valor sair dos limites do perfil, ENTÃO O SISTEMA DEVE
  recusar e dizer o motivo.

### US-06.2: ajustar pelo Telegram

- O SISTEMA DEVE aceitar `/ajustar [impressora] <bico|mesa|velocidade|fluxo|ventoinha|z> <valor>`,
  com valor absoluto (`215`) ou relativo (`+5`, `-0.05`), e responder com o valor aplicado.
- Com mais de uma impressora imprimindo e nenhuma indicada, O SISTEMA DEVE perguntar qual.

### US-06.3: registro

- Todo ajuste DEVE virar um evento (o quê, valor, por onde: painel ou Telegram) na lista de eventos.
  Ajustes não geram aviso no Telegram, para não encher o chat.

### US-06.4: Z só nesta impressão

- O ajuste de Z DEVE valer só para a impressão em andamento (não muda o offset salvo da impressora), e
  o painel DEVE mostrar o total ajustado desde o início dela.
