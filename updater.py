"""Fetch a clean fast-forward only for an explicitly enabled checkout on main."""

from pathlib import Path
import os, subprocess as sp, sys

BASE = Path(__file__).resolve().parent
REPO = "https://github.com/set-ekb/Domovoy.git"


def git(*args):
    return sp.check_output(
        ["git", *args],
        cwd=BASE,
        text=True,
        timeout=60,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    ).strip()


def update(apply=False):
    if (
        git("remote", "get-url", "origin") != REPO
        or git("branch", "--show-current") != "main"
        or git("status", "--porcelain")
    ):
        return "Пропуск. Для обновления нужна чистая main и исходный origin."
    old = git("rev-parse", "HEAD")
    git("fetch", "--no-tags", "origin", "main")
    target = git("rev-parse", "FETCH_HEAD")
    if old == target:
        return "Установлена последняя версия."
    if not apply:
        return "Доступна версия " + target[:8]
    git("merge-base", "--is-ancestor", old, target)
    if (
        git("rev-parse", "HEAD") != old
        or git("branch", "--show-current") != "main"
        or git("status", "--porcelain")
    ):
        return "Обновление пропущено из-за изменений."
    git("merge", "--ff-only", target)
    return "Обновлены исходники. Перезапусти панель после проверки зависимостей."


if __name__ == "__main__":
    print(update(sys.argv[1:] == ["--apply"]))
