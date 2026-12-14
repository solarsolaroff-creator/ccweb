#!/usr/bin/env python3
"""
Скачивает пиксельные анимации Clawd из github.com/CodeChrisB/MyClawd
и собирает manifest.js для питомца в ccweb.

Источник — фан-проект, автор пишет «free to use». Если понадобится
свой персонаж, меняется только список сетов и папка с гифками.
"""

import json
import os
import re
import urllib.request
from pathlib import Path

RAW = "https://raw.githubusercontent.com/CodeChrisB/MyClawd/main"
OUT = Path(__file__).resolve().parent.parent / "web" / "pet"

# что берём: имя сета -> как называется состояние в ccweb
CURATED = [
    "idle",
    "idle-coffee",
    "idle-doze",
    "idle-yawn",
    "thinking",
    "bash",
    "reading",
    "writing",
    "search",
    "done",
    "tool-failure",
    "hello",
    "celebrate",
    "crash",
]


def get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def main():
    src = get(f"{RAW}/sets.js").decode("utf-8")
    play = json.loads(re.search(r"const PLAY = (\{.*?\});\n", src, re.S).group(1))

    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {}
    total = 0

    for name in CURATED:
        data = play.get(name)
        if not data:
            print(f"нет сета {name}, пропуск")
            continue
        folder = OUT / name
        folder.mkdir(parents=True, exist_ok=True)
        files = ["enter.gif", "exit.gif"] + [loop for loop, _ in data["loops"]]

        for f in files:
            dst = folder / f
            if dst.exists():
                continue
            dst.write_bytes(get(f"{RAW}/sets/{name}/{f}"))
            total += dst.stat().st_size

        manifest[name] = {"enter": data["enter"], "exit": data["exit"], "loops": data["loops"]}
        print(f"{name}: {len(files)} файлов")

    (OUT / "manifest.js").write_text(
        "// сгенерировано tools/fetch_pet.py\nconst PET_DATA = "
        + json.dumps(manifest, ensure_ascii=False, indent=0)
        + ";\n",
        encoding="utf-8",
    )
    print(f"готово: {total / 1024:.0f} КБ")


if __name__ == "__main__":
    main()
