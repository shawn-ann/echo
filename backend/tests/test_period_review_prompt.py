import json
from datetime import date

from app.prompts.review_prompt import (
    build_period_merge_messages,
    build_period_review_messages,
)
from app.services.llm_client import _default_responder


def _parse_data(user_content: str) -> dict:
    return json.loads(
        user_content.split("---BEGIN DATA---", 1)[1].split("---END DATA---", 1)[0]
    )


def test_period_review_messages_and_mock():
    corrections = [
        {
            "correction_id": "11111111-1111-1111-1111-111111111111",
            "source": "Yesterday I go to school.",
            "errors": [
                {
                    "severity": "Major",
                    "type": "时态错误",
                    "fragment": "go",
                    "fix": "went",
                    "reason": "过去时间用过去式",
                }
            ],
        },
        {
            "source": "Yesterday I go home.",
            "errors": [
                {
                    "severity": "Major",
                    "type": "时态错误",
                    "fragment": "go",
                    "fix": "went",
                    "reason": "过去时间用过去式",
                }
            ],
        },
        {
            "source": "I have a apple.",
            "errors": [
                {
                    "severity": "Minor",
                    "type": "冠词错误",
                    "fragment": "a apple",
                    "fix": "an apple",
                    "reason": "元音音素前用 an",
                }
            ],
        },
    ]
    messages = build_period_review_messages(
        "week", date(2026, 12, 28), date(2027, 1, 3), corrections
    )
    system = messages[0]["content"]
    user = messages[1]["content"]
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert "TASK: PERIOD_REVIEW" in system
    assert "---BEGIN DATA---" in user
    assert "---END DATA---" in user
    assert "2026-12-28" in user
    assert "2027-01-03" in user

    data = _parse_data(user)
    assert data["period"] == "week"
    assert data["period_start"] == "2026-12-28"
    assert data["period_end"] == "2027-01-03"
    assert data["corrections"] == corrections

    result = json.loads(_default_responder(messages))
    assert result["overview"] == "本周期主要问题是时态和冠词。"
    keys = [issue["pattern_key"] for issue in result["issues"]]
    assert keys == ["mock:时态错误", "mock:冠词错误"]
    for issue in result["issues"]:
        assert issue["title"] == "模拟知识点"
        assert issue["count"] == 1
        assert len(issue["examples"]) == 1
    assert result["issues"][0]["examples"][0] == {
        "source": "Yesterday I go to school.",
        "fragment": "go",
        "fix": "went",
        "correction_id": "11111111-1111-1111-1111-111111111111",
    }
    assert result["suggestions"]


def test_period_merge_messages_and_mock():
    partial_summaries = [
        {
            "overview": "第一部分主要问题是时态。",
            "issues": [
                {
                    "pattern_key": "mock:时态错误",
                    "type": "时态错误",
                    "title": "模拟知识点",
                    "rule": "过去时间用过去式",
                    "count": 2,
                    "advice": "复习规则",
                    "examples": [
                        {"source": "Yesterday I go.", "fragment": "go", "fix": "went"},
                        {"source": "Last week I go.", "fragment": "go", "fix": "went"},
                    ],
                }
            ],
            "suggestions": ["练习过去式"],
        },
        {
            "overview": "第二部分也有时态问题。",
            "issues": [
                {
                    "pattern_key": "mock:时态错误",
                    "type": "时态错误",
                    "title": "模拟知识点",
                    "rule": "过去时间用过去式",
                    "count": 1,
                    "advice": "复习规则",
                    "examples": [
                        {"source": "Yesterday he go.", "fragment": "go", "fix": "went"},
                        {"source": "Yesterday she go.", "fragment": "go", "fix": "went"},
                    ],
                }
            ],
            "suggestions": ["练习过去式"],
        },
    ]
    messages = build_period_merge_messages(
        "month", date(2026, 12, 1), date(2026, 12, 31), partial_summaries
    )
    system = messages[0]["content"]
    user = messages[1]["content"]
    assert "TASK: PERIOD_REVIEW_MERGE" in system
    assert "---BEGIN DATA---" in user
    assert "---END DATA---" in user
    assert "2026-12-01" in user
    assert "2026-12-31" in user

    data = _parse_data(user)
    assert data["period"] == "month"
    assert data["partial_summaries"] == partial_summaries

    result = json.loads(_default_responder(messages))
    assert result["overview"]
    assert len(result["issues"]) == 1
    merged = result["issues"][0]
    assert merged["pattern_key"] == "mock:时态错误"
    assert merged["count"] == 3
    assert len(merged["examples"]) == 3
    assert result["suggestions"] == ["练习过去式"]


def test_period_merge_mock_never_emits_zero_count():
    partial_summaries = [
        {
            "overview": "无问题。",
            "issues": [
                {
                    "pattern_key": "mock:时态错误",
                    "type": "时态错误",
                    "title": "模拟知识点",
                    "rule": "规则",
                    "count": 0,
                    "advice": "建议",
                    "examples": [],
                }
            ],
            "suggestions": [],
        },
        {
            "overview": "无问题。",
            "issues": [
                {
                    "pattern_key": "mock:时态错误",
                    "type": "时态错误",
                    "title": "模拟知识点",
                    "rule": "规则",
                    "count": 0,
                    "advice": "建议",
                    "examples": [],
                }
            ],
            "suggestions": [],
        },
    ]
    messages = build_period_merge_messages(
        "week", date(2026, 12, 28), date(2027, 1, 3), partial_summaries
    )
    result = json.loads(_default_responder(messages))
    assert result["issues"][0]["count"] == 1
