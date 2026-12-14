#!/usr/bin/env python3
"""
Gera o rascunho das notas de release do scieloorg/core.

O texto tem, nesta ordem:
- as instruções de instalação, configuração e manutenção
  (.github/release-template.md), completadas com as migrações, as variáveis
  de ambiente, as dependências e as tarefas periódicas novas, lidas do git;
- os PRs distribuídos nas categorias de .github/release.yml, pelos labels
  ou, no PR sem label, pelo título;
- o bloco "What's Changed" e o "Full Changelog" gerados pelo GitHub.

Requer git, gh (autenticado) e PyYAML.

Uso:
    python .github/scripts/release_notes.py v3.17.0 [--previous v3.16.0] [--target HEAD]
"""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from string import Template

import yaml

GITHUB_DIR = Path(__file__).resolve().parents[1]
TEMPLATE = GITHUB_DIR / "release-template.md"
CATEGORIES = GITHUB_DIR / "release.yml"
CHANGELOG_CONFIG = ".github/release-changelog.yml"
REPO = os.environ.get("GITHUB_REPOSITORY", "scieloorg/core")

REQUIREMENTS = ("requirements/base.txt", "requirements/production.txt")
SETTINGS = "config/settings"
SCHEDULER = "bigbang/tasks_scheduler.py"

PR_URL = re.compile(r"/pull/(\d+)\b")
ENV_VAR = re.compile(
    r"\benv(?:\.\w+)?\(\s*[\"'](\w+)[\"'](?:\s*,\s*default\s*=\s*([^),\n]+))?"
)
SCHEDULE_FUNCTION = re.compile(r"^def (schedule_\w+)\(", re.MULTILINE)
REQUIREMENT = re.compile(
    r"^(?:git\+\S+@(?P<git_version>[\w.]+)#egg=(?P<git_name>[\w.-]+)"
    r"|(?P<name>[\w.\[\]-]+)\s*(?P<op>==|>=|<=|~=|<|>)\s*(?P<version>[^\s#;]+))"
)
# label atribuído pelo título ao PR sem label; sem correspondência, o PR vai
# para a categoria "*"
TITLE_LABELS = (
    (re.compile(r"^\w+(\([^)]*\))?!:", re.I), "breaking-change"),
    (re.compile(r"^(feat|adiciona|cria|expõe|implementa|inclui)\b", re.I), "enhancement"),
    (re.compile(r"^(fix|perf|refactor|corrige|evita|melhora|otimiza)\b", re.I), "improvement"),
)


def run(*cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def gh_json(*args):
    return json.loads(run("gh", *args))


def generate_changelog(tag, previous, target):
    """Bloco "What's Changed" + "Full Changelog", como o GitHub o gera."""
    args = [
        "api", "-X", "POST", f"repos/{REPO}/releases/generate-notes",
        "-f", f"tag_name={tag}",
        "-f", f"previous_tag_name={previous}",
        "-f", f"target_commitish={target}",
    ]
    try:
        return gh_json(*args, "-f", f"configuration_file_path={CHANGELOG_CONFIG}")["body"]
    except subprocess.CalledProcessError:
        # a configuração sem categorias ainda não existe no repositório
        return gh_json(*args)["body"]


def guess_label(pr):
    if "BREAKING CHANGE" in (pr["body"] or ""):
        return "breaking-change"
    for pattern, label in TITLE_LABELS:
        if pattern.search(pr["title"]):
            return label


def classify(changelog, categories):
    """Distribui as linhas do changelog nas categorias, mantendo o texto."""
    sections = {category["title"]: [] for category in categories}
    unlabeled = []
    for line in changelog.splitlines():
        found = PR_URL.search(line)
        if not line.startswith("* ") or not found:
            continue
        number = found.group(1)
        pr = gh_json("pr", "view", number, "-R", REPO, "--json", "title,body,labels")
        labels = {label["name"] for label in pr["labels"]}
        if not labels:
            unlabeled.append(f"#{number}")
            labels = {guess_label(pr)}
        for category in categories:
            if "*" in category["labels"] or labels & set(category["labels"]):
                sections[category["title"]].append(line)
                break
    blocks = [
        f"## {title}\n\n" + "\n".join(lines)
        for title, lines in sections.items()
        if lines
    ]
    if unlabeled:
        blocks.insert(
            0,
            "<!-- PRs sem label, classificados pelo título (revisar): "
            + ", ".join(unlabeled) + " -->",
        )
    return "\n\n".join(blocks)


def changed_lines(sign, previous, ref, *paths):
    """Linhas adicionadas (sign="+") ou removidas (sign="-") entre previous e ref."""
    diff = run("git", "diff", "-U0", previous, ref, "--", *paths)
    return [
        line[1:]
        for line in diff.splitlines()
        if line.startswith(sign) and not line.startswith(sign * 3)
    ]


def as_list(items, empty):
    return "\n".join(f"- {item}" for item in items) or f"- {empty}"


def new_migrations(previous, ref):
    names = run(
        "git", "diff", "--name-only", "--diff-filter=A", previous, ref,
        "--", "*/migrations/0*.py",
    ).split()
    items = []
    for name in names:
        path = Path(name)
        item = f"`{path.parts[-3]}.{path.stem}`"
        if "RunPython" in run("git", "show", f"{ref}:{name}"):
            item += (
                " — migração de dados (`RunPython`): conferir na saída do"
                " `migrate` os avisos que ela registrar"
            )
        items.append(item)
    return as_list(items, "Nenhuma.")


def new_settings(previous, ref):
    added = dict(ENV_VAR.findall("\n".join(changed_lines("+", previous, ref, SETTINGS))))
    removed = dict(ENV_VAR.findall("\n".join(changed_lines("-", previous, ref, SETTINGS))))
    return as_list(
        (
            f"`{name}` (padrão: `{default.strip()}`)" if default else f"`{name}`"
            for name, default in added.items()
            if name not in removed
        ),
        "Nenhuma.",
    )


def requirements(lines):
    versions = {}
    for line in lines:
        found = REQUIREMENT.match(line.strip())
        if found:
            name = found["git_name"] or found["name"]
            version = found["git_version"] or f"{found['op']}{found['version']}"
            versions[name.lower()] = version.removeprefix("==")
    return versions


def major(version):
    found = re.search(r"\d+", version or "")
    return found and found.group()


def dependency_changes(previous, ref):
    old = requirements(changed_lines("-", previous, ref, *REQUIREMENTS))
    new = requirements(changed_lines("+", previous, ref, *REQUIREMENTS))
    items = []
    for name, version in new.items():
        before = old.get(name)
        if before == version:
            continue
        item = f"{name} {before or '(nova)'} → {version}"
        if before and major(before) != major(version):
            item += " **(versão major)**"
        items.append(item)
    items.extend(f"{name} (removida)" for name in old.keys() - new.keys())
    return as_list(items, "Nenhuma.")


def new_periodic_tasks(previous, ref):
    names = SCHEDULE_FUNCTION.findall("\n".join(changed_lines("+", previous, ref, SCHEDULER)))
    module = SCHEDULER.removesuffix(".py").replace("/", ".")
    return as_list(
        (f'`from {module} import {name}; {name}("<usuário>")`' for name in names),
        "Nenhuma.",
    )


def tag_exists(tag):
    return subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
        capture_output=True,
    ).returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tag", help="tag da nova versão")
    parser.add_argument("--previous", help="tag anterior (padrão: a última tag antes da nova)")
    parser.add_argument("--target", default="HEAD", help="commit da nova versão, se a tag ainda não existe (padrão: HEAD)")
    args = parser.parse_args()

    ref = args.tag if tag_exists(args.tag) else run("git", "rev-parse", args.target).strip()
    previous = args.previous or run(
        "git", "describe", "--tags", "--abbrev=0", "--match", "v*",
        "--exclude", args.tag, ref,
    ).strip()

    deploy = Template(TEMPLATE.read_text()).safe_substitute(
        tag=args.tag,
        previous_tag=previous,
        migrations=new_migrations(previous, ref),
        settings=new_settings(previous, ref),
        dependencies=dependency_changes(previous, ref),
        periodic_tasks=new_periodic_tasks(previous, ref),
    )
    changelog = generate_changelog(args.tag, previous, ref)
    categories = yaml.safe_load(CATEGORIES.read_text())["changelog"]["categories"]
    print("\n\n".join((deploy.strip(), classify(changelog, categories), changelog.strip())))


if __name__ == "__main__":
    main()
