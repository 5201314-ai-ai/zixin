"""Local pronunciation and character-form review app."""

from __future__ import annotations

import json
import ipaddress
import math
import os
import random
import re
import socket
import sqlite3
import uuid
import webbrowser
from datetime import datetime
from pathlib import Path
from threading import Timer

from flask import Flask, g, jsonify, render_template, request, send_file


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "zixin.db"
POLYPHONE_FILE = BASE_DIR / "data" / "polyphones.txt"
GLYPH_FILE = BASE_DIR / "data" / "glyphs.txt"
MAX_QUESTION_COUNT = 50
PAGE_SIZE = 40
MODES = {
    "pinyin": "字音",
    "glyph": "字形",
    "mixed": "混合",
    "wrong_pinyin": "字音错题",
    "wrong_glyph": "字形错题",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS pinyin_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_no INTEGER NOT NULL,
    letter TEXT NOT NULL,
    char TEXT NOT NULL,
    reading TEXT NOT NULL,
    word TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    week INTEGER NOT NULL,
    custom INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS glyph_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_no INTEGER NOT NULL,
    group_chars TEXT NOT NULL,
    word TEXT NOT NULL,
    target TEXT NOT NULL,
    pinyin TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    week INTEGER NOT NULL,
    custom INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wrongs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    item_key TEXT NOT NULL,
    source_text TEXT NOT NULL DEFAULT '',
    wrong_text TEXT NOT NULL,
    correct_text TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL,
    week INTEGER NOT NULL DEFAULT 0,
    wrong_count INTEGER NOT NULL DEFAULT 1,
    correct_streak INTEGER NOT NULL DEFAULT 0,
    mastered INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    UNIQUE(kind, item_key)
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    config_json TEXT NOT NULL,
    questions_json TEXT NOT NULL,
    current_index INTEGER NOT NULL DEFAULT 0,
    selections_json TEXT NOT NULL DEFAULT '{}',
    answers_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    question_index INTEGER NOT NULL,
    kind TEXT NOT NULL,
    selected_index INTEGER NOT NULL,
    correct_index INTEGER NOT NULL,
    is_correct INTEGER NOT NULL,
    answered_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pinyin_week ON pinyin_words(week, active);
CREATE INDEX IF NOT EXISTS idx_glyph_week ON glyph_words(week, active);
CREATE INDEX IF NOT EXISTS idx_wrong_kind ON wrongs(kind, mastered);
CREATE INDEX IF NOT EXISTS idx_session_status ON sessions(status, updated_at);
"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def clean_word(value: str) -> tuple[str, str]:
    """Remove textbook role notes while keeping them for the explanation."""
    value = re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", str(value)).strip()
    notes: list[str] = []
    while True:
        match = re.match(r"^[（(]([^）)]+)[）)]", value)
        if not match:
            break
        notes.append(match.group(1).strip())
        value = value[match.end() :].strip()
    while True:
        match = re.search(r"[（(]([^）)]*)[）)]\s*$", value)
        if not match:
            break
        notes.append(match.group(1).strip())
        value = value[: match.start()].strip()
    value = re.sub(r"[（(][^）)]*[）)]", "", value)
    value = re.sub(r"\s+", "", value)
    return value, "；".join(note for note in notes if note)


def parse_weeks(raw: object) -> list[int]:
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list):
        raise ValueError("学习周格式不正确")
    weeks = sorted({int(value) for value in raw})
    if any(value < 1 or value > 99 for value in weeks):
        raise ValueError("学习周超出范围")
    return weeks


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=os.environ.get("ZIXIN_DB", str(DEFAULT_DB)),
        TESTING=False,
    )
    if test_config:
        app.config.update(test_config)

    app.teardown_appcontext(close_db)
    install_error_handlers(app)
    with app.app_context():
        init_db()
    register_routes(app)
    return app


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(current_database_path())
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def current_database_path() -> str:
    from flask import current_app

    return str(current_app.config["DATABASE"])


def init_db() -> None:
    db = get_db()
    db.executescript(SCHEMA)
    session_columns = {
        row["name"] for row in db.execute("PRAGMA table_info(sessions)")
    }
    if "selections_json" not in session_columns:
        db.execute(
            "ALTER TABLE sessions ADD COLUMN selections_json "
            "TEXT NOT NULL DEFAULT '{}'"
        )
    if db.execute("SELECT COUNT(*) FROM pinyin_words").fetchone()[0] == 0:
        seed_polyphones(db)
    if db.execute("SELECT COUNT(*) FROM glyph_words").fetchone()[0] == 0:
        seed_glyphs(db)
    db.commit()


def seed_polyphones(db: sqlite3.Connection) -> None:
    lines = [
        line.strip()
        for line in POLYPHONE_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    chars: list[str] = []
    parsed: list[tuple[str, int, str, list[tuple[str, list[str]]]]] = []
    for line in lines:
        parts = line.split("|")
        if len(parts) < 4:
            raise ValueError(f"多音字种子格式错误：{line}")
        letter, number, char, *readings = parts
        if char not in chars:
            chars.append(char)
        parsed.append(
            (
                letter,
                int(number),
                char,
                [
                    (
                        reading.split(":", 1)[0].strip(),
                        reading.split(":", 1)[1].split(","),
                    )
                    for reading in readings
                ],
            )
        )

    char_index = {char: index for index, char in enumerate(chars)}
    payload = []
    for letter, number, char, readings in parsed:
        week = math.ceil((char_index[char] + 1) / 18)
        for reading, words in readings:
            for raw_word in words:
                word, note = clean_word(raw_word)
                active = 1
                if not word or char not in word:
                    note = "；".join(value for value in (note, raw_word) if value)
                    word = char
                    active = 0
                payload.append(
                    (
                        number,
                        letter,
                        char,
                        reading,
                        word,
                        note,
                        week,
                        0,
                        active,
                        "常见多音字 PDF",
                    )
                )
    db.executemany(
        """
        INSERT INTO pinyin_words(
            source_no, letter, char, reading, word, note, week,
            custom, active, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        payload,
    )


def seed_glyphs(db: sqlite3.Connection) -> None:
    lines = [
        line.strip()
        for line in GLYPH_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    payload = []
    for line in lines:
        parts = line.split("|")
        if len(parts) < 3:
            raise ValueError(f"形近字种子格式错误：{line}")
        group_no = int(parts[0])
        group_chars = [value.strip() for value in parts[1].split(",") if value.strip()]
        week = math.ceil(group_no / 6)
        entries = [
            entry.strip()
            for segment in parts[2:]
            for entry in segment.split(";")
            if entry.strip()
        ]
        for entry in entries:
            if "@" in entry:
                target = entry.rsplit("@", 1)[1].strip()
                if target and target not in group_chars:
                    group_chars.append(target)
        for entry in entries:
            if "@" not in entry:
                raise ValueError(f"形近字词条格式错误：{entry}")
            raw_word, target = entry.rsplit("@", 1)
            word, note = clean_word(raw_word)
            target = target.strip()
            if len(target) != 1 or target not in word:
                raise ValueError(f"形近字词条“{entry}”目标字不正确")
            if target not in group_chars:
                group_chars.append(target)
            payload.append(
                (
                    group_no,
                    ",".join(dict.fromkeys(group_chars)),
                    word,
                    target,
                    "",
                    note,
                    week,
                    0,
                    1,
                    "常见形近字 PDF",
                )
            )
    db.executemany(
        """
        INSERT INTO glyph_words(
            group_no, group_chars, word, target, pinyin, note, week,
            custom, active, source
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        payload,
    )


def json_body() -> dict:
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValueError("请求内容不是有效 JSON")
    return payload


def bool_int(value: object, default: int = 1) -> int:
    if value is None:
        return default
    return 1 if bool(value) else 0


def int_field(payload: dict, key: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(payload.get(key, default))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{key} 必须是整数") from error
    return max(minimum, min(maximum, value))


def week_sql(weeks: list[int], alias: str = "") -> tuple[str, list[int]]:
    if not weeks:
        return "", []
    prefix = f"{alias}." if alias else ""
    placeholders = ",".join("?" for _ in weeks)
    return f" AND {prefix}week IN ({placeholders})", weeks


def reading_alternatives(db: sqlite3.Connection) -> dict[str, set[str]]:
    alternatives: dict[str, set[str]] = {}
    for row in db.execute(
        "SELECT DISTINCT char, reading FROM pinyin_words WHERE active = 1"
    ):
        alternatives.setdefault(row["char"], set()).add(row["reading"])
    return alternatives


def pinyin_pool(weeks: list[int]) -> list[dict]:
    db = get_db()
    where, params = week_sql(weeks)
    rows = db.execute(
        """
        SELECT id, source_no, letter, char, reading, word, note, week, source
        FROM pinyin_words WHERE active = 1
        """
        + where,
        params,
    ).fetchall()
    alternatives = reading_alternatives(db)
    pool = []
    for row in rows:
        alternatives_for_char = sorted(
            value for value in alternatives.get(row["char"], set()) if value != row["reading"]
        )
        if not alternatives_for_char:
            continue
        pool.append(
            {
                "id": int(row["id"]),
                "kind": "pinyin",
                "char": row["char"],
                "reading": row["reading"],
                "word": row["word"],
                "note": row["note"],
                "week": int(row["week"]),
                "source_no": int(row["source_no"]),
                "letter": row["letter"],
                "source": row["source"],
                "alternatives": alternatives_for_char,
                "key": f"pinyin:{row['char']}:{row['word']}",
            }
        )
    return pool


def glyph_pool(weeks: list[int]) -> list[dict]:
    db = get_db()
    where, params = week_sql(weeks)
    rows = db.execute(
        """
        SELECT id, group_no, group_chars, word, target, pinyin, note, week, source
        FROM glyph_words WHERE active = 1
        """
        + where,
        params,
    ).fetchall()
    all_words = {row["word"] for row in rows}
    pool = []
    for row in rows:
        characters = [value for value in row["group_chars"].split(",") if value]
        replacements = [
            value
            for value in characters
            if value != row["target"]
            and row["word"].replace(row["target"], value, 1) not in all_words
        ]
        if not replacements:
            continue
        pool.append(
            {
                "id": int(row["id"]),
                "kind": "glyph",
                "group_no": int(row["group_no"]),
                "group_chars": row["group_chars"],
                "word": row["word"],
                "target": row["target"],
                "pinyin": row["pinyin"],
                "note": row["note"],
                "week": int(row["week"]),
                "source": row["source"],
                "replacements": replacements,
                "key": f"glyph:{row['group_no']}:{row['word']}:{row['target']}",
            }
        )
    return pool


def token_from_item(item: dict, wrong: bool = False) -> dict:
    if item["kind"] == "pinyin":
        display = item["word"]
        target = item["char"]
        reading = (
            random.choice(item["alternatives"]) if wrong else item["reading"]
        )
        return {
            "word": display,
            "target": target,
            "reading": reading,
            "correct_word": display,
            "correct_target": target,
            "correct_reading": item["reading"],
            "note": item["note"],
            "bad": wrong,
            "source_no": item.get("source_no"),
            "letter": item.get("letter", ""),
            "group_no": None,
            "week": item.get("week", 0),
        }

    replacement = random.choice(item["replacements"]) if wrong else item["target"]
    display = item["word"].replace(item["target"], replacement, 1)
    return {
        "word": display,
        "target": replacement,
        "reading": "",
        "correct_word": item["word"],
        "correct_target": item["target"],
        "correct_reading": "",
        "note": item["note"],
        "bad": wrong,
        "source_no": None,
        "letter": "",
        "group_no": item.get("group_no"),
        "week": item.get("week", 0),
    }


def option_view(letter: str, tokens: list[dict], is_correct: bool) -> dict:
    return {"letter": letter, "tokens": tokens, "is_correct": is_correct}


def normal_question(
    kind: str,
    picked: list[dict],
    words_per_option: int,
) -> dict:
    size = words_per_option
    correct_tokens = [token_from_item(item) for item in picked[:size]]
    wrong_options = []
    for offset in range(1, 4):
        chunk = picked[offset * size : (offset + 1) * size]
        tokens = [token_from_item(chunk[0], wrong=True)]
        tokens.extend(token_from_item(item) for item in chunk[1:])
        wrong_options.append(option_view("ABCD"[offset], tokens, False))

    correct_option = option_view("ABCD"[0], correct_tokens, True)
    options = wrong_options + [correct_option]
    random.shuffle(options)
    for index, option in enumerate(options):
        option["letter"] = "ABCD"[index]
    return {
        "id": uuid.uuid4().hex,
        "kind": kind,
        "prompt": (
            "下列词语中，多音字的读音全部正确的一项是"
            if kind == "pinyin"
            else "下列词语中，字形全部正确的一项是"
        ),
        "options": options,
        "correct_index": next(
            index for index, option in enumerate(options) if option["is_correct"]
        ),
        "focus_wrong_id": None,
    }


def randomize_items(pool: list[dict]) -> list[dict]:
    result = list({item["word"]: item for item in reversed(pool)}.values())
    random.shuffle(result)
    return result


def append_normal_questions(
    questions: list[dict],
    pool: list[dict],
    kind: str,
    count: int,
    words_per_option: int,
    used_words: set[str] | None = None,
) -> int:
    used_words = used_words if used_words is not None else set()
    deck = randomize_items(
        [item for item in pool if item["word"] not in used_words]
    )
    cursor = 0
    need = 4 * words_per_option
    actual = min(count, len(deck) // need)
    for _ in range(actual):
        picked = deck[cursor : cursor + need]
        cursor += need
        questions.append(normal_question(kind, picked, words_per_option))
        used_words.update(item["word"] for item in picked)
    return actual


def focus_token_from_wrong(row: sqlite3.Row, kind: str) -> tuple[dict, dict]:
    meta = json.loads(row["meta_json"])
    if kind == "pinyin":
        correct = {
            "word": meta["word"],
            "target": meta["char"],
            "reading": meta["correct_reading"],
            "correct_word": meta["word"],
            "correct_target": meta["char"],
            "correct_reading": meta["correct_reading"],
            "note": row["note"],
            "bad": False,
            "source_no": meta.get("source_no"),
            "letter": meta.get("letter", ""),
            "group_no": None,
            "week": int(row["week"]),
        }
        wrong = dict(correct)
        wrong["reading"] = row["wrong_text"]
        wrong["bad"] = True
        return correct, wrong

    correct = {
        "word": row["correct_text"],
        "target": meta["correct_target"],
        "reading": "",
        "correct_word": row["correct_text"],
        "correct_target": meta["correct_target"],
        "correct_reading": "",
        "note": row["note"],
        "bad": False,
        "source_no": None,
        "letter": "",
        "group_no": meta.get("group_no"),
        "week": int(row["week"]),
    }
    wrong = dict(correct)
    wrong["word"] = row["wrong_text"]
    wrong["target"] = meta["wrong_target"]
    wrong["bad"] = True
    return correct, wrong


def wrongbook_question(
    row: sqlite3.Row,
    kind: str,
    pads: list[dict],
    words_per_option: int,
) -> dict:
    correct_focus, _wrong_focus = focus_token_from_wrong(row, kind)
    size = words_per_option
    cursor = 0

    correct_tokens = [correct_focus]
    correct_tokens.extend(token_from_item(item) for item in pads[cursor : cursor + size - 1])
    cursor += size - 1

    wrong_options = []
    for _ in range(3):
        chunk = pads[cursor : cursor + size]
        cursor += size
        tokens = [token_from_item(chunk[0], wrong=True)]
        tokens.extend(token_from_item(item) for item in chunk[1:])
        wrong_options.append(option_view("A", tokens, False))

    options = wrong_options + [option_view("D", correct_tokens, True)]
    random.shuffle(options)
    for index, option in enumerate(options):
        option["letter"] = "ABCD"[index]
    return {
        "id": uuid.uuid4().hex,
        "kind": kind,
        "prompt": (
            "下列词语中，多音字的读音全部正确的一项是"
            if kind == "pinyin"
            else "下列词语中，字形全部正确的一项是"
        ),
        "options": options,
        "correct_index": next(
            index for index, option in enumerate(options) if option["is_correct"]
        ),
        "focus_wrong_id": int(row["id"]),
    }


def capacity(pool: list[dict], words_per_option: int) -> int:
    unique_words = {item["word"] for item in pool}
    return len(unique_words) // (4 * words_per_option)


def build_wrong_questions(
    kind: str,
    count: int,
    words_per_option: int,
    weeks: list[int],
) -> tuple[list[dict], int]:
    db = get_db()
    where, params = week_sql(weeks)
    rows = db.execute(
        """
        SELECT * FROM wrongs
        WHERE kind = ? AND mastered = 0
        """
        + where
        + " ORDER BY wrong_count DESC, last_seen DESC",
        [kind, *params],
    ).fetchall()
    if not rows:
        raise LookupError(f"{MODES[kind]}错题本还是空的")

    pool = pinyin_pool(weeks) if kind == "pinyin" else glyph_pool(weeks)
    focus_words = set()
    for row in rows:
        meta = json.loads(row["meta_json"])
        focus_words.add(meta.get("word") or row["correct_text"])
    pool = [item for item in pool if item["word"] not in focus_words]
    need_pads = 4 * words_per_option - 1
    unique_pad_count = len({item["word"] for item in pool})
    max_count = min(
        count,
        len(rows),
        unique_pad_count // need_pads if need_pads else 0,
    )
    if max_count < 1:
        raise LookupError("当前可用词条不足，无法组成完整选项")

    deck = randomize_items(pool)
    selected_rows = list(rows[:max_count])
    questions = []
    cursor = 0
    for row in selected_rows:
        pads = deck[cursor : cursor + need_pads]
        cursor += need_pads
        questions.append(wrongbook_question(row, kind, pads, words_per_option))
    random.shuffle(questions)
    return questions, max_count


def build_session_questions(
    mode: str,
    count: int,
    words_per_option: int,
    weeks: list[int],
) -> tuple[list[dict], str]:
    if mode in {"pinyin", "glyph"}:
        pool = pinyin_pool(weeks) if mode == "pinyin" else glyph_pool(weeks)
        possible = capacity(pool, words_per_option)
        if possible < 1:
            raise LookupError("筛选范围内没有足够的可出题词条")
        actual = min(count, possible)
        questions: list[dict] = []
        actual = append_normal_questions(
            questions, pool, mode, actual, words_per_option
        )
        random.shuffle(questions)
    elif mode == "mixed":
        pinyin_items = pinyin_pool(weeks)
        glyph_items = glyph_pool(weeks)
        pair_capacity = min(
            capacity(pinyin_items, words_per_option),
            capacity(glyph_items, words_per_option),
        )
        actual = min(count, pair_capacity * 2)
        if actual < 2:
            raise LookupError("筛选范围内没有足够的字音和字形词条")
        pinyin_count = actual // 2
        glyph_count = actual - pinyin_count
        questions = []
        used_words: set[str] = set()
        pinyin_count = append_normal_questions(
            questions,
            pinyin_items,
            "pinyin",
            pinyin_count,
            words_per_option,
            used_words,
        )
        glyph_count = append_normal_questions(
            questions,
            glyph_items,
            "glyph",
            glyph_count,
            words_per_option,
            used_words,
        )
        random.shuffle(questions)
    elif mode in {"wrong_pinyin", "wrong_glyph"}:
        kind = "pinyin" if mode == "wrong_pinyin" else "glyph"
        questions, actual = build_wrong_questions(
            kind, count, words_per_option, weeks
        )
    else:
        raise ValueError("未知练习模式")

    if not questions:
        raise LookupError("没有可用的题目")
    message = ""
    if len(questions) < count:
        message = f"当前词库可组成 {len(questions)} 道完整题目，已自动调整题量。"
    return questions, message


def public_token(token: dict) -> dict:
    return {
        "word": token["word"],
        "target": token["target"],
        "reading": token["reading"],
        "note": token["note"],
    }


def public_question(question: dict) -> dict:
    return {
        "id": question["id"],
        "kind": question["kind"],
        "prompt": question["prompt"],
        "options": [
            {
                "letter": option["letter"],
                "tokens": [public_token(token) for token in option["tokens"]],
            }
            for option in question["options"]
        ],
    }


def format_tokens(tokens: list[dict], kind: str) -> str:
    values = []
    for token in tokens:
        if kind == "pinyin":
            values.append(f"{token['word']}（{token['reading']}）")
        else:
            values.append(token["word"])
    return "；".join(values)


def option_text(question: dict, option_index: int) -> str:
    option = question["options"][option_index]
    return format_tokens(option["tokens"], question["kind"])


def explanation_for(question: dict) -> list[dict]:
    result = []
    for index, option in enumerate(question["options"]):
        if option["is_correct"]:
            continue
        bad_tokens = [token for token in option["tokens"] if token["bad"]]
        for token in bad_tokens:
            if question["kind"] == "pinyin":
                message = (
                    f"“{token['word']}”中“{token['target']}”应读 "
                    f"{token['correct_reading']}，不是 {token['reading']}。"
                )
            else:
                message = (
                    f"“{token['word']}”应写作“{token['correct_word']}”，"
                    f"错在“{token['target']}”字。"
                )
            result.append(
                {
                    "option": "ABCD"[index],
                    "word": token["word"],
                    "target": token["target"],
                    "wrong": (
                        token["reading"]
                        if question["kind"] == "pinyin"
                        else token["word"]
                    ),
                    "correct": (
                        token["correct_reading"]
                        if question["kind"] == "pinyin"
                        else token["correct_word"]
                    ),
                    "message": message,
                    "note": token.get("note", ""),
                }
            )
    return result


def is_correct_answer(question: dict, selected: int) -> bool:
    return selected == int(question["correct_index"])


def feedback_for(
    question: dict, selected: int, answered_at: str
) -> dict:
    correct = is_correct_answer(question, selected)
    return {
        "selected": selected,
        "correct": correct,
        "correct_index": int(question["correct_index"]),
        "correct_text": option_text(question, int(question["correct_index"])),
        "selected_text": option_text(question, selected),
        "explanations": explanation_for(question),
        "answered_at": answered_at,
    }


def record_wrong(question: dict, selected: int) -> None:
    db = get_db()
    option = question["options"][selected]
    stamp = now_iso()
    for token in option["tokens"]:
        if not token["bad"]:
            continue
        if question["kind"] == "pinyin":
            item_key = (
                f"pinyin:{token['correct_target']}:{token['correct_word']}:"
                f"{token['correct_reading']}"
            )
            meta = {
                "char": token["correct_target"],
                "word": token["correct_word"],
                "correct_reading": token["correct_reading"],
                "source_no": token.get("source_no"),
                "letter": token.get("letter", ""),
            }
            source_text = "多音字"
        else:
            item_key = (
                f"glyph:{token.get('group_no')}:{token['correct_word']}:"
                f"{token['correct_target']}"
            )
            meta = {
                "group_no": token.get("group_no"),
                "correct_target": token["correct_target"],
                "wrong_target": token["target"],
            }
            source_text = "形近字"
        db.execute(
            """
            INSERT INTO wrongs(
                kind, item_key, source_text, wrong_text, correct_text, note,
                meta_json, week, wrong_count, correct_streak, mastered,
                first_seen, last_seen
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 0, ?, ?)
            ON CONFLICT(kind, item_key) DO UPDATE SET
                wrong_text = excluded.wrong_text,
                correct_text = excluded.correct_text,
                wrong_count = wrongs.wrong_count + 1,
                correct_streak = 0,
                mastered = 0,
                last_seen = excluded.last_seen
            """,
            (
                question["kind"],
                item_key,
                source_text,
                token["reading"]
                if question["kind"] == "pinyin"
                else token["word"],
                token["correct_reading"]
                if question["kind"] == "pinyin"
                else token["correct_word"],
                token.get("note", ""),
                json.dumps(meta, ensure_ascii=False),
                int(token.get("week") or 0),
                stamp,
                stamp,
            ),
        )


def load_session(session_id: str) -> sqlite3.Row | None:
    return get_db().execute(
        "SELECT * FROM sessions WHERE id = ?", (session_id,)
    ).fetchone()


def session_payload(row: sqlite3.Row) -> dict:
    questions = json.loads(row["questions_json"])
    answers = json.loads(row["answers_json"])
    selections = json.loads(row["selections_json"] or "{}")
    status = row["status"]
    current_index = int(row["current_index"])
    current = None
    current_feedback = None
    if status == "active" and current_index < len(questions):
        question = questions[current_index]
        current = public_question(question)
        if str(current_index) in answers:
            current_feedback = answers[str(current_index)]

    config = json.loads(row["config_json"])
    payload = {
        "id": row["id"],
        "mode": row["mode"],
        "mode_label": MODES.get(row["mode"], row["mode"]),
        "config": config,
        "delivery": config.get("delivery", "practice"),
        "status": status,
        "current_index": current_index,
        "total": len(questions),
        "question": current,
        "feedback": current_feedback,
        "answered_count": len(selections),
        "selections": selections,
        "checked": [int(key) for key in answers if str(key).isdigit()],
        "questions": [public_question(question) for question in questions],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "summary": None,
    }
    if status == "completed":
        summary = []
        correct_count = 0
        for index, question in enumerate(questions):
            answer = answers.get(str(index))
            if answer:
                correct_count += int(answer["correct"])
                selected_text = answer["selected_text"]
                correct_text = answer["correct_text"]
                is_correct = bool(answer["correct"])
            else:
                selected_text = "未作答"
                correct_text = option_text(question, int(question["correct_index"]))
                is_correct = False
            summary.append(
                {
                    "index": index + 1,
                    "kind": "字音" if question["kind"] == "pinyin" else "字形",
                    "prompt": question["prompt"],
                    "selected_text": selected_text,
                    "correct_text": correct_text,
                    "correct": is_correct,
                }
            )
        payload["summary"] = {
            "correct": correct_count,
            "wrong": len(questions) - correct_count,
            "total": len(questions),
            "score": round(correct_count / len(questions) * 100) if questions else 0,
            "details": summary,
        }
    return payload


def active_session() -> sqlite3.Row | None:
    return get_db().execute(
        "SELECT * FROM sessions WHERE status = 'active' "
        "ORDER BY updated_at DESC LIMIT 1"
    ).fetchone()


def validate_selected(value: object, option_count: int) -> int:
    try:
        selected = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("请选择一个答案") from error
    if selected < 0 or selected >= option_count:
        raise ValueError("所选答案不存在")
    return selected


def grade_and_record(
    session_id: str,
    question_index: int,
    question: dict,
    selected: int,
    stamp: str,
) -> dict:
    db = get_db()
    feedback = feedback_for(question, selected, stamp)
    record_wrong(question, selected)
    focus_id = question.get("focus_wrong_id")
    if focus_id:
        if feedback["correct"]:
            db.execute(
                """
                UPDATE wrongs SET
                    correct_streak = correct_streak + 1,
                    mastered = CASE
                        WHEN correct_streak + 1 >= 2 THEN 1 ELSE 0
                    END,
                    last_seen = ?
                WHERE id = ?
                """,
                (stamp, focus_id),
            )
        else:
            db.execute(
                "UPDATE wrongs SET correct_streak = 0, mastered = 0, "
                "last_seen = ? WHERE id = ?",
                (stamp, focus_id),
            )
    db.execute(
        """
        INSERT INTO attempts(
            session_id, question_index, kind, selected_index,
            correct_index, is_correct, answered_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            question_index,
            question["kind"],
            selected,
            question["correct_index"],
            int(feedback["correct"]),
            stamp,
        ),
    )
    return feedback


def seed_meta() -> dict:
    db = get_db()
    pinyin_count = db.execute(
        "SELECT COUNT(*) FROM pinyin_words WHERE active = 1"
    ).fetchone()[0]
    glyph_count = db.execute(
        "SELECT COUNT(*) FROM glyph_words WHERE active = 1"
    ).fetchone()[0]
    pinyin_chars = db.execute(
        "SELECT COUNT(DISTINCT char) FROM pinyin_words WHERE active = 1"
    ).fetchone()[0]
    glyph_groups = db.execute(
        "SELECT COUNT(DISTINCT group_no) FROM glyph_words WHERE active = 1"
    ).fetchone()[0]
    wrong_pinyin = db.execute(
        "SELECT COUNT(*) FROM wrongs WHERE kind = 'pinyin' AND mastered = 0"
    ).fetchone()[0]
    wrong_glyph = db.execute(
        "SELECT COUNT(*) FROM wrongs WHERE kind = 'glyph' AND mastered = 0"
    ).fetchone()[0]
    max_pinyin_week = db.execute(
        "SELECT COALESCE(MAX(week), 0) FROM pinyin_words WHERE active = 1"
    ).fetchone()[0]
    max_glyph_week = db.execute(
        "SELECT COALESCE(MAX(week), 0) FROM glyph_words WHERE active = 1"
    ).fetchone()[0]
    latest = active_session()
    return {
        "counts": {
            "pinyin_words": pinyin_count,
            "glyph_words": glyph_count,
            "pinyin_chars": pinyin_chars,
            "glyph_groups": glyph_groups,
            "wrong_pinyin": wrong_pinyin,
            "wrong_glyph": wrong_glyph,
        },
        "weeks": max(max_pinyin_week, max_glyph_week),
        "pinyin_weeks": max_pinyin_week,
        "glyph_weeks": max_glyph_week,
        "active_session": latest["id"] if latest else None,
    }


def lan_addresses(port: int) -> list[str]:
    addresses: list[str] = []
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        addresses.append(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        addresses.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    unique = list(
        dict.fromkeys(
            address
            for address in addresses
            if address
            and ipaddress.ip_address(address).is_private
            and not address.startswith(("127.", "169.254."))
        )
    )
    return unique


def register_routes(app: Flask) -> None:
    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/meta")
    def meta():
        return jsonify(seed_meta())

    @app.get("/api/mobile-access")
    def mobile_access():
        port = int(os.environ.get("PORT", "5050"))
        addresses = lan_addresses(port)
        return jsonify(
            {
                "url": f"http://{addresses[0]}:{port}" if addresses else "",
                "addresses": [
                    f"http://{address}:{port}" for address in addresses
                ],
                "desktop_url": f"http://127.0.0.1:{port}",
                "port": port,
            }
        )

    @app.get("/offline-apk")
    def download_offline_apk():
        apk_path = BASE_DIR / "zixin-offline.apk"
        if not apk_path.exists():
            return jsonify({"error": "离线安装包尚未生成"}), 404
        response = send_file(
            apk_path,
            mimetype="application/vnd.android.package-archive",
            as_attachment=True,
            download_name="zixin-offline.apk",
            conditional=True,
        )
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return response

    @app.get("/api/session/current")
    def current_session():
        row = active_session()
        return jsonify({"session": session_payload(row) if row else None})

    @app.get("/api/session/<session_id>")
    def get_session(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        return jsonify({"session": session_payload(row)})

    @app.post("/api/session")
    def start_session():
        payload = json_body()
        mode = str(payload.get("mode", ""))
        if mode not in MODES:
            return jsonify({"error": "未知练习模式"}), 400
        count = int_field(payload, "count", 10, 1, MAX_QUESTION_COUNT)
        words_per_option = int_field(payload, "words_per_option", 2, 2, 4)
        weeks = parse_weeks(payload.get("weeks"))
        force = bool(payload.get("force", False))
        delivery = str(payload.get("delivery", "practice"))
        if delivery not in {"practice", "exam"}:
            return jsonify({"error": "未知作答方式"}), 400

        existing = active_session()
        if existing and not force:
            return (
                jsonify(
                    {
                        "error": "有一份练习尚未完成",
                        "code": "active_session",
                        "session": session_payload(existing),
                    }
                ),
                409,
            )

        questions, adjustment = build_session_questions(
            mode, count, words_per_option, weeks
        )
        config = {
            "requested_count": count,
            "actual_count": len(questions),
            "words_per_option": words_per_option,
            "weeks": weeks,
            "adjustment": adjustment,
            "delivery": delivery,
        }
        stamp = now_iso()
        session_id = uuid.uuid4().hex
        db = get_db()
        with db:
            db.execute(
                "UPDATE sessions SET status = 'canceled', updated_at = ? "
                "WHERE status = 'active'",
                (stamp,),
            )
            db.execute(
                """
                INSERT INTO sessions(
                    id, mode, config_json, questions_json, current_index,
                    selections_json, answers_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 0, '{}', '{}', 'active', ?, ?)
                """,
                (
                    session_id,
                    mode,
                    json.dumps(config, ensure_ascii=False),
                    json.dumps(questions, ensure_ascii=False),
                    stamp,
                    stamp,
                ),
            )
        row = load_session(session_id)
        return jsonify({"session": session_payload(row)}), 201

    @app.post("/api/session/<session_id>/position")
    def set_question_position(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        if row["status"] != "active":
            return jsonify({"error": "这次练习已经结束或取消"}), 409
        questions = json.loads(row["questions_json"])
        try:
            question_index = int(json_body().get("index", 0))
        except (TypeError, ValueError):
            return jsonify({"error": "题号不正确"}), 400
        if question_index < 0 or question_index >= len(questions):
            return jsonify({"error": "题号超出范围"}), 400
        with get_db() as db:
            db.execute(
                "UPDATE sessions SET current_index = ?, updated_at = ? WHERE id = ?",
                (question_index, now_iso(), session_id),
            )
        return jsonify({"session": session_payload(load_session(session_id))})

    @app.post("/api/session/<session_id>/select")
    def select_answer(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        if row["status"] != "active":
            return jsonify({"error": "这次练习已经结束或取消"}), 409
        payload = json_body()
        questions = json.loads(row["questions_json"])
        answers = json.loads(row["answers_json"])
        try:
            question_index = int(payload.get("index", row["current_index"]))
        except (TypeError, ValueError):
            return jsonify({"error": "题号不正确"}), 400
        if question_index < 0 or question_index >= len(questions):
            return jsonify({"error": "题号超出范围"}), 400
        if str(question_index) in answers:
            return jsonify({"session": session_payload(row)})
        question = questions[question_index]
        selected = validate_selected(
            payload.get("selected"), len(question["options"])
        )
        selections = json.loads(row["selections_json"] or "{}")
        selections[str(question_index)] = selected
        with get_db() as db:
            db.execute(
                "UPDATE sessions SET selections_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(selections, ensure_ascii=False), now_iso(), session_id),
            )
        return jsonify({"session": session_payload(load_session(session_id))})

    @app.post("/api/session/<session_id>/check")
    def check_answer(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        if row["status"] != "active":
            return jsonify({"error": "这次练习已经结束或取消"}), 409
        payload = json_body()
        questions = json.loads(row["questions_json"])
        answers = json.loads(row["answers_json"])
        selections = json.loads(row["selections_json"] or "{}")
        try:
            question_index = int(payload.get("index", row["current_index"]))
        except (TypeError, ValueError):
            return jsonify({"error": "题号不正确"}), 400
        if question_index < 0 or question_index >= len(questions):
            return jsonify({"error": "题号超出范围"}), 400
        if str(question_index) in answers:
            return jsonify(
                {
                    "session": session_payload(row),
                    "feedback": answers[str(question_index)],
                }
            )
        question = questions[question_index]
        selected = validate_selected(
            payload.get("selected"), len(question["options"])
        )
        stamp = now_iso()
        selections[str(question_index)] = selected
        with get_db() as db:
            feedback = grade_and_record(
                session_id, question_index, question, selected, stamp
            )
            answers[str(question_index)] = feedback
            db.execute(
                "UPDATE sessions SET selections_json = ?, answers_json = ?, "
                "updated_at = ? WHERE id = ?",
                (
                    json.dumps(selections, ensure_ascii=False),
                    json.dumps(answers, ensure_ascii=False),
                    stamp,
                    session_id,
                ),
            )
        return jsonify(
            {
                "session": session_payload(load_session(session_id)),
                "feedback": feedback,
            }
        )

    @app.post("/api/session/<session_id>/submit")
    def submit_session(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        if row["status"] != "active":
            return jsonify({"error": "这次练习已经结束或取消"}), 409
        payload = json_body()
        incoming = payload.get("selections", {})
        if not isinstance(incoming, dict):
            return jsonify({"error": "答案格式不正确"}), 400
        questions = json.loads(row["questions_json"])
        answers = json.loads(row["answers_json"])
        selections = json.loads(row["selections_json"] or "{}")
        stamp = now_iso()
        with get_db() as db:
            for key, value in incoming.items():
                try:
                    index = int(key)
                except (TypeError, ValueError):
                    continue
                if index < 0 or index >= len(questions):
                    continue
                selected = validate_selected(
                    value, len(questions[index]["options"])
                )
                selections[str(index)] = selected
            for index, question in enumerate(questions):
                if str(index) in answers:
                    continue
                if str(index) not in selections:
                    continue
                selected = int(selections[str(index)])
                answers[str(index)] = grade_and_record(
                    session_id, index, question, selected, stamp
                )
            db.execute(
                "UPDATE sessions SET selections_json = ?, answers_json = ?, "
                "status = 'completed', updated_at = ? WHERE id = ?",
                (
                    json.dumps(selections, ensure_ascii=False),
                    json.dumps(answers, ensure_ascii=False),
                    stamp,
                    session_id,
                ),
            )
        return jsonify({"session": session_payload(load_session(session_id))})

    @app.post("/api/session/<session_id>/answer")
    def answer_session(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        if row["status"] != "active":
            return jsonify({"error": "这次练习已经结束或取消"}), 409
        questions = json.loads(row["questions_json"])
        answers = json.loads(row["answers_json"])
        current_index = int(row["current_index"])
        if current_index >= len(questions):
            return jsonify({"error": "已经到达最后一题"}), 409
        if str(current_index) in answers:
            return jsonify(
                {
                    "session": session_payload(row),
                    "feedback": answers[str(current_index)],
                }
            )

        question = questions[current_index]
        selected = validate_selected(
            json_body().get("selected"), len(question["options"])
        )
        stamp = now_iso()
        selections = json.loads(row["selections_json"] or "{}")
        selections[str(current_index)] = selected
        feedback = grade_and_record(
            session_id, current_index, question, selected, stamp
        )
        answers[str(current_index)] = feedback
        with get_db() as db:
            db.execute(
                "UPDATE sessions SET selections_json = ?, answers_json = ?, "
                "updated_at = ? WHERE id = ?",
                (
                    json.dumps(selections, ensure_ascii=False),
                    json.dumps(answers, ensure_ascii=False),
                    stamp,
                    session_id,
                ),
            )
        updated = load_session(session_id)
        return jsonify(
            {"session": session_payload(updated), "feedback": feedback}
        )

    @app.post("/api/session/<session_id>/next")
    def next_question(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        if row["status"] != "active":
            return jsonify({"error": "这次练习已经结束"}), 409
        questions = json.loads(row["questions_json"])
        answers = json.loads(row["answers_json"])
        current_index = int(row["current_index"])
        if str(current_index) not in answers:
            return jsonify({"error": "请先提交本题答案"}), 409
        stamp = now_iso()
        with get_db() as db:
            if current_index + 1 >= len(questions):
                db.execute(
                    "UPDATE sessions SET status = 'completed', "
                    "current_index = ?, updated_at = ? WHERE id = ?",
                    (len(questions), stamp, session_id),
                )
            else:
                db.execute(
                    "UPDATE sessions SET current_index = ?, updated_at = ? "
                    "WHERE id = ?",
                    (current_index + 1, stamp, session_id),
                )
        updated = load_session(session_id)
        return jsonify({"session": session_payload(updated)})

    @app.delete("/api/session/<session_id>")
    def cancel_session(session_id: str):
        row = load_session(session_id)
        if not row:
            return jsonify({"error": "找不到这次练习"}), 404
        with get_db() as db:
            db.execute(
                "UPDATE sessions SET status = 'canceled', updated_at = ? "
                "WHERE id = ? AND status = 'active'",
                (now_iso(), session_id),
            )
        return jsonify({"ok": True})

    @app.get("/api/wrongs")
    def list_wrongs():
        kind = request.args.get("kind", "pinyin")
        if kind not in {"pinyin", "glyph"}:
            return jsonify({"error": "未知错题类型"}), 400
        status = request.args.get("status", "active")
        where = "kind = ?"
        params: list[object] = [kind]
        if status != "all":
            where += " AND mastered = 0"
        rows = get_db().execute(
            "SELECT id, kind, source_text, wrong_text, correct_text, note, meta_json, "
            "week, wrong_count, correct_streak, mastered, last_seen "
            f"FROM wrongs WHERE {where} "
            "ORDER BY wrong_count DESC, last_seen DESC",
            params,
        ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            meta = json.loads(item.pop("meta_json"))
            item["word"] = meta.get("word", "")
            item["target"] = meta.get("char", meta.get("correct_target", ""))
            items.append(item)
        return jsonify({"items": items})

    @app.patch("/api/wrongs/<int:wrong_id>")
    def update_wrong(wrong_id: int):
        payload = json_body()
        if "mastered" not in payload:
            return jsonify({"error": "没有需要更新的内容"}), 400
        mastered = bool_int(payload["mastered"])
        with get_db() as db:
            cursor = db.execute(
                "UPDATE wrongs SET mastered = ?, correct_streak = ? WHERE id = ?",
                (mastered, 2 if mastered else 0, wrong_id),
            )
        if cursor.rowcount == 0:
            return jsonify({"error": "找不到这条错题"}), 404
        return jsonify({"ok": True})

    @app.delete("/api/wrongs/<int:wrong_id>")
    def delete_wrong(wrong_id: int):
        with get_db() as db:
            cursor = db.execute("DELETE FROM wrongs WHERE id = ?", (wrong_id,))
        if cursor.rowcount == 0:
            return jsonify({"error": "找不到这条错题"}), 404
        return jsonify({"ok": True})

    @app.get("/api/bank")
    def list_bank():
        kind = request.args.get("kind", "pinyin")
        if kind not in {"pinyin", "glyph"}:
            return jsonify({"error": "未知词库类型"}), 400
        search = request.args.get("q", "").strip()
        week = request.args.get("week", "").strip()
        status = request.args.get("status", "all")
        try:
            page = max(1, int(request.args.get("page", "1")))
        except ValueError:
            page = 1
        table = "pinyin_words" if kind == "pinyin" else "glyph_words"
        clauses = ["1 = 1"]
        params: list[object] = []
        if search:
            if kind == "pinyin":
                clauses.append("(word LIKE ? OR char LIKE ? OR reading LIKE ?)")
            else:
                clauses.append("(word LIKE ? OR target LIKE ? OR group_chars LIKE ?)")
            wildcard = f"%{search}%"
            params.extend([wildcard, wildcard, wildcard])
        if week:
            clauses.append("week = ?")
            params.append(int(week))
        if status != "all":
            clauses.append("active = ?")
            params.append(1 if status == "active" else 0)
        where = " AND ".join(clauses)
        db = get_db()
        total = db.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {where}", params
        ).fetchone()[0]
        rows = db.execute(
            f"SELECT * FROM {table} WHERE {where} "
            f"ORDER BY week, id LIMIT ? OFFSET ?",
            [*params, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        ).fetchall()
        return jsonify(
            {
                "kind": kind,
                "items": [dict(row) for row in rows],
                "total": total,
                "page": page,
                "pages": max(1, math.ceil(total / PAGE_SIZE)),
            }
        )

    @app.post("/api/bank")
    def add_bank_item():
        payload = json_body()
        kind = payload.get("kind")
        if kind not in {"pinyin", "glyph"}:
            return jsonify({"error": "未知词库类型"}), 400
        db = get_db()
        record_id = insert_bank_item(db, kind, payload)
        return jsonify({"id": record_id}), 201

    @app.put("/api/bank/<kind>/<int:item_id>")
    def update_bank_item(kind: str, item_id: int):
        if kind not in {"pinyin", "glyph"}:
            return jsonify({"error": "未知词库类型"}), 400
        payload = json_body()
        db = get_db()
        update_bank_record(db, kind, item_id, payload)
        return jsonify({"ok": True})

    @app.patch("/api/bank/<kind>/<int:item_id>")
    def toggle_bank_item(kind: str, item_id: int):
        if kind not in {"pinyin", "glyph"}:
            return jsonify({"error": "未知词库类型"}), 400
        payload = json_body()
        if "active" not in payload:
            return jsonify({"error": "没有需要更新的内容"}), 400
        table = "pinyin_words" if kind == "pinyin" else "glyph_words"
        with get_db() as db:
            cursor = db.execute(
                f"UPDATE {table} SET active = ? WHERE id = ?",
                (bool_int(payload["active"]), item_id),
            )
        if cursor.rowcount == 0:
            return jsonify({"error": "找不到词条"}), 404
        return jsonify({"ok": True})

    @app.delete("/api/bank/<kind>/<int:item_id>")
    def delete_bank_item(kind: str, item_id: int):
        if kind not in {"pinyin", "glyph"}:
            return jsonify({"error": "未知词库类型"}), 400
        table = "pinyin_words" if kind == "pinyin" else "glyph_words"
        with get_db() as db:
            cursor = db.execute(f"DELETE FROM {table} WHERE id = ?", (item_id,))
        if cursor.rowcount == 0:
            return jsonify({"error": "找不到词条"}), 404
        return jsonify({"ok": True})


def validate_bank_payload(kind: str, payload: dict) -> dict:
    word, prefix_note = clean_word(payload.get("word", ""))
    note = str(payload.get("note", "")).strip()
    if prefix_note:
        note = "；".join(value for value in (prefix_note, note) if value)
    week = int_field(payload, "week", 1, 1, 99)
    if not word or len(word) > 30:
        raise ValueError("词语不能为空，且不能超过 30 个字符")
    if kind == "pinyin":
        char = str(payload.get("char", "")).strip()
        reading = str(payload.get("reading", "")).strip()
        if len(char) != 1 or char not in word:
            raise ValueError("目标字必须是词语中的一个字")
        if not reading or len(reading) > 30:
            raise ValueError("请填写正确的目标字读音")
        return {
            "word": word,
            "char": char,
            "reading": reading,
            "note": note,
            "week": week,
        }

    target = str(payload.get("target", "")).strip()
    group_values = re.split(r"[,，\s]+", str(payload.get("group_chars", "")))
    group_chars = list(dict.fromkeys(value for value in group_values if value))
    if len(target) != 1 or target not in word:
        raise ValueError("目标字必须是词语中的一个字")
    if target not in group_chars:
        group_chars.append(target)
    if len(group_chars) < 2:
        raise ValueError("形近字组至少需要两个字，才能生成错误选项")
    return {
        "word": word,
        "target": target,
        "group_chars": ",".join(group_chars),
        "note": note,
        "week": week,
    }


def insert_bank_item(db: sqlite3.Connection, kind: str, payload: dict) -> int:
    values = validate_bank_payload(kind, payload)
    if kind == "pinyin":
        max_no = db.execute(
            "SELECT COALESCE(MAX(source_no), 0) FROM pinyin_words"
        ).fetchone()[0]
        cursor = db.execute(
            """
            INSERT INTO pinyin_words(
                source_no, letter, char, reading, word, note, week,
                custom, active, source
            ) VALUES (?, '自建', ?, ?, ?, ?, ?, 1, 1, '我的词条')
            """,
            (
                max_no + 1,
                values["char"],
                values["reading"],
                values["word"],
                values["note"],
                values["week"],
            ),
        )
    else:
        max_no = db.execute(
            "SELECT COALESCE(MAX(group_no), 0) FROM glyph_words"
        ).fetchone()[0]
        cursor = db.execute(
            """
            INSERT INTO glyph_words(
                group_no, group_chars, word, target, pinyin, note, week,
                custom, active, source
            ) VALUES (?, ?, ?, ?, '', ?, ?, 1, 1, '我的词条')
            """,
            (
                max_no + 1,
                values["group_chars"],
                values["word"],
                values["target"],
                values["note"],
                values["week"],
            ),
        )
    db.commit()
    return int(cursor.lastrowid)


def update_bank_record(
    db: sqlite3.Connection, kind: str, item_id: int, payload: dict
) -> None:
    values = validate_bank_payload(kind, payload)
    if kind == "pinyin":
        cursor = db.execute(
            """
            UPDATE pinyin_words SET
                char = ?, reading = ?, word = ?, note = ?, week = ?
            WHERE id = ?
            """,
            (
                values["char"],
                values["reading"],
                values["word"],
                values["note"],
                values["week"],
                item_id,
            ),
        )
    else:
        cursor = db.execute(
            """
            UPDATE glyph_words SET
                group_chars = ?, word = ?, target = ?, note = ?, week = ?
            WHERE id = ?
            """,
            (
                values["group_chars"],
                values["word"],
                values["target"],
                values["note"],
                values["week"],
                item_id,
            ),
        )
    if cursor.rowcount == 0:
        raise LookupError("找不到词条")
    db.commit()


def install_error_handlers(app: Flask) -> None:
    @app.errorhandler(ValueError)
    def value_error(error: ValueError):
        return jsonify({"error": str(error)}), 400

    @app.errorhandler(LookupError)
    def lookup_error(error: LookupError):
        return jsonify({"error": str(error)}), 422


if __name__ == "__main__":
    app = create_app()
    port = int(os.environ.get("PORT", "5050"))
    if os.environ.get("ZIXIN_NO_BROWSER") != "1":
        Timer(0.8, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    app.run(host="0.0.0.0", port=port, debug=False)
