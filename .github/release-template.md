## Instalação, configuração e manutenção

Versão `$tag`, com as mudanças desde `$previous_tag`. Antes de começar, leia a seção **Quebra compatibilidade**.

### 1. Colocar o site em manutenção

1. No serviço `django`, defina `MAINTENANCE_MODE=True`.
2. Pare `celerybeat` e `celeryworker`.
3. Faça o backup do banco.

### 2. Atualizar

1. Troque a imagem de `django`, `celeryworker`, `celerybeat` e `flower` pela da versão `$tag`.
2. Rode as migrações uma vez, num container da imagem nova:

   ```bash
   python manage.py migrate 2>&1 | tee migrate-$tag.log
   ```

### 3. Configurar

Variáveis de ambiente novas (opcionais; sem elas, vale o padrão):

$settings

Tarefas periódicas novas: crie-as no `python manage.py shell` e ative-as no admin, em Tarefas periódicas. Não execute o bigbang de novo: ele desativa todas as tarefas periódicas.

$periodic_tasks

### 4. Sair do modo de manutenção

1. Inicie `celerybeat` e `celeryworker`.
2. No serviço `django`, defina `MAINTENANCE_MODE=False`.

### Migrações novas

$migrations

### Dependências atualizadas

$dependencies
