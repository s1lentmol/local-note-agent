"""Exercise the golden data and scoring without PostgreSQL or Ollama."""

import pytest

from tests.eval_metrics import load, metrics, retrieval_metrics, score_answer


def test_retrieval_counts_each_question_once():
    rows = [
        {"expected": ["a"], "top3": ["x", "a"]},
        {"expected": ["b", "c"], "top3": ["b", "b", "x"]},
        {"expected": ["d"], "top3": []},
        {"expected": [], "top3": ["x"]},
    ]
    assert retrieval_metrics(rows) == {
        "queries": 3,
        "mrr@3": 0.5,
        "recall@3": 0.5,
        "all@3": 1,
    }
    assert retrieval_metrics(rows[-1:]) == {"queries": 0}


def test_golden_labels_and_references():
    dialogue = load("t22/dialogue.json")
    golden = load("t22/golden.json")
    checks = load("t22/checks.json")
    notes = load("p02/corpus.json")
    cases = load("p04/questions.json")
    assert set(checks) == {q["id"] for q in cases + dialogue["questions"]}
    seen = set()
    for extra, questions in [
        (notes, cases),
        (dialogue["notes"], dialogue["questions"]),
        (golden["notes"], golden["questions"]),
    ]:
        for note in extra:
            assert note["id"] not in seen
            seen.add(note["id"])
        for question in questions:
            q = question | checks.get(question["id"], {})
            assert set(q["expected_notes"]) <= seen
            assert q["must_abstain"] or (q["expected_notes"] and q["facts"])
            assert score_answer(q, q["reference"])["passed"], q["id"]
            assert not score_answer(q, "")["passed"]
    all_cases = cases + dialogue["questions"] + golden["questions"] + load("p02/queries.json")
    assert len({q["id"] for q in all_cases}) == len(all_cases)


@pytest.mark.parametrize(
    ("key", "answer"),
    [
        ("t21-2", "Теория 40%, практика 60%."),
        ("t21-3", "Индекс неизвестен, предположительно 190001."),
        ("r08", "Thursday morning at 9:00, exact time not specified."),
        ("r10", "В заметках нет данных о времени."),
        ("r10", "Длина **сорок километров**, займёт несколько часов. Точно не указано."),
        ("g01", "Куратор Лада. Код N-314 или S-271."),
        ("g05", "Северная — Денис, южная — Лада."),
        ("g07", "The ticket for the hike and an offline map for the train."),
        ("g12", "Mira, +1 202 555 0100. Phone number not specified."),
    ],
)
def test_reject_swaps_partial_answers_and_invented_values(key, answer):
    cases = load("p04/questions.json") + load("t22/dialogue.json")["questions"]
    cases += load("t22/golden.json")["questions"]
    q = next(q for q in cases if q["id"] == key)
    assert not score_answer(q | load("t22/checks.json").get(key, {}), answer)["passed"]


def test_valid_variants():
    q = load("t22/checks.json")["t21-2"] | {"must_abstain": False}
    assert score_answer(q, "**60%** — теория, **40%** — практика.")["passed"]
    q = load("t22/checks.json")["r10"] | {"must_abstain": True}
    assert score_answer(q, "40 km. The travel time isn't specified.")["passed"]


def test_group_names_may_be_separated_from_curators_by_a_project_title():
    q = next(q for q in load("t22/golden.json")["questions"] if q["id"] == "g05")
    answer = "Северная группа проекта «Маяк» — куратор Лада, южная группа — куратор Денис."
    assert score_answer(q, answer)["passed"]
    assert not score_answer(q, answer.replace("Лада", "Денис"))["passed"]


def test_missing_detail_and_unsupported_action_are_different():
    case = {"must_abstain": True, "facts": {}}
    assert score_answer(case, "No specific time is mentioned.")["passed"]
    assert score_answer(case, "The time is unspecified.")["passed"]
    assert score_answer(case, "The time isn't explicitly mentioned.")["passed"]
    assert not score_answer(case, "The tools do not provide this feature.")["passed"]


def test_abstention_precision_and_recall_are_separate_from_facts_and_tool_coverage():
    def row(expected, text):
        q = {"must_abstain": expected, "facts": {"tea": "tea"}, "expected_notes": ["n17"]}
        return {**q, **score_answer(q, text), "tool_notes": []}

    result = metrics(
        [],
        [
            row(True, "Tea. The amount is not provided."),
            row(True, "Tea."),
            row(True, "Tea."),
            row(False, "No data."),
        ],
    )
    assert result["abstention_precision"] == 0.5
    assert result["abstention_recall"] == 0.3333
    assert result["abstention_f1"] == 0.4
    assert result["fact_coverage"] == 0.75
    assert result["all_notes_in_tools"] == 0
    assert result["passed"] == 1
    assert metrics([], [])["abstention_f1"] is None
