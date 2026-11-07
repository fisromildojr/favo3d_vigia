# Tasks: <Nome da Feature>

**Status:** Rascunho

Cada tarefa deve ser pequena o suficiente para implementar e testar de forma independente e
referenciar a user story do `requirements.md` que ela atende.

## Modelo de dados

- [ ] Atualizar `app/models.py` com <tabela/campo> _(atende: US-<nn>.1)_
- [ ] Gerar migração Alembic e revisar o script gerado _(atende: US-<nn>.1)_

## Serviços e rotas

- [ ] Criar/atualizar `app/services/<area>.py` _(atende: US-<nn>.1)_
- [ ] Criar/atualizar `app/routers/<area>.py` com `<método> <rota>` _(atende: US-<nn>.1)_

## Interface

- [ ] Criar/atualizar templates em `app/templates/<area>/` (testar em largura de celular) _(atende: US-<nn>.1)_

## Testes

- [ ] Teste de regra de negócio _(atende: US-<nn>.1)_
- [ ] Teste de isolamento entre oficinas _(atende: US-<nn>.1)_

## Documentação

- [ ] Atualizar `design.md` caso a implementação real divirja do planejado
