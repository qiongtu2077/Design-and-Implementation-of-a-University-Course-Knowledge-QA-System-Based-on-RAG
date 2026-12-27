"""对比实验：启动、进度、详情、导出、在线评分与 CSV 回导。"""
import json
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from ..auth import current_user, owned_course, teacher
from ..db import connect, dumps, now, uid
from ..evaluation import demo_dataset, experiment_items, export_csv, freeze_experiment, full_export, import_scores, run_experiment, update_scores
from ..schemas import ExperimentInput, ScoresInput
from . import knowledge

router = APIRouter(prefix="/api", tags=["对比实验"])
FIELDS = "id,course_id,user_id,name,status,error,created_at,progress_stage,progress_current,progress_total,result"
SCORE_CSV_LIMIT = 10 * 1024 * 1024


def summary(row):
    """实验摘要：聚合指标保存在 result，逐题明细按需从结果表读取。"""
    return dict(row, result=json.loads(row["result"] or "{}"))


def owned_experiment(experiment_id, user):
    """读取本人课程的实验。"""
    with connect() as db:
        row = db.execute(f"SELECT {FIELDS} FROM experiments WHERE id=?", (experiment_id,)).fetchone()
    if not row:
        raise HTTPException(404, "实验不存在")
    owned_course(row["course_id"], user)
    return summary(row)


def default_scorer(user, scorer):
    """评分来源：未声明时记为当前教师的人工评分。"""
    return (scorer or "").strip() or f"人工评分（{user['name']}）"


@router.get("/dataset/demo")
def get_demo_dataset(user=Depends(current_user)):
    """导出演示标注，供真实课程标注时参考格式。"""
    return demo_dataset().model_dump()


@router.post("/experiments", status_code=202)
def create_experiment(body: ExperimentInput, background: BackgroundTasks, user=Depends(teacher), service=Depends(knowledge)):
    """验证全部原文标注后启动后台实验（四组，启用重排时五组）。"""
    owned_course(body.course_id, user)
    dataset = body.dataset or demo_dataset()
    total = sum(1 for sample in dataset.samples if sample.split == body.split)
    if not total:
        raise HTTPException(422, f"数据集没有 {body.split} 样本")
    experiment_id = uid()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM versions v JOIN documents d ON d.id=v.document_id WHERE d.course_id=? AND v.status IN ('queued','processing')", (body.course_id,)).fetchone():
            raise HTTPException(409, "请等待课程资料处理完成后再运行实验")
        if db.execute("SELECT 1 FROM experiments WHERE course_id=? AND status='running'", (body.course_id,)).fetchone():
            raise HTTPException(409, "该课程已有实验在运行，请等待完成")
        frozen = freeze_experiment(db, service, body.course_id, dataset, body.study_profile, body.generate_answers)
        db.execute("INSERT INTO experiments(id,course_id,user_id,name,status,created_at,progress_stage,progress_total,result) VALUES(?,?,?,?,?,?,?,?,?)",
                   (experiment_id, body.course_id, user["id"], dataset.name, "running", now(), "排队中", total, dumps(frozen.header())))
    background.add_task(run_experiment, service, experiment_id, body.course_id, dataset, body.split, body.generate_answers, frozen)
    return {"id": experiment_id, "status": "running", "groups": len(frozen.groups)}


@router.get("/experiments")
def experiments(course_id: str, user=Depends(teacher)):
    """实验列表：只返回状态、进度与各组聚合指标，不含逐题明细。"""
    owned_course(course_id, user)
    with connect() as db:
        rows = db.execute(f"SELECT {FIELDS} FROM experiments WHERE course_id=? ORDER BY created_at DESC", (course_id,)).fetchall()
    return [summary(row) for row in rows]


@router.get("/experiments/{experiment_id}")
def experiment_detail(experiment_id: str, group: str | None = None, bad: bool = False, include_messages: bool = False, user=Depends(teacher)):
    """单次实验详情与逐题结果，可按组别过滤或只看失败案例。"""
    experiment = owned_experiment(experiment_id, user)
    experiment["items"] = experiment_items(experiment_id, group, bad, include_messages)
    return experiment


@router.get("/experiments/{experiment_id}/export")
def export_experiment(experiment_id: str, format: str = "json", user=Depends(teacher)):
    """导出完整 JSON（含逐题 rows）或带已有评分的评分表 CSV。"""
    owned_experiment(experiment_id, user)
    if format == "json":
        content = json.dumps(full_export(experiment_id), ensure_ascii=False)
        return Response(content, media_type="application/json", headers={"Content-Disposition": f'attachment; filename="experiment-{experiment_id}.json"'})
    if format != "csv":
        raise HTTPException(422, "format 只能为 json 或 csv")
    return Response(export_csv(experiment_id), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="scores-{experiment_id}.csv"'})


@router.get("/experiments/{experiment_id}/comparison")
def compare_sample(experiment_id: str, sample_id: str, user=Depends(teacher)):
    """课程教师按题读取完整消息和决策轨迹，不将候选池下发给普通问答。"""
    owned_experiment(experiment_id, user)
    if not sample_id:
        raise HTTPException(422, "请输入题号")
    rows = experiment_items(experiment_id, include_messages=True, sample_id=sample_id)
    if not rows:
        raise HTTPException(404, "该实验没有此题")
    with connect() as db:
        candidate = db.execute("SELECT pool FROM experiment_candidates WHERE experiment_id=? AND sample_id=?", (experiment_id, sample_id)).fetchone()
    return dict(sample_id=sample_id, groups=rows, pool=json.loads(candidate[0]) if candidate else None)


@router.patch("/experiments/{experiment_id}/scores")
def score_items(experiment_id: str, body: ScoresInput, user=Depends(teacher)):
    """在线逐题评分并重算聚合指标，记录评分来源。"""
    experiment = owned_experiment(experiment_id, user)
    if experiment["status"] != "completed":
        raise HTTPException(409, "实验完成后才能评分")
    return update_scores(experiment_id, body.items, default_scorer(user, body.scorer))


@router.post("/experiments/{experiment_id}/import-scores")
def import_score_csv(experiment_id: str, file: UploadFile = File(...), scorer: str | None = Form(default=None), user=Depends(teacher)):
    """回导离线评分 CSV（UTF-8/GBK），按 group + sample_id 校验后写回。"""
    experiment = owned_experiment(experiment_id, user)
    if experiment["status"] != "completed":
        raise HTTPException(409, "实验完成后才能评分")
    content = file.file.read(SCORE_CSV_LIMIT + 1)
    if not content or len(content) > SCORE_CSV_LIMIT:
        raise HTTPException(422, "请选择非空且不超过 10 MB 的评分 CSV")
    result, count = import_scores(experiment_id, content, default_scorer(user, scorer))
    return dict(updated=count, result=result)


@router.delete("/experiments/{experiment_id}")
def delete_experiment(experiment_id: str, user=Depends(teacher)):
    """删除已结束的实验及其逐题结果。"""
    if owned_experiment(experiment_id, user)["status"] == "running":
        raise HTTPException(409, "实验运行中，完成后可删除")
    with connect() as db:
        db.execute("DELETE FROM experiments WHERE id=?", (experiment_id,))
    return {"ok": True}
