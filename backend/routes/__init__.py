"""按业务域拆分的 API 路由。"""
from fastapi import Request


def knowledge(request: Request):
    """向请求提供当前应用的共享知识服务。"""
    return request.app.state.knowledge
