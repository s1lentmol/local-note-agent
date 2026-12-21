"""Short, atomic service calls plus durable action receipts. No model I/O."""

from contextlib import contextmanager
from difflib import SequenceMatcher

from app.dto import ChatResponse
from app.repositories.chat_actions import ChatActionsRepository


class TransactionDatabase:
    """Let existing application services join the action's SQL transaction."""

    def __init__(self, conn):
        self.conn = conn

    @contextmanager
    def transaction(self):
        with self.conn.transaction():
            yield self.conn

    @contextmanager
    def connection(self):
        yield self.conn


def clip(text, limit=200):
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def text_changes(before, after, context=2, merge=3):
    """Word-level before/after fragments around every edited place."""
    old, new = (before or "").split(), (after or "").split()
    ops = [op for op in SequenceMatcher(None, old, new, autojunk=False).get_opcodes()]
    changed = [op for op in ops if op[0] != "equal"]
    if not changed:
        return []
    groups = [list(changed[0:1])]
    for op in changed[1:]:
        if op[1] - groups[-1][-1][2] <= merge:
            groups[-1].append(op)
        else:
            groups.append([op])
    lines = []
    for group in groups[:4]:
        i1, i2 = group[0][1], group[-1][2]
        j1, j2 = group[0][3], group[-1][4]
        a, b = max(0, i1 - context), min(len(old), i2 + context)
        c, d = max(0, j1 - context), min(len(new), j2 + context)
        lines.append(f"«{clip(' '.join(old[a:b]), 120)}» → «{clip(' '.join(new[c:d]), 120)}»")
    return lines


def update_details(before, after):
    lines = []
    if before["title"] != after["title"]:
        lines.append(f"Название: «{clip(before['title'], 100)}» → «{clip(after['title'], 100)}»")
    old, new = before.get("extracted_text") or "", after.get("extracted_text") or ""
    if old != new:
        lines.extend(text_changes(old, new) or ["Текст: изменены пробелы или переносы строк"])
    return lines


def operation_text(op):
    kind, title, details = op["type"], op.get("title"), op.get("details") or []
    quoted = f"«{title}»" if title else None
    if kind == "save_note":
        head = f"Заметка сохранена: {quoted}" if quoted else "Заметка сохранена"
    elif kind == "update_note":
        head = f"Заметка {quoted} изменена" if quoted else "Заметка изменена"
    elif kind == "create_collection":
        head = f"Подборка создана: {quoted}" if quoted else "Подборка создана"
    else:
        note = f"«{op['note_title']}»" if op.get("note_title") else "Заметка"
        verb = "добавлена в подборку" if kind == "add_to_collection" else "исключена из подборки"
        head = f"{note} {verb} {quoted}" if quoted else f"{note} {verb}"
    if kind == "update_note":
        head += ":" if details else "."
    lines = [head]
    lines.extend(f"• {line}" if kind == "update_note" else line for line in details)
    if kind in {"save_note", "update_note"}:
        lines.append(f"ID: {op['id']}")
    return "\n".join(lines)


def action_report(conversation_id, operations):
    return ChatResponse(
        conversation_id=conversation_id,
        text="\n\n".join(operation_text(op) for op in operations),
        operations=operations,
    )


def receipt(conn, conversation_id, delivery_id):
    row = ChatActionsRepository(conn).delivered(conversation_id, delivery_id)
    if row is None:
        return None
    return (
        ChatResponse.model_validate(row["response"])
        if row["response"]
        else action_report(conversation_id, row["operations"])
    )


def record_response(conn, turn_id, response):
    ChatActionsRepository(conn).finish(turn_id, response)
