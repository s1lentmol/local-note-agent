TELEGRAM_TEXT_LIMIT = 4096


def telegram_text_chunks(text, limit=TELEGRAM_TEXT_LIMIT):
    """Split text by Telegram's UTF-16 code unit limit without losing characters."""
    chunks, current, units = [], [], 0
    for character in text:
        size = 2 if ord(character) > 0xFFFF else 1
        if current and units + size > limit:
            chunks.append("".join(current))
            current, units = [], 0
        current.append(character)
        units += size
    chunks.append("".join(current))
    return chunks
