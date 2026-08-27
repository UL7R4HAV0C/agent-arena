from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, Field

from agentbase.llm.factory import get_llm


class Verdict(BaseModel):
    score: float = Field(ge=0, le=1)
    reasoning: str
    passed: bool


def judge(output: str, rubric: str, llm: BaseChatModel | None = None) -> Verdict:
    """Grade `output` against `rubric` using an LLM, returning a structured Verdict."""
    model = (llm or get_llm()).with_structured_output(Verdict)
    prompt = (
        f"Rubric:\n{rubric}\n\nOutput to grade:\n{output}\n\n"
        "Score it from 0 to 1, explain your reasoning briefly, and decide pass/fail."
    )
    return model.invoke(prompt)
