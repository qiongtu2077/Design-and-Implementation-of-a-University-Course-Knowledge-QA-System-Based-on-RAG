"""API 请求与实验标注格式。"""
from typing import Literal
from pydantic import BaseModel, Field, model_validator
from .config import KeepAlive


class ModelSettingsInput(BaseModel):
    """教师选择已安装的回答模型和空闲驻留时间。"""
    chat_model: str = Field(min_length=1, max_length=200)
    keep_alive: KeepAlive


class Login(BaseModel):
    """用户名密码登录请求。"""
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=6, max_length=128)


class Registration(Login):
    """学生自助注册请求。"""
    name: str = Field(min_length=1, max_length=50)


class CourseInput(BaseModel):
    """教师创建课程的必要信息。"""
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=30)
    description: str = Field(default="", max_length=1000)


class QuestionInput(BaseModel):
    """课程范围内的一次独立问题。"""
    course_id: str
    question: str = Field(min_length=2, max_length=1000)
    strategy: Literal["fixed", "structure"] = "structure"
    mode: Literal["vector", "bm25", "hybrid"] = "hybrid"


class FeedbackInput(BaseModel):
    """针对本人问答的评价。"""
    rating: Literal[-1, 1]
    comment: str = Field(default="", max_length=1000)


class ReviewInput(BaseModel):
    """教师反馈审核结果，不直接变更知识库。"""
    status: Literal["resolved", "dismissed"]
    reply: str = Field(min_length=1, max_length=1000)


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
    """四组检索实验与可选的实际生成评价。"""
    course_id: str
    split: Literal["dev", "test"] = "test"
    generate_answers: bool = False
    dataset: Dataset | None = None
