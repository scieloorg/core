## Instalação, configuração e manutenção

Versão `$tag`, com as mudanças desde `$previous_tag`. As instruções valem para qualquer plataforma (Rancher, Kubernetes, Docker Compose etc.). Antes de começar, leia a seção **Quebra compatibilidade**.

A aplicação roda em uma imagem única, gerada a partir de `compose/production/django/Dockerfile`, usada por quatro serviços:

- `django` (web)
- `celeryworker` (tarefas)
- `celerybeat` (agendador)
- `flower` (monitor do Celery)

Ela depende de PostgreSQL, Redis e Solr. A configuração é feita por variáveis de ambiente; os nomes e os valores padrão estão em `config/settings/`, e `.envs/.production/` tem um exemplo.

### 1. Preparar

1. Gere e publique a imagem da tag `$tag` no registro usado pela plataforma.
2. Revise as variáveis de ambiente novas, listadas abaixo.

### 2. Colocar o site em manutenção

O projeto usa o `django-maintenance-mode`, controlado pela variável `MAINTENANCE_MODE`. Com `MAINTENANCE_MODE_IGNORE_SUPERUSER=True` (padrão), os superusuários continuam acessando o site; os demais veem a página 503.

1. No serviço `django`, defina `MAINTENANCE_MODE=True` e reinicie o serviço, ainda com a imagem atual.
2. Pare `celerybeat` e `celeryworker` (ou reduza-os a zero réplicas), para que nenhuma tarefa rode durante a migração. Antes, confira no Flower se há tarefas longas em andamento.
3. Faça o backup do banco (ex.: `pg_dump`; a imagem do postgres do projeto tem o script `backup`).

### 3. Atualizar e migrar o banco

1. Troque a imagem dos quatro serviços pela da versão `$tag`. Mantenha `celerybeat` e `celeryworker` parados e o `django` em manutenção.
2. Rode as migrações uma única vez, num container da imagem nova, com as mesmas variáveis de ambiente do `django`, e guarde a saída:

   ```bash
   python manage.py migrate 2>&1 | tee migrate-$tag.log
   ```

   As migrações de dados (`RunPython`) listadas abaixo podem registrar avisos nessa saída.

### 4. Configurar

- Defina as variáveis novas listadas abaixo, se quiser um valor diferente do padrão.
- Crie as tarefas periódicas novas listadas abaixo.

### 5. Sair do modo de manutenção

1. Inicie `celerybeat` e `celeryworker` e confira o site e o admin como superusuário.
2. No serviço `django`, defina `MAINTENANCE_MODE=False` e reinicie o serviço.

### Migrações novas

$migrations

### Variáveis de ambiente novas

$settings

### Dependências atualizadas

Mudanças em `requirements/base.txt` e `requirements/production.txt`, incluídas na imagem nova.

$dependencies

### Tarefas periódicas novas

Não execute o bigbang (`bigbang.tasks.task_create_tasks`) de novo: ele regrava todas as tarefas periódicas, desativadas e com os parâmetros padrão. Crie só as novas, no shell do Django (`python manage.py shell`, num container da imagem nova), e ative-as no admin, em Tarefas periódicas:

$periodic_tasks
