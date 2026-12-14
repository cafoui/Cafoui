"""Met à jour les fichiers de traduction (cafoui/resources/i18n/cafoui_<langue>.ts).

Parcourt le code de Cafoui et relève chaque texte à traduire :
- ``self.tr("…")`` dans une classe Qt : contexte = nom de la classe ;
- ``tr("…")`` et ``tr_noop("…")`` du cœur (cafoui/core/i18n.py) : contexte « Cafoui ».

Les traductions déjà faites sont conservées ; un texte qui a disparu du code
est gardé, marqué « vanished » (Qt Linguist le grise), pour ne perdre aucun
travail. Le fichier s'ouvre avec Qt Linguist ou un éditeur de texte.

Usage :
    python tools/update_translations.py          # écrit les fichiers
    python tools/update_translations.py --check  # code 1 si un fichier n'est pas à jour
"""

import ast
import glob
import os
import sys
import xml.etree.ElementTree as ElementTree
from xml.sax.saxutils import escape

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PACKAGE = os.path.join(ROOT, "cafoui")
I18N_DIR = os.path.join(PACKAGE, "resources", "i18n")
LANGUAGES = ("en", "fon", "yo")
CORE_CONTEXT = "Cafoui"
CORE_FUNCTIONS = ("tr", "tr_noop")


class _Collector(ast.NodeVisitor):
    def __init__(self, filename: str):
        self.filename = filename
        self.classes = []
        self.messages = []     # (contexte, texte, fichier)
        self.problems = []     # (fichier, ligne, explication)

    def visit_ClassDef(self, node):
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()

    def visit_Call(self, node):
        func = node.func
        context = None
        if isinstance(func, ast.Name) and func.id in CORE_FUNCTIONS:
            context = CORE_CONTEXT
        elif isinstance(func, ast.Attribute) and func.attr == "tr":
            if isinstance(func.value, ast.Name) and func.value.id == "self" and self.classes:
                context = self.classes[-1]
            else:
                self.problems.append((self.filename, node.lineno,
                                      "« .tr() » hors de self : utiliser tr() du cœur"))
        if context is not None and node.args:
            argument = node.args[0]
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                self.messages.append((context, argument.value, self.filename))
            elif not (context == CORE_CONTEXT and func.id == "tr"):
                self.problems.append((self.filename, node.lineno,
                                      "texte non littéral : le marquer avec tr_noop()"))
        self.generic_visit(node)


def extract(package: str = PACKAGE) -> tuple:
    """Textes à traduire, dans l'ordre du code et sans doublon ; et problèmes relevés."""
    messages, problems, seen = [], [], set()
    for path in sorted(glob.glob(os.path.join(package, "**", "*.py"), recursive=True)):
        relative = os.path.relpath(path, ROOT).replace(os.sep, "/")
        collector = _Collector(relative)
        collector.visit(ast.parse(open(path, encoding="utf-8").read(), path))
        problems += collector.problems
        for message in collector.messages:
            if message[:2] not in seen:
                seen.add(message[:2])
                messages.append(message)
    return messages, problems


def _existing(path: str) -> dict:
    """{(contexte, texte): (traduction, type)} d'un fichier .ts existant."""
    if not os.path.exists(path):
        return {}
    result = {}
    for context in ElementTree.parse(path).getroot().iter("context"):
        name = context.findtext("name", "")
        for message in context.iter("message"):
            translation = message.find("translation")
            result[(name, message.findtext("source", ""))] = (
                (translation.text or "") if translation is not None else "",
                translation.get("type", "") if translation is not None else "unfinished")
    return result


def render(language: str, messages: list, existing: dict) -> str:
    """Contenu du fichier .ts (ordre stable : contextes triés, textes dans l'ordre du code)."""
    contexts = {}
    for context, source, filename in messages:
        contexts.setdefault(context, []).append((source, filename))
    current = {(context, source) for context, source, _ in messages}
    for (context, source), (text, _kind) in existing.items():
        if (context, source) not in current and text:   # traduction d'un texte disparu
            contexts.setdefault(context, []).append((source, None))

    lines = ['<?xml version="1.0" encoding="utf-8"?>', "<!DOCTYPE TS>",
             f'<TS version="2.1" language="{language}" sourcelanguage="fr">']
    for context in sorted(contexts):
        lines += ["<context>", f"    <name>{escape(context)}</name>"]
        for source, filename in contexts[context]:
            text, kind = existing.get((context, source), ("", "unfinished"))
            if filename is None:
                kind = "vanished"
            elif kind == "vanished" or (not text and not kind):
                kind = "unfinished" if not text else ""
            attribute = f' type="{kind}"' if kind else ""
            lines.append("    <message>")
            if filename:
                lines.append(f'        <location filename="../../../{filename}"/>')
            lines.append(f"        <source>{escape(source)}</source>")
            lines.append(f"        <translation{attribute}>{escape(text)}</translation>")
            lines.append("    </message>")
        lines.append("</context>")
    lines.append("</TS>")
    return "\n".join(lines) + "\n"


def update(check: bool = False, output: str = I18N_DIR) -> int:
    messages, problems = extract()
    for filename, line, explanation in problems:
        print(f"{filename}:{line} : {explanation}")
    os.makedirs(output, exist_ok=True)
    outdated = []
    for language in LANGUAGES:
        path = os.path.join(output, f"cafoui_{language}.ts")
        content = render(language, messages, _existing(path))
        previous = open(path, encoding="utf-8").read() if os.path.exists(path) else None
        if content != previous:
            outdated.append(path)
            if not check:
                with open(path, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(content)
    print(f"{len(messages)} textes à traduire ; "
          + (f"{len(outdated)} fichier(s) " + ("à mettre à jour" if check else "mis à jour")
             if outdated else "fichiers à jour"))
    return 1 if (problems or (check and outdated)) else 0


if __name__ == "__main__":
    sys.exit(update(check="--check" in sys.argv[1:]))
