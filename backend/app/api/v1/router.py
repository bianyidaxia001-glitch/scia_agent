"""API v1 路由聚合：后续业务模块（文献库、检索、综述、Idea、简报、进度、反馈）在此挂载。"""

from fastapi import APIRouter

from app.api.v1 import (
    annotations,
    citation_graph,
    collections,
    llm,
    achievements,
    activity,
    assistant,
    admin,
    admin_org,
    agents,
    auth,
    briefs,
    demo_sample,
    domain,
    experiments,
    feedback,
    global_search,
    ideas,
    jobs,
    defense,
    library,
    matrices,
    mentor,
    papers,
    pdf_export,
    figures,
    figure_templates,
    pdf_images,
    proposals,
    qa,
    rag,
    reviews,
    saved_searches,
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
# 机构生命周期（M3-3）：与 admin.router 同前缀不同主题，理由见 admin_org.py 模块 docstring
api_router.include_router(admin_org.router)
# 我的操作历史（C2）：自述接口，与 /admin/audit-logs（审查）语义不同
api_router.include_router(activity.router)
api_router.include_router(mentor.router)
api_router.include_router(library.router)
# 文献集合（M1-1，2026-12-19）：前缀 /library/collections（Zotero 式集合树）
api_router.include_router(collections.router)
# 文献标注（B3-14）：前缀 /library，与文献库同一套可见性口径
api_router.include_router(annotations.router)
# 引用网络入口（B3-23）：/library/documents/{id}/citation-graph
api_router.include_router(citation_graph.router)
# 保存的检索（B3-6）：/library/saved-searches，与文献库共用权限口径
api_router.include_router(saved_searches.router)
api_router.include_router(search.router)
# 全局搜索（C1）：跨模块按标题找记录，与「联网检索」是两件事
api_router.include_router(global_search.router)
api_router.include_router(briefs.router)
api_router.include_router(rag.router)
api_router.include_router(llm.router)
api_router.include_router(reviews.router)
# 文献矩阵（P1，2026-12-16）：前缀 /matrices
api_router.include_router(matrices.router)
# 答辩模拟（P2，2026-12-16）：前缀 /defense-sets
api_router.include_router(defense.router)
# 开题报告组装（P3，2026-12-16）：前缀 /proposals
api_router.include_router(proposals.router)
# 异步任务（B2-6）：综述改 202 后的轮询入口，其余 5 个生成功能后续接入
api_router.include_router(jobs.router)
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
api_router.include_router(figures.router, tags=["科研绘图导出"])
# D2：图样式模板。**独立前缀**而不是挂在 `/figures` 下 ——
# `figures.py` 有 `/{figure_id}`，挂成 `/figures/templates` 会因注册顺序
# 把 `templates` 当 UUID 解析（报 422「不是合法 uuid」，指向不了真原因）。
# 详见该模块的说明。
api_router.include_router(figure_templates.router, tags=["图样式模板"])
# vision.router 自带 prefix="/vision"，这里不能再加一层，否则路径会变成 /vision/vision/ask
api_router.include_router(vision.router, tags=["多模态（图片理解）"])
# 全局研究助理（P8）：一句话 → 路由 → 它做了什么
api_router.include_router(assistant.router)
