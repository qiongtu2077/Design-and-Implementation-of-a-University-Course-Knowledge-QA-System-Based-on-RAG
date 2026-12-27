"""API 请求与实验标注格式。"""
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator
from .config import KeepAlive

QuestionType = Literal["single_choice", "multiple_choice", "short_answer", "essay"]


class ModelSettingsInput(BaseModel):
    """教师选择已安装的回答模型和空闲驻留时间。"""
    chat_model: str = Field(min_length=1, max_length=200)
    keep_alive: KeepAlive


class Login(BaseModel):
    """用户名密码登录请求。"""
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=6, max_length=128)


class Registration(Login):
    """学生自助注册请求，可选填写班级加入码。"""
    name: str = Field(min_length=1, max_length=50)
    class_code: str | None = Field(default=None, max_length=30)


class PasswordChangeInput(BaseModel):
    """修改本人密码，需要验证原密码。"""
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


class CourseInput(BaseModel):
    """教师创建课程的必要信息。"""
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=30)
    description: str = Field(default="", max_length=1000)


class CourseUpdate(BaseModel):
    """修改课程名称与简介，课程代码保持不变。"""
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)


class QuestionInput(BaseModel):
    """课程范围内的一次提问，可绑定多轮对话。"""
    course_id: str
    question: str = Field(min_length=2, max_length=1000)
    strategy: Literal["fixed", "structure"] = "structure"
    mode: Literal["vector", "bm25", "hybrid"] = "hybrid"
    evidence_mode: Literal["legacy", "enhanced"] = "legacy"
    conversation_id: str | None = None


class ConversationInput(BaseModel):
    """新建一个课程对话。"""
    course_id: str
    title: str = Field(default="新对话", min_length=1, max_length=60)


class ConversationUpdate(BaseModel):
    """重命名对话。"""
    title: str = Field(min_length=1, max_length=60)


class FeedbackInput(BaseModel):
    """针对本人问答的评价。"""
    rating: Literal[-1, 1]
    comment: str = Field(default="", max_length=1000)


class ReviewInput(BaseModel):
    """教师反馈审核结果，不直接变更知识库。"""
    status: Literal["resolved", "dismissed"]
    reply: str = Field(min_length=1, max_length=1000)


class ClassInput(BaseModel):
    """教师在课程下创建授课班级，加入码可自定义或自动生成。"""
    name: str = Field(min_length=1, max_length=50)
    code: str | None = Field(default=None, min_length=4, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")


class JoinClassInput(BaseModel):
    """学生凭班级加入码入班。"""
    code: str = Field(min_length=1, max_length=30)


class RetrieveDebugInput(BaseModel):
    """检索诊断：同一问题三路检索打分明细，不调用生成模型。"""
    question: str = Field(min_length=2, max_length=1000)
    strategy: Literal["fixed", "structure"] = "structure"
    top_k: int = Field(default=5, ge=1, le=20)
    evidence_mode: Literal["legacy", "enhanced"] = "legacy"


class Reference(BaseModel):
    """原文位置标注，不使用特定分块 ID。"""
    document_name: str
    page: int = Field(ge=1)
    quote: str = Field(min_length=2)


class Sample(BaseModel):
    """带开发/测试划分与原文证据的实验问题。"""
    id: str
    question: str = Field(min_length=2, max_length=1000)
    split: Literal["dev", "test"]
    category: str
    answerable: bool
    reference_answer: str
    references: list[Reference]

    @model_validator(mode="after")
    def check_references(self):
        """要求可回答问题具有标注证据，资料外问题没有证据。"""
        if self.answerable != bool(self.references):
            raise ValueError("可回答问题必须提供原文证据，资料外问题的 references 必须为空")
        return self


class Dataset(BaseModel):
    """可导入的课程问答实验数据集。"""
    name: str
    provenance: str
    samples: list[Sample] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_ids(self):
        """阻止重复标注 ID 影响实验统计。"""
        if len({sample.id for sample in self.samples}) != len(self.samples):
            raise ValueError("样本 ID 不可重复")
        return self


class ExperimentInput(BaseModel):
    """四组（可选第五组重排序）检索实验与可选的实际生成评价。"""
    course_id: str
    split: Literal["dev", "test"] = "test"
    generate_answers: bool = False
    dataset: Dataset | None = None
    study_profile: Literal["legacy", "ablation", "confirmation"] = "legacy"


class ScoreItem(BaseModel):
    """一条逐题评分；未出现的字段保持原值，显式 null 表示清除评分。"""
    group: str = Field(min_length=1, max_length=60)
    sample_id: str = Field(min_length=1, max_length=100)
    human_correctness: Literal[0, 1, 2] | None = None
    human_citation_support: Literal[0, 1, 2] | None = None
    direct_refused: Literal[0, 1] | None = None
    human_notes: str | None = Field(default=None, max_length=2000)


class ScoresInput(BaseModel):
    """批量写回在线评分，scorer 记录评分来源（人工或 AI 评审）。"""
    items: list[ScoreItem] = Field(min_length=1, max_length=5000)
    scorer: str | None = Field(default=None, max_length=100)


class QuizGenerateInput(BaseModel):
    """按知识点或自定义薄弱主题生成练习，题型可单选一种或任意组合。"""
    course_id: str
    knowledge_points: list[str] = Field(default_factory=list, max_length=10)
    custom_topic: str = Field(default="", max_length=200)
    question_types: list[QuestionType] = Field(min_length=1)
    count: int = Field(default=5, ge=1, le=20)
    type_counts: dict[QuestionType, int] | None = None

    @field_validator("knowledge_points")
    @classmethod
    def clean_points(cls, value):
        """去除空白与重复知识点，单个知识点不超过 100 字。"""
        points = list(dict.fromkeys(point.strip() for point in value if point.strip()))
        if any(len(point) > 100 for point in points):
            raise ValueError("单个知识点不超过 100 字")
        return points

    @model_validator(mode="after")
    def check_plan(self):
        """至少选择一个知识点或填写薄弱主题；自定义配比须与题量一致。"""
        self.question_types = list(dict.fromkeys(self.question_types))
        self.custom_topic = self.custom_topic.strip()
        if not self.knowledge_points and not self.custom_topic:
            raise ValueError("请至少选择一个知识点或填写薄弱主题")
        if self.type_counts is not None:
            counts = {key: value for key, value in self.type_counts.items() if value}
            if any(value < 0 for value in counts.values()) or set(counts) - set(self.question_types):
                raise ValueError("题型配比只能包含已选择的题型，且数量不能为负")
            if sum(counts.values()) != self.count:
                raise ValueError("各题型数量之和必须等于题目总数")
            self.type_counts = counts
        return self


class QuizAnswer(BaseModel):
    """单题作答：客观题为选项字母列表，主观题为文本。"""
    item_id: str
    answer: str | list[str] = ""


class QuizSubmitInput(BaseModel):
    """提交整份练习的作答。"""
    answers: list[QuizAnswer] = Field(max_length=50)
