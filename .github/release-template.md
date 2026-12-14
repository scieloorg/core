## Instalação, configuração e manutenção

Versão `$tag`, com as mudanças desde `$previous_tag`. Os comandos usam o `production.yml` e as variáveis de `.envs/.production/.django`. Em desenvolvimento, troque por `local.yml` e `.envs/.local/.django`, ou use os atalhos do `Makefile` (ex.: `make django_migrate`).

Antes de começar, leia a seção **Quebra compatibilidade**.

### 1. Colocar o site em manutenção

O projeto usa o `django-maintenance-mode`, controlado pela variável `MAINTENANCE_MODE`. Com `MAINTENANCE_MODE_IGNORE_SUPERUSER=True` (padrão), os superusuários continuam acessando o site; os demais veem a página 503.

1. Em `.envs/.production/.django`, defina `MAINTENANCE_MODE=True` e recrie o container do django:

   ```bash
   docker compose -f production.yml up -d --force-recreate django
   ```

2. Pare o agendador e os workers, para que nenhuma tarefa rode durante a migração. Antes, confira no Flower se há tarefas longas em andamento.

   ```bash
   docker compose -f production.yml stop celerybeat celeryworker
   ```

3. Faça o backup do banco:

   ```bash
   docker compose -f production.yml exec postgres backup
   ```

### 2. Atualizar o código, as imagens e o banco

```bash
git fetch --tags
git checkout $tag
docker compose -f production.yml build
docker compose -f production.yml run --rm django python manage.py migrate 2>&1 | tee migrate-$tag.log
```

O arquivo `migrate-$tag.log` guarda a saída do `migrate`. As migrações de dados (`RunPython`) listadas abaixo podem registrar avisos nele.

### 3. Configurar

- Inclua em `.envs/.production/.django` as variáveis novas listadas abaixo, se quiser um valor diferente do padrão definido em `config/settings/`.
- Crie as tarefas periódicas novas listadas abaixo.

### 4. Sair do modo de manutenção

1. Suba os serviços com a versão nova, ainda em manutenção, e confira o site e o admin como superusuário:

   ```bash
   docker compose -f production.yml up -d
   ```

2. Em `.envs/.production/.django`, defina `MAINTENANCE_MODE=False` e recrie o django:

   ```bash
   docker compose -f production.yml up -d --force-recreate django
   ```

### Migrações novas

$migrations

### Variáveis de ambiente novas

$settings

### Dependências atualizadas

Mudanças em `requirements/base.txt` e `requirements/production.txt`. A imagem é reconstruída no passo 2.

$dependencies

### Tarefas periódicas novas

Não execute o bigbang (`bigbang.tasks.task_create_tasks`) de novo: ele regrava todas as tarefas periódicas, desativadas e com os parâmetros padrão. Crie só as novas, no shell do Django (`docker compose -f production.yml run --rm django python manage.py shell`), e ative-as no admin, em Tarefas periódicas:

$periodic_tasks
