"""验证要点来源绑定与拒答输出契约。"""
import httpx
from backend.models import ModelService


def test_claims_render_citations_and_empty_claims_refuse():
    """引用由同一份要点数据渲染，空证据要点不会成为正常回答。"""
    def respond(request):
        """返回具有多个来源或无答案的明确模型响应。"""
        content = '{"claims":[]}' if b'outside' in request.content else '{"claims":[{"citations":[1,3],"text":"有依据的比较结论。"}]}'
        return httpx.Response(200, json={"message": {"content": content}, "eval_count": 10, "prompt_eval_count": 20})

    model = ModelService()
    model.client.close()
    model.client = httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond))
    evidence = [dict(number=1, document_name="资料", page_start=1, text="证据")]
    answer, tokens, _ = model.generate("inside", evidence)
    assert answer.status == "answered" and answer.citations == [1, 3]
    assert answer.answer == "有依据的比较结论。 [1][3]" and tokens == 30
    refused, _, _ = model.generate("outside", evidence)
    assert refused.status == "insufficient" and not refused.citations
    model.close()
