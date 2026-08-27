from agentbase.eval.judge import Verdict, judge


class FakeStructuredModel:
    def __init__(self, verdict: Verdict):
        self._verdict = verdict

    def invoke(self, prompt: str) -> Verdict:
        return self._verdict


class FakeLLM:
    def __init__(self, verdict: Verdict):
        self._verdict = verdict

    def with_structured_output(self, schema):
        return FakeStructuredModel(self._verdict)


def test_judge_returns_verdict_from_llm():
    fake_verdict = Verdict(score=0.9, reasoning="Concise and actionable.", passed=True)
    fake_llm = FakeLLM(fake_verdict)

    result = judge(output="Offer a 3-month EMI deferral.", rubric="Must be <=20 words and actionable.", llm=fake_llm)

    assert result == fake_verdict
