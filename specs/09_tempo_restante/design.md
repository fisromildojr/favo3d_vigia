# Design: Tempo restante

**Status:** Implementada

## Visão geral da solução

`app/services/eta.py` tem o `Eta`, um estimador por impressora alimentado pelo `PrinterMonitor` a cada
consulta (`update(agora, estado, progresso)`). Ele não depende da hora de início: mede a **velocidade
do progresso que ele mesmo viu**.

- Relógio de impressão: soma só o tempo em `PRINTING` (pausa não conta).
- Âncora: o primeiro momento em que o progresso **muda**. Mudança é o instante mais preciso que se tem
  (a AD5X dá % inteiro; no primeiro contato, 84% pode ser 84,0 ou 84,9). No começo da impressão isso
  também deixa de fora o aquecimento, em que o progresso fica parado em 0.
- Velocidade = (progresso na última mudança − progresso da âncora) / (tempo de impressão entre as duas).
  Só vale com pelo menos **1 ponto percentual** e **2 minutos** de impressão entre elas.
- Restante = (100 − progresso da última mudança) / velocidade − tempo impresso desde a última mudança,
  nunca abaixo de 0.
- Progresso que volta (outra impressão) ou impressão que acaba: recomeça do zero. Mais de 5 min sem
  consulta (Vigia fora, impressora offline): recomeça a medir, porque não se sabe o que houve no meio.

Média desde a âncora, e não janela curta: é linear como a do OctoPrint e não oscila com camadas mais
lentas ou mais rápidas. O progresso da AD5X e da Ender é por bytes do arquivo, não por tempo, então a
estimativa é aproximada ("~") e tende a melhorar com o andamento.

## Módulos afetados

- `app/services/eta.py` (novo).
- `app/services/monitor.py`: `self.eta`, `update` depois de cada consulta, `"eta"` no `snapshot()`
  (`remaining` em segundos, `finish_at` só imprimindo, `calculating`).
- `app/services/telegram.py`: linha ⏱️ no `status_text`, hora local do container (`TZ`).
- `app/templates/painel.html`, `app/static/js/app.js`: `data-role="eta"` junto do progresso.
- `app/i18n.py`, `app/ui_strings.py`: textos nos dois idiomas.

## Decisões técnicas e alternativas consideradas

- **Decisão:** estimar pela velocidade observada. **Motivo:** funciona nas duas impressoras e depois de
  reiniciar o Vigia. **Alternativas:** decorrido/progresso desde o início (não existe depois de
  reiniciar e inclui o aquecimento); API 8898 da Flashforge (`estimatedTime`, só AD5X, exige código de
  acesso); estimativa do fatiador (o G-code não passa pelo Vigia).
- **Decisão:** não gravar o estado em disco. **Custo:** depois de reiniciar, a estimativa volta em dois
  avanços de 1% (de minutos a ~15 min numa impressão longa).

## Riscos e pontos abertos

- Peças com partes muito diferentes (base cheia, topo fino) erram mais no começo.
