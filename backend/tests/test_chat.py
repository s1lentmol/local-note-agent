import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api_app import create_app
from app.chat_settings import ChatSettings
from app.config import Settings
from app.dto import SearchItem, SearchResponse
from app.model_clients.contracts import Message, ModelClientError
from app.model_clients.testing import FakeTextGenerator
from app.services.chat import NO_EVIDENCE, TOOL_BYTES, ChatService, byte_size
from tests.chat_fixtures import answer, tools


def test_invalid_arguments_and_unavailable_tool_are_paired_results():
    search = Mock()
    notes = Mock()
    generator = FakeTextGenerator(
        [
            tools(
                ("search_notes", {"query": 1}),
                ("search_notes", {"query": "wrong scope", "collection_id": str(uuid4())}),
                ("get_note", {"note_id": "x"}),
                ("save_note", {}),
            ),
            answer("Я успешно сохранил заметку."),
        ]
    )
    chat = ChatService(None, notes, search, generator)
    turn = chat._generate(Message(role="user", content="Сохрани"), [], None)

    assert [m.role for m in turn] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "tool",
        "tool",
        "assistant",
    ]
    assert [m.tool_call_id for m in turn[2:-1]] == [call.id for call in turn[1].tool_calls]
    assert [json.loads(m.content)["error"] for m in turn[2:-1]] == [
        "invalid_arguments",
        "invalid_arguments",
        "invalid_arguments",
        "invalid_arguments",
    ]
    assert "Операция не выполнена" in turn[-1].content
    assert turn[-1].content != NO_EVIDENCE
    search.search.assert_not_called()
    notes.get.assert_not_called()


def test_final_step_has_no_tools_and_over_budget_batch_is_not_executed():
    search = Mock()
    generator = FakeTextGenerator(
        [
            tools(("search_notes", {"query": "a"}), ("search_notes", {"query": "b"})),
            tools(("search_notes", {"query": "c"})),
        ]
    )
    chat = ChatService(None, Mock(), search, generator, ChatSettings(max_steps=2, max_tool_calls=1))
    with pytest.raises(ModelClientError, match="invalid_chat_tool_call"):
        chat._generate(Message(role="user", content="Вопрос"), [], None)
    assert len(generator.requests) == 2
    assert generator.requests[1][1] == ()
    search.search.assert_not_called()


def test_call_budget_counts_invalid_calls():
    generator = FakeTextGenerator([tools(("search_notes", {"query": ""})), answer()])
    chat = ChatService(None, Mock(), Mock(), generator, ChatSettings(max_tool_calls=1))
    chat._generate(Message(role="user", content="Вопрос"), [], None)
    assert generator.requests[1][1] == ()


def test_context_drops_complete_turn_and_clips_utf8_and_json():
    note_id = uuid4()
    generator = FakeTextGenerator(
        [
            tools(("search_notes", {"query": "topic"})),
            tools(("get_note", {"note_id": str(note_id)})),
            answer(),
        ]
    )
    search, notes = Mock(), Mock()
    search.search.return_value = SearchResponse(
        items=[SearchItem(note_id=note_id, title="Title", preview="Превью" * 150, score=1)]
    )
    text = 'Экранирование "\\\\" и юникод. ' * 1000
    notes.get.return_value = Mock(id=note_id, title="Title", extracted_text=text)
    settings = ChatSettings(context_tokens=8000, tool_result_bytes=330)
    chat = ChatService(None, notes, search, generator, settings)
    history = [[Message(role="user", content="Я" * 1600), Message(role="assistant", content="Да")]]
    turn = chat._generate(Message(role="user", content="Вопрос"), history, None)
    clipped_preview = json.loads(turn[2].content)["notes"][0]["preview"]
    assert json.loads(turn[2].content)["preview_only"] is True
    assert 0 < len(clipped_preview) < 900
    result = turn[-2].content
    returned = json.loads(result)["text"]
    assert 0 < len(returned) < len(text)
    assert text.startswith(returned)
    assert returned.endswith(".")
    assert json.loads(result)["truncated"] is True
    assert len(result.encode()) <= settings.tool_result_bytes
    for messages, available_tools in generator.requests:
        assert not any(m.content == "Да" for m in messages)
        assert (
            sum(map(byte_size, messages)) + (TOOL_BYTES if available_tools else 0)
            <= chat.input_budget
        )


def test_oversize_answer_fails_instead_of_publishing_partial_text():
    generator = FakeTextGenerator([answer("Я" * 65)])
    chat = ChatService(None, Mock(), Mock(), generator, ChatSettings(max_response_bytes=128))
    with pytest.raises(ModelClientError, match="invalid_chat_answer"):
        chat._generate(Message(role="user", content="Вопрос"), [], None)


def test_chat_route_without_database():
    with TestClient(create_app(Settings())) as client:
        url = "/api/v1/chat/messages"
        response = client.post(url, json={"message": "Вопрос"})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "database_unavailable"


@pytest.mark.parametrize(
    ("question", "initial"),
    [("Когда старт?", "Уточните событие."), ("Уточни дату старта.", "Нет данных.")],
)
def test_fallback_search_runs_once(question, initial):
    generator = FakeTextGenerator([answer(initial), answer("Нет данных.")])
    search = Mock()
    search.search.return_value = SearchResponse(items=[])
    chat = ChatService(None, Mock(), search, generator)

    turn = chat._generate(Message(role="user", content=question), [], None)

    search.search.assert_called_once()
    assert len(generator.requests) == 2
    assert [m.role for m in turn] == ["user", "assistant", "tool", "assistant"]
    assert turn[-1].content == NO_EVIDENCE


def test_factual_fallback_respects_final_step():
    generator = FakeTextGenerator([answer("Уточните событие.")])
    search = Mock()
    chat = ChatService(None, Mock(), search, generator, ChatSettings(max_steps=1))
    chat._generate(Message(role="user", content="Когда старт?"), [], None)
    search.search.assert_not_called()


from app.services.chat import requested_actions  # noqa: E402


def test_collection_add_intent_requires_collection_context():
    assert (
        requested_actions(
            "Дай скрипт на питоне, чтобы сгенерировать ics файл "
            "и добавить события в свой календарь."
        )
        == set()
    )
    assert requested_actions("Дай скрипт для ICS. Потом добавить в календарь напоминание.") == set()
    assert requested_actions("Добавь заметку в подборку") == {"add_to_collection"}
    # Sentence continuation after "и" still recognises the collection action.
    assert requested_actions("Найди заметку, и добавить её в подборку") == {"add_to_collection"}
    assert requested_actions("Please add this note to the collection") == {"add_to_collection"}
    assert requested_actions("Измени заметку о защите диплома") == {"update_note"}


def test_generated_script_request_is_not_a_write_and_strips_asterisks():
    generator = FakeTextGenerator(
        [answer("Вот скрипт:\n**import ics**\nГотово, **не выдуманные** даты.")]
    )
    chat = ChatService(None, Mock(), Mock(), generator)
    turn = chat._generate(
        Message(
            role="user",
            content="Дай скрипт на питоне, чтобы сгенерировать ics файл "
            "и добавить события в свой календарь.",
        ),
        [],
        None,
    )
    assert turn[-1].content == "Вот скрипт:\nimport ics\nГотово, не выдуманные даты."


def test_edit_request_without_search_forces_description_lookup():
    note_id = uuid4()
    generator = FakeTextGenerator(
        [answer("Уточните ID."), answer("Не нашёл такой заметки."), answer("Не нашёл.")]
    )
    search = Mock()
    search.search.return_value = SearchResponse(
        items=[SearchItem(note_id=note_id, title="Защита диплома", preview="Перенесли", score=1)]
    )
    chat = ChatService(None, Mock(), search, generator)
    turn = chat._generate(
        Message(
            role="user",
            content="Измени заметку о защите диплома. Защиту перенесли на 20 июня в 14:00.",
        ),
        [],
        None,
    )
    search.search.assert_called_once()
    assert [m.role for m in turn] == ["user", "assistant", "tool", "assistant"]
    assert json.loads(turn[2].content)["notes"][0]["note_id"] == str(note_id)


def test_edit_with_several_relevant_matches_offers_server_list_without_writing():
    first, second = uuid4(), uuid4()
    generator = FakeTextGenerator(
        [
            tools(("search_notes", {"query": "защита диплома"})),
            answer("Готово, изменил."),
        ]
    )
    search = Mock()
    search.search.return_value = SearchResponse(
        items=[
            SearchItem(note_id=first, title="Защита диплома", preview="20 июня", score=1),
            SearchItem(note_id=second, title="Защита диплома 2", preview="21 июня", score=0.9),
        ]
    )
    chat = ChatService(None, Mock(), search, generator)
    turn = chat._generate(Message(role="user", content="Измени заметку о защите диплома"), [], None)
    # The model answer without an acting tool call is replaced by the exact
    # server-offered choice list; nothing was written.
    assert "Уточните, какую заметку изменить" in turn[-1].content
    assert "Защита диплома" in turn[-1].content
    assert "offered_choices" in json.loads(turn[2].content)
    assert len(json.loads(turn[2].content)["offered_choices"]) == 2


def test_edit_filters_irrelevant_search_hits_and_keeps_unique_match():
    from app.services.chat import NoteSelection

    relevant, irrelevant = uuid4(), uuid4()
    selection = NoteSelection()
    selection.observe(
        {
            "notes": [
                {"note_id": str(relevant), "title": "Защита диплома", "preview": "20 июня"},
                {"note_id": str(irrelevant), "title": "Поездка в Москву", "preview": "билеты"},
            ]
        },
        current=True,
    )
    selection.filter_choices("Измени заметку о защите диплома. Защиту перенесли.")
    assert selection.choices == [relevant]
    assert selection.permits(relevant) is True
    assert selection.permits(irrelevant) is False


def test_edit_with_only_irrelevant_hits_does_not_write_or_offer_them():
    unrelated = uuid4()
    generator = FakeTextGenerator(
        [
            tools(("search_notes", {"query": "рецепты домашнего хлеба"})),
            answer("Готово, изменил."),
        ]
    )
    search = Mock()
    search.search.return_value = SearchResponse(
        items=[SearchItem(note_id=unrelated, title="Поездка в Москву", preview="билеты", score=1)]
    )
    chat = ChatService(None, Mock(), search, generator)
    turn = chat._generate(
        Message(role="user", content="Измени заметку про рецепты домашнего хлеба"), [], None
    )
    assert "Не нашёл подходящую заметку" in turn[-1].content
    assert "Поездка в Москву" not in turn[-1].content
    assert "offered_choices" not in json.loads(turn[2].content)


def test_empty_offered_choices_in_history_do_not_erase_candidates():
    from app.services.chat import NoteSelection

    note_id = uuid4()
    selection = NoteSelection()
    selection.observe(
        {"notes": [{"note_id": str(note_id), "title": "Защита диплома"}]}, current=True
    )
    selection.observe({"error": "ambiguous_note", "notes": [], "offered_choices": []})
    assert selection.choices == [note_id]


def test_edit_typing_update_without_fresh_search_is_redirected_to_lookup():
    note_id = uuid4()
    history = [
        [
            Message(role="user", content="Расскажи о защите диплома"),
            Message(
                role="tool",
                tool_call_id="call_1",
                content=json.dumps(
                    {
                        "note_id": str(note_id),
                        "title": "Защита диплома",
                        "text": "Защита диплома состоится 20 июня.",
                    }
                ),
            ),
            Message(
                role="tool",
                tool_call_id="call_2",
                content=json.dumps(
                    {
                        "error": "ambiguous_note",
                        "notes": [],
                        "offered_choices": [],
                    }
                ),
            ),
            Message(role="assistant", content="Уточните, какую заметку изменить."),
        ]
    ]
    generator = FakeTextGenerator(
        [
            tools(("update_note", {"note_id": str(note_id), "title": "Нельзя"})),
            answer("Уточните изменение."),
            answer("Уточните изменение ещё раз."),
        ]
    )
    search = Mock()
    search.search.return_value = SearchResponse(
        items=[SearchItem(note_id=note_id, title="Защита диплома", preview="20 июня", score=1)]
    )
    chat = ChatService(None, Mock(), search, generator)
    turn = chat._generate(
        Message(role="user", content="Измени заметку о защите диплома"), history, None
    )
    search.search.assert_called_once()
    tool_calls = [call for message in turn for call in message.tool_calls]
    assert [call.name for call in tool_calls] == ["search_notes"]
    assert "Нельзя" not in turn[-1].content


def test_markdown_emphasis_cleanup_preserves_code_and_literals():
    from app.services.chat import strip_markdown_emphasis

    assert strip_markdown_emphasis("Это **важно** и **понятно**.") == "Это важно и понятно."
    assert (
        strip_markdown_emphasis("```python\nx**2 + y**2\nprint('**bold**')\n```")
        == "```python\nx**2 + y**2\nprint('**bold**')\n```"
    )
    assert strip_markdown_emphasis("Код `x**2` и `**literal**`.") == "Код `x**2` и `**literal**`."
    assert strip_markdown_emphasis("Степень x**2 + y**2 не трогаем.") == (
        "Степень x**2 + y**2 не трогаем."
    )
    assert strip_markdown_emphasis("Одиночные ** звёздочки.") == "Одиночные ** звёздочки."


def test_long_russian_answer_fits_default_response_limit():
    generator = FakeTextGenerator([answer("я" * 2000)])
    chat = ChatService(None, Mock(), Mock(), generator)
    turn = chat._generate(Message(role="user", content="Дай скрипт"), [], None)
    assert len(turn[-1].content.encode()) == 4000


def test_single_search_result_permits_edit_and_multi_does_not():
    from app.services.chat import NoteSelection

    only = uuid4()
    single = NoteSelection()
    single.observe({"notes": [{"note_id": str(only), "title": "Защита диплома"}]}, current=True)
    assert single.permits(only) is True

    left, right = uuid4(), uuid4()
    multiple = NoteSelection()
    multiple.observe(
        {
            "notes": [
                {"note_id": str(left), "title": "Защита диплома"},
                {"note_id": str(right), "title": "Поездка в Москву"},
            ]
        },
        current=True,
    )
    assert multiple.permits(left) is False


def test_edit_unique_match_with_text_reply_gets_one_nudge_and_applies_update():
    note_id = uuid4()
    generator = FakeTextGenerator(
        [
            tools(("search_notes", {"query": "защита диплома"})),
            answer("Уточните, какое изменение внести."),
            answer("Не буду менять."),
        ]
    )
    search = Mock()
    search.search.return_value = SearchResponse(
        items=[SearchItem(note_id=note_id, title="Защита диплома", preview="Перенесли", score=1)]
    )
    chat = ChatService(None, Mock(), search, generator)
    turn = chat._generate(
        Message(role="user", content="Измени заметку о защите диплома. Перенесли на 20 июня."),
        [],
        None,
    )
    # One transient nudge, never stored in the turn; a second text reply ends it.
    assert all("exactly one note" not in (m.content or "") for m in turn)
    assert turn[-1].role == "assistant"
    assert generator.requests[-1][0][-1].role == "user"
    assert "exactly one note" in generator.requests[-1][0][-1].content


def edit_chat(generator):
    note_id = uuid4()
    search = Mock()
    search.search.return_value = SearchResponse(
        items=[SearchItem(note_id=note_id, title="Защита диплома", preview="20 июня", score=1)]
    )
    return ChatService(None, Mock(), search, generator)


EDIT_REQUEST = Message(
    role="user", content="Измени заметку о защите диплома. Защиту перенесли на 20\nиюня в 14:00."
)


def test_edit_already_up_to_date_keeps_model_explanation():
    generator = FakeTextGenerator(
        [
            tools(("search_notes", {"query": "защита диплома"})),
            answer("Уточните."),
            answer("В заметке уже указано 20 июня в 14:00, изменений не нужно."),
        ]
    )
    turn = edit_chat(generator)._generate(EDIT_REQUEST, [], None)
    assert turn[-1].content == "В заметке уже указано 20 июня в 14:00, изменений не нужно."


def test_edit_failed_retry_after_nudge_keeps_first_model_reply():
    generator = FakeTextGenerator(
        [
            tools(("search_notes", {"query": "защита диплома"})),
            answer("В заметке уже указано 20 июня в 14:00."),
        ]
    )
    turn = edit_chat(generator)._generate(EDIT_REQUEST, [], None)
    assert turn[-1].content == "В заметке уже указано 20 июня в 14:00."


def test_unrequested_write_refusal_keeps_model_answer():
    generator = FakeTextGenerator(
        [
            tools(("save_note", {"text": "событие"})),
            answer("Вот скрипт для календаря."),
        ]
    )
    chat = ChatService(None, Mock(), Mock(), generator)
    turn = chat._generate(
        Message(role="user", content="Напиши скрипт на питоне для генерации ics файла."), [], None
    )
    assert turn[-1].content == "Вот скрипт для календаря."
