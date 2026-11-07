# Design: Fundação

**Status:** Implementada (v0.1.0)

## Visão geral da solução

Um processo FastAPI com três tarefas de fundo: o **monitor** (consulta a impressora e gera eventos), a
**câmera** (thread OpenCV que guarda o último quadro) e o **bot do Telegram** (long polling). O
painel é HTML renderizado no servidor; o JS consulta `/api/estado` a cada 2 s e mostra a câmera por
MJPEG.

## Módulos

- `app/printer/flashforge.py`: protocolo TCP 8899, parsers e estados normalizados.
- `app/services/monitor.py`: consulta, transições de estado → eventos, comandos.
- `app/services/camera.py`: captura, reconexão, JPEG em cache, lista de webcams.
- `app/services/telegram.py`: pareamento, comandos, avisos.
- `app/services/events.py`: histórico em SQLite (2000 últimos).
- `app/config.py`: `config.json` atômico em `DATA_DIR`.
- `app/routers/api.py` e `app/routers/pages.py`; `app/templates/`; `app/static/`.

## Protocolo da impressora

Texto em TCP 8899. Cada resposta termina na linha `ok`. Uma conexão por operação, serializada por
`asyncio.Lock`. Ações: `~M601 S1` (pede controle) → comando → `~M602` (devolve). Consultas (`M115`,
`M119`, `M27`, `M105`) vão **sem** pedir controle (mudança de 2026-11-04): a AD5X responde a elas mesmo
quando recusa o controle (`Control failed.`), o que acontece por um bom tempo depois que uma conexão cai
sem devolvê-lo.

| Comando | Uso |
|---|---|
| `~M115` | modelo, nome, firmware, serial, MAC |
| `~M119` | `MachineStatus`, `MoveMode`, `LED`, `CurrentFile` |
| `~M27` | `SD printing byte N/100`, `Layer: a/b` |
| `~M105` | `T0:atual/alvo B:atual/alvo` |
| `~M25` / `~M24` / `~M26` | pausar / retomar / cancelar |
| `~M146 r g b F0` | luz |

Estados: `MachineStatus` com `PAUSE` ou `MoveMode=PAUSED` → pausada; `COMPLETED` → concluída;
`BUILDING*` → imprimindo; `READY` → pronta.

## Eventos

| De → para | Evento |
|---|---|
| inativa → imprimindo (ou troca de arquivo) | `started` |
| imprimindo → pausada / pausada → imprimindo | `paused` / `resumed` (com `by`: panel, telegram, printer) |
| ativa → concluída | `finished` |
| ativa → pronta | `finished` se o maior progresso visto ≥ 99% e o cancelamento não veio do Vigia; senão `cancelled` |
| 3 falhas seguidas / volta | `offline` / `online` |

O primeiro contato depois de ligar o Vigia não gera evento.

## Rotas

| Método | Rota | Descrição |
|---|---|---|
| GET | `/`, `/configurar`, `/configuracoes` | painel, assistente, configurações |
| GET | `/api/estado` | impressora + câmera + Telegram + 15 eventos |
| GET | `/api/config` | configuração sem o token |
| PUT | `/api/config/{geral,impressora,camera,telegram}` | salva uma seção |
| POST | `/api/configuracao/concluir` | fecha o assistente |
| POST | `/api/impressora/testar` | testa IP/porta sem salvar |
| POST | `/api/impressora/{pausar,retomar,cancelar,luz-ligar,luz-desligar}` | comandos |
| GET | `/api/camera/{dispositivos,foto.jpg,ao-vivo}` | webcams, foto, MJPEG |
| POST/DELETE | `/api/telegram/{teste,novo-codigo,chats/{id}}` | Telegram |
| GET | `/api/health`, `/api/eventos`, `/api/docs` | saúde, histórico, OpenAPI |

## Decisões técnicas

- **Decisão:** `/dev` montado só leitura em `/hostdev` + `device_cgroup_rules: c 81:* rmw`.
  **Motivo:** `devices: /dev/video0` faz o compose falhar se a webcam não estiver plugada e não pega
  webcam plugada depois; `privileged` libera tudo. Testado: sem a regra o `open` dá EPERM; com ela
  abre em leitura e escrita mesmo com a montagem só leitura.
- **Decisão:** a configuração guarda `/dev/videoN`, e a tradução para `/hostdev` fica na câmera.
  **Motivo:** o mesmo `config.json` serve dentro e fora do Docker.
- **Decisão:** pareamento por código em vez de "primeiro que mandar /start".
  **Motivo:** o nome do bot é fácil de descobrir; sem código, um estranho poderia cancelar a impressão.
- **Decisão:** CSRF por checagem de `Origin` e corpo JSON. **Motivo:** sem login não há sessão;
  JSON entre origens exige preflight, que não liberamos.

## Riscos e pontos abertos

- Pausar, retomar e cancelar só foram testados com a AD5X ociosa (aceitos e ignorados); falta durante
  uma impressão. A luz foi testada e funciona.
- Orca e Vigia usam a porta 8899; a impressora aceita um controlador por vez. Falta confirmar que o
  envio de um arquivo não falha quando coincide com uma consulta.
- Depois do fim a AD5X fica em `READY` com progresso zerado; não se sabe se passa antes por
  `COMPLETED`. A regra do maior progresso cobre os dois casos, e o monitor registra no log cada
  estado bruto.
- O GID do grupo `video` varia entre distribuições (`VIDEO_GID`).
- Senha no painel fica para uma próxima spec.
