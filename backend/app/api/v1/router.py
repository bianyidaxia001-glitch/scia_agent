"""API v1 路由聚合：后续业务模块（文献库、检索、综述、Idea、简报、进度、反馈）在此挂载。"""

from fastapi import APIRouter

from app.api.v1 import (
    achievements,
    admin,
    agents,
    auth,
    briefs,
    demo_sample,
    domain,
    feedback,
    ideas,
    library,
    papers,
    qa,
    rag,
    reviews,
    search,
    submissions,
)

api_router = APIRouter()


@api_router.get("/ping", summary="连通性自检")
def ping() -> dict[str, bool]:
    """用于验证版本化路由与前缀配置是否正确。"""
    return {"pong": True}


api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(library.router)
api_router.include_router(search.router)
api_router.include_router(briefs.router)
api_router.include_router(rag.router)
api_router.include_router(reviews.router)
api_router.include_router(qa.router)
api_router.include_router(ideas.router)
api_router.include_router(feedback.router)
api_router.include_router(domain.router)
api_router.include_router(agents.router)
api_router.include_router(papers.router)
api_router.include_router(submissions.router)
api_router.include_router(achievements.router)
# G08 样板页：给组员看的参照物，不进 11 个菜单。组员上手后可整体删除。
api_router.include_router(demo_sample.router)
from app.api.v1.translate import router as translate_router
api_router.include_router(translate_router, prefix="/translate", tags=["文献翻译处理"])
from app.api.v1.pdf_export import router as pdf_export_router
api_router.include_router(pdf_export_router, prefix="/pdf_export", tags=["PDF导出"])
from app.api.v1.pdf_images import router as pdf_images_router
api_router.include_router(pdf_images_router, prefix="/pdf_images", tags=["PDF图片提取"])