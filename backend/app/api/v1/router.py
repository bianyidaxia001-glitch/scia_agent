"""API v1 路由聚合：后续业务模块（文献库、检索、综述、Idea、简报、进度、反馈）在此挂载。"""

from fastapi import APIRouter

from app.api.v1 import (
    llm,
    achievements,
    activity,
    admin,
    agents,
    auth,
    briefs,
    demo_sample,
    domain,
    experiments,
    feedback,
    global_search,
    ideas,
    library,
    mentor,
    papers,
    pdf_export,
    pdf_images,
    qa,
    rag,
    reviews,
    search,
    submissions,
    topics,
    translate,
    vision,
)

api_router = APIRouter()


@api_router.get("/ping", summary="连通性自检")
def ping() -> dict[str, bool]:
    """用于验证版本化路由与前缀配置是否正确。"""
    return {"pong": True}


api_router.include_router(auth.router)
api_router.include_router(admin.router)
# 我的操作历史（C2）：自述接口，与 /admin/audit-logs（审查）语义不同
api_router.include_router(activity.router)
api_router.include_router(mentor.router)
api_router.include_router(library.router)
api_router.include_router(search.router)
# 全局搜索（C1）：跨模块按标题找记录，与「联网检索」是两件事
api_router.include_router(global_search.router)
api_router.include_router(briefs.router)
api_router.include_router(rag.router)
api_router.include_router(llm.router)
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

# 菜单 #1 科研选题（组员 B 交付）
api_router.include_router(topics.router)

# 菜单 #6 实验对比辅助（组员 B 交付后端，前端另行）
api_router.include_router(experiments.router)

# 菜单 #4 文献辅助处理的三个附件：翻译/总结/关键词、PDF 转 Word、图表提取（组员 A 交付）
api_router.include_router(translate.router, prefix="/translate", tags=["文献翻译处理"])
api_router.include_router(pdf_export.router, prefix="/pdf_export", tags=["PDF导出"])
api_router.include_router(pdf_images.router, prefix="/pdf_images", tags=["PDF图片提取"])
# vision.router 自带 prefix="/vision"，这里不能再加一层，否则路径会变成 /vision/vision/ask
api_router.include_router(vision.router, tags=["多模态（图片理解）"])
