"""知识卡 AI 示范句提示词。"""

KNOWLEDGE_EXAMPLE_PROMPT = """TASK: KNOWLEDGE_EXAMPLE

You write one teaching example for a grammar rule.

Output one JSON object only, no markdown:
{
  "text": "<one natural English sentence that demonstrates the rule>",
  "note": "<one short Chinese sentence explaining how it demonstrates the rule>"
}

Rules:
- The English sentence must be natural and must contain the structure the rule is about.
- The Chinese note explains the connection plainly; do not translate the sentence word by word.
- Keep both under 30 words / 40 Chinese characters.
"""


def build_example_messages(title: str, rule: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": KNOWLEDGE_EXAMPLE_PROMPT},
        {"role": "user", "content": f"规则：{title}\n说明：{rule}"},
    ]
