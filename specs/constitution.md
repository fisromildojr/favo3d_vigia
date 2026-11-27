# Constituição do Favo 3D Vigia

Princípios que valem para toda spec e todo PR. Uma spec que precise quebrar um deles deve dizer isso
explicitamente no `design.md`, com o motivo, e atualizar este arquivo.

## 1. Produto

- O Vigia é a **câmera não oficial e o assistente local** de impressoras 3D: Flashforge pela rede
  (AD5X, Adventurer 5M/5M Pro, Creator 5) e Marlin pelo USB (Ender 3 V3 SE e afins), várias ao mesmo tempo:
  painel ao vivo, controle, avisos, timelapse e detecção de falhas por IA.
- É um produto da linha **Favo 3D** e segue a marca dela (`docs/marca/tipografia.md`): títulos em
  Sora, texto em Inter, wordmark sempre pelo arquivo `app/static/brand/favo-logo.png` (sobre placa
  Cera `#FBF3E4` no tema escuro), seguido do nome do produto "Vigia" em Sora.
- Público: quem imprime em casa ou numa pequena oficina, e a comunidade que vai instalar o projeto
  sozinha. Instalar tem que ser `docker compose up -d` e um assistente no navegador.
- Idioma: **português do Brasil** por padrão, com inglês completo (`app/i18n.py`, `app/ui_strings.py`).
  Todo texto novo entra nos dois idiomas.

## 2. Funcionamento

- **Um container**, configurado no primeiro acesso pelo assistente. Tudo o que o usuário configura ou o
  sistema produz fica em `DATA_DIR` (`/data`, volume `vigia-data`). Recriar o container não perde nada.
- Variáveis de ambiente só **pré-preenchem** o primeiro uso; depois vale o que está no volume.
- **Nada de serviço externo obrigatório.** O Telegram é opcional; a IA roda local.
- Cada impressora é controlada por um **driver** em `app/printer/` (`flashforge`: TCP 8899, ou a
  API HTTP 8898 quando o usuário liga o modo Somente LAN e informa o código, obrigatório na Creator 5,
  que só tem a API; `marlin`: USB serial;
  `moonraker`: Klipper pela API HTTP do Moonraker, porta 7125; `bambu`: Bambu Lab pelo MQTT local 8883,
  com Modo Somente LAN + Desenvolvedor para comandos), sem root nem firmware modificado. Esses módulos não dependem de FastAPI nem
  de banco. Modelos novos entram como **perfil** em `app/printer/profiles.json`.
- Impressora USB: o Vigia **acompanha** a impressão do cartão SD; nunca é ele que manda o G-code, para
  a impressão não depender do computador.
- **Ajustes durante a impressão** (temperatura, velocidade, fluxo, ventoinha, Z) só com impressão ativa e
  dentro dos limites do perfil. Mover eixos, home, nivelamento e calibração ficam na tela da impressora.
- **Ação automática na impressora só com confirmação de várias imagens** (IA, fase 4) e sempre com aviso
  ao usuário. Cancelar exige confirmação explícita no painel e no Telegram; a IA nunca cancela, só pausa.

## 3. Stack

| Camada | Escolha |
|---|---|
| Linguagem | Python 3.12, dependências com `uv` |
| Web | FastAPI + Jinja2 (renderização no servidor), JS vanilla mínimo, sem build |
| Estilo | CSS próprio, mobile-first, tema claro e escuro, sem CDN; fontes locais |
| Câmera | OpenCV (`opencv-python-headless`) numa thread própria |
| Dados | `config.json` (gravação atômica) e SQLite para eventos |
| Testes | pytest; impressoras falsas em `tests/fake_printer.py` (rede) e `tests/fake_marlin.py` (pty); Telegram simulado com `httpx.MockTransport` |
| Deploy | Docker + docker-compose, usuário sem privilégios, sem `privileged` |

## 4. Segurança

- O painel é para a rede local. POST/PUT/DELETE com `Origin` de outro site são recusados.
- O token do Telegram nunca sai pela API (só `token_set` e os 4 últimos caracteres), nem o código de
  acesso das impressoras (só `check_code_set`), nem a chave de API do Moonraker (só `api_key_set`), nem o código da Bambu (só
  `access_code_set`; a câmera da Bambu recebe o código do monitor e a fonte salva é só `bambu`); o
  `config.json` tem permissão `600`.
- Só chats **pareados** (código de 6 dígitos, uso único, bloqueio após 5 erros) recebem avisos e dão
  comandos.
- Webcams e impressoras USB entram no container por regras de cgroup (`c 81:*` vídeo, `c 188:*` e
  `c 166:*` serial) com o `/dev` montado só leitura, nunca com `privileged`.

## 5. Código

- Nomes de domínio em inglês no código (`Printer`, `Camera`, `Monitor`), textos de interface nos
  dois idiomas.
- Rotas em português na URL (`/configuracoes`, `/api/impressora/pausar`).
- Routers em `app/routers/`, serviços em `app/services/`, protocolo da impressora em `app/printer/`.
- Todo comportamento novo tem teste; toda mudança de protocolo tem teste contra a impressora falsa
  com respostas reais capturadas da máquina.
