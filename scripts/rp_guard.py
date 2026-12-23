#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Детерминированный помощник для immersive-rp-gm v3.0.
Работает вне промпта (0 токенов контекста до вызова):
  - audit : проверка целостности Память.md (5 блоков), Хронология.md и Мир.md
  - lint  : проверка черновика ответа на штампы, эхо-повторы, утечки языка/тегов и обрывы
  - brief : сборка чистого брифинга состояния после сжатия контекста (compaction)
"""

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

REQUIRED_MEMORY_SECTIONS = [
    "## Кто и как",
    "## СЕЙЧАС",
    "## Активный фон ПОВ",
    "## Закрыто и висит",
    "## Последние дни и Буфер",
]

# Внешние паттерны проверки (не попадают в сам промпт — нет эффекта «Розового слона»)
CLICHE_PATTERNS = [
    ("абстрактное нутро", re.compile(r"внутри\s+(?:у\s+меня\s+)?(?:вс[ёе]\s+)?(?:сжалось|сжимается|оборвалось|обрывается|ёкнуло|размякло|перевернулось|замерло)", re.I)),
    ("абстрактная грудь", re.compile(r"в\s+груди\s+(?:у\s+меня\s+)?(?:что-то\s+|вс[ёе]\s+)?(?:сжалось|оборвалось|ёкнуло|ноет|заныло|разлилось)", re.I)),
    ("сердце в горле", re.compile(r"сердц[еа]\s+(?:у\s+меня\s+)?(?:колотилось|бь[ёе]тся|стучало)\s+(?:где-то\s+)?в\s+горл[еа]", re.I)),
    ("штамп жвачка", re.compile(r"тянул[иао]сь,?\s+как\s+жвачка", re.I)),
    ("пробуя слово на вкус", re.compile(r"(?:будто|словно)\s+пробуя\s+(?:слово|слова|имя)\s+на\s+(?:вкус|прочность)", re.I)),
    ("эхо-открывашка", re.compile(r"^\s*—\s*[^—\n]{2,60}\??\s*—\s*(?:повторил[аи]?|переспросил[аи]?)\s+я\b", re.I | re.M)),
    ("напутствие с кличкой", re.compile(r"(?:Ну\s+что|Ну\s+вот)[,.]?\s*(?:стипендиат|бунтарь|мастер|рассказчик|дегустатор|колдун|художник)\b", re.I)),
]

LEAK_PATTERNS = [
    ("тег мышления/мета-комментарий", re.compile(r"</?think>|<!--\s*Память|\[At\s+the\s+|When\s+time\s+passes:|Let\s+me\s+check", re.I)),
    ("случайные английские слова", re.compile(r"\b(?:belonged|pillow|actually|meanwhile|therefore|suddenly|because|instead|although)\b", re.I)),
    ("саморедактура в прозе", re.compile(r"\.\.\.\s*(?:нет,\s*(?:этого\s+я\s+не\s+знаю|чемодан\s+был|то\s+есть)|—\s*то\s+есть,\s*взглянула)", re.I)),
    ("хвостовой мета-вопрос", re.compile(r"(?:Что\s+(?:ты\s+)?(?:с)?делаешь|Твой\s+(?:ход|ответ)|Как\s+поступишь)\??\s*[»\"]?\s*$", re.I)),
]


def read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def cmd_audit(base_dir: Path) -> int:
    issues = []
    mem_path = base_dir / "Память.md"
    chr_path = base_dir / "Хронология.md"
    wld_path = base_dir / "Мир.md"

    if not mem_path.exists():
        issues.append("[CRITICAL] Не найден файл Память.md")
    else:
        mem_text = read_utf8(mem_path)
        lines = mem_text.splitlines()
        headers = [l.strip() for l in lines if l.strip().startswith("## ")]
        counts = Counter(headers)
        for h, c in counts.items():
            if c > 1:
                issues.append(f"[ERROR] Дубликат заголовка в Память.md: '{h}' ({c} раза)")

        for req in REQUIRED_MEMORY_SECTIONS:
            if not any(h.startswith(req) for h in headers):
                issues.append(f"[WARN] В Память.md отсутствует раздел: '{req}'")

        if "ЯКОРЬ" not in mem_text:
            issues.append("[WARN] В Память.md отсутствует <!-- ЯКОРЬ: ... --> в конце файла")

        if len(lines) > 75:
            issues.append(f"[WARN] Память.md разрослась до {len(lines)} строк (ориентир ≤ 60–75) — сожмите старое в Хронология.md")

    if chr_path.exists():
        chr_text = read_utf8(chr_path)
        date_headers = re.findall(r"^##\s+\[(\d{4}-\d{2}-\d{2})\]", chr_text, re.M)
        d_counts = Counter(date_headers)
        for d, c in d_counts.items():
            if c > 1:
                issues.append(f"[ERROR] Дубликат блока даты в Хронология.md: [{d}] ({c} раза)")
        if "<!-- КОНЕЦ -->" not in chr_text:
            issues.append("[WARN] В Хронология.md отсутствует якорь <!-- КОНЕЦ -->")

    if wld_path.exists():
        wld_text = read_utf8(wld_path)
        if "## Кто что знает" not in wld_text:
            issues.append("[WARN] В Мир.md отсутствует раздел '## Кто что знает'")

    if issues:
        print("AUDIT ISSUES:")
        for item in issues:
            print(" -", item)
        return 1
    print("AUDIT OK: Память, Хронология и Мир структурно чисты.")
    return 0


def cmd_lint(text: str) -> int:
    warnings = []
    stripped = text.strip()
    if not stripped:
        print("LINT ERROR: пустой текст")
        return 1

    for name, pat in LEAK_PATTERNS:
        m = pat.search(stripped)
        if m:
            warnings.append(f"[LEAK:{name}] найдено: {m.group(0)!r}")

    for name, pat in CLICHE_PATTERNS:
        matches = pat.findall(stripped)
        if matches:
            warnings.append(f"[CLICHE:{name}] x{len(matches)}: {matches[0]!r}")

    kak_budto = len(re.findall(r"\bкак\s+будто\b", stripped, re.I))
    if kak_budto > 3:
        warnings.append(f"[STYLE] Повтор 'как будто' ({kak_budto} раз) — часть сравнений заменить на действие")

    devchonka = len(re.findall(r"как\s+(?:маленькая|девчонка)\b", stripped, re.I))
    if devchonka > 1:
        warnings.append(f"[STYLE] Повтор 'как девчонка/маленькая' ({devchonka} раз)")

    if not re.search(r"[.!?…»\")*\]\n]$", stripped):
        warnings.append(f"[TRUNCATION] Пост обрывается без конечной пунктуации: ...{stripped[-25:]!r}")

    if warnings:
        print("LINT WARNINGS:")
        for w in warnings:
            print(" -", w)
        return 1
    print("LINT OK: черновик чист.")
    return 0


def cmd_brief(base_dir: Path) -> int:
    mem_path = base_dir / "Память.md"
    chr_path = base_dir / "Хронология.md"
    wld_path = base_dir / "Мир.md"

    print("=== БРИФИНГ СОСТОЯНИЯ (REHYDRATION) ===\n")
    if mem_path.exists():
        print("--- Память.md ---")
        print(read_utf8(mem_path).strip())
    else:
        print("[Память.md не найдена]")

    if chr_path.exists():
        chr_text = read_utf8(chr_path)
        blocks = re.split(r"(?=^##\s+\[)", chr_text, flags=re.M)
        day_blocks = [b.strip() for b in blocks if b.strip().startswith("## [")]
        if day_blocks:
            print("\n--- Последние 2 записи Хронология.md ---")
            for b in day_blocks[-2:]:
                print(b)

    if wld_path.exists():
        wld_text = read_utf8(wld_path)
        m = re.search(r"(## Кто что знает[\s\S]*?)(?=\n## |\Z)", wld_text)
        if m:
            print("\n--- Мир.md (Кто что знает) ---")
            print(m.group(1).strip())
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="RP Guard v3.0 для immersive-rp-gm")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_audit = sub.add_parser("audit", help="Проверить структуру файлов памяти")
    p_audit.add_argument("--dir", default=".", help="Каталог партии")

    p_lint = sub.add_parser("lint", help="Проверить черновик ответа на штампы и утечки")
    p_lint.add_argument("--file", help="Путь к файлу с текстом")
    p_lint.add_argument("--text", help="Текст строкой")
    p_lint.add_argument("--stdin", action="store_true", help="Читать текст из stdin")

    p_brief = sub.add_parser("brief", help="Вывести срез состояния после compaction")
    p_brief.add_argument("--dir", default=".", help="Каталог партии")

    args = parser.parse_args()
    if args.cmd == "audit":
        return cmd_audit(Path(args.dir))
    if args.cmd == "brief":
        return cmd_brief(Path(args.dir))
    if args.cmd == "lint":
        if args.file:
            text = read_utf8(Path(args.file))
        elif args.text is not None:
            text = args.text
        elif args.stdin or not sys.stdin.isatty():
            text = sys.stdin.read()
        else:
            print("Укажите --file, --text или --stdin", file=sys.stderr)
            return 2
        return cmd_lint(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
