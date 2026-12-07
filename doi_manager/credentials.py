"""
Senha das contas Crossref (CrossrefAccount).

A senha não é guardada no banco. A conta indica a origem da senha
(password_source) e uma referência a ela:

- variável de ambiente (password_env_var): o nome da variável deve começar
  com settings.DOI_MANAGER_PASSWORD_ENV_VAR_PREFIX (padrão "CROSSREF_"),
  para que a interface não possa apontar para outras variáveis do sistema
  (por exemplo, a senha do banco de dados)
- arquivo de segredo (password_secret_file): nome de um arquivo dentro de
  settings.DOI_MANAGER_SECRETS_DIR (padrão "/run/secrets", onde o Docker e o
  Kubernetes montam os secrets); caminhos fora desse diretório são recusados
"""
import os

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from doi_manager import choices
from doi_manager.exceptions import CrossrefPasswordError


def get_env_var_prefix():
    return getattr(settings, "DOI_MANAGER_PASSWORD_ENV_VAR_PREFIX", "CROSSREF_")


def get_secrets_dir():
    return getattr(settings, "DOI_MANAGER_SECRETS_DIR", "/run/secrets")


def check_env_var_name(name):
    """
    Retorna a mensagem de erro do nome da variável de ambiente ou None
    """
    if not name:
        return _("Inform the environment variable with the password")
    prefix = get_env_var_prefix()
    if not name.startswith(prefix):
        return _("The environment variable name must start with %(prefix)s") % {
            "prefix": prefix
        }


def get_secret_file_path(name):
    """
    Caminho do arquivo de segredo, que deve estar dentro do diretório de
    segredos (CrossrefPasswordError se não estiver)
    """
    if not name:
        raise CrossrefPasswordError(_("Inform the secret file with the password"))
    secrets_dir = os.path.realpath(get_secrets_dir())
    path = os.path.realpath(os.path.join(secrets_dir, name))
    if os.path.commonpath([secrets_dir, path]) != secrets_dir or path == secrets_dir:
        raise CrossrefPasswordError(
            _("The secret file must be in %(secrets_dir)s") % {"secrets_dir": secrets_dir}
        )
    return path


def check_password_reference(password_source, env_var=None, secret_file=None):
    """
    Valida a referência à senha, sem ler a senha.
    Retorna um dicionário {campo: mensagem de erro}
    """
    errors = {}
    if password_source == choices.PASSWORD_SOURCE_ENV_VAR:
        message = check_env_var_name(env_var)
        if message:
            errors["password_env_var"] = message
    elif password_source == choices.PASSWORD_SOURCE_SECRET_FILE:
        try:
            get_secret_file_path(secret_file)
        except CrossrefPasswordError as e:
            errors["password_secret_file"] = str(e)
    else:
        errors["password_source"] = _("Unknown password source")
    return errors


def get_password(password_source, env_var=None, secret_file=None):
    """
    Lê a senha na origem indicada (CrossrefPasswordError se não houver)
    """
    errors = check_password_reference(password_source, env_var, secret_file)
    if errors:
        raise CrossrefPasswordError("; ".join(str(e) for e in errors.values()))

    if password_source == choices.PASSWORD_SOURCE_ENV_VAR:
        password = os.environ.get(env_var)
        if not password:
            raise CrossrefPasswordError(
                _("The environment variable %(name)s is not set") % {"name": env_var}
            )
        return password

    path = get_secret_file_path(secret_file)
    try:
        with open(path, encoding="utf-8") as fp:
            password = fp.read().strip()
    except OSError:
        raise CrossrefPasswordError(
            _("Unable to read the secret file %(name)s") % {"name": secret_file}
        )
    if not password:
        raise CrossrefPasswordError(
            _("The secret file %(name)s is empty") % {"name": secret_file}
        )
    return password
