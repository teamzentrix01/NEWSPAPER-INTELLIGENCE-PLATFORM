"""Read models for the analyst workspace."""
from datetime import datetime, timedelta, timezone
from uuid import UUID
from fastapi import Depends, Query, Response
from sqlalchemy import select, func
from .db import audit
from .db import engine, org, users, papers, articles, ads, companies, reviews, jobs, exports, pages, blocks

def register(app, auth, scoped):
    @app.post("/api/workspace/blocks/{bid}/review")
    def request_review(bid: UUID, user=Depends(auth)):
        from fastapi import HTTPException
        from .ingest import lock_org
        from .db import add
        if user["role"] == "viewer":
            raise HTTPException(403, "Analyst access required")
        oid = user["org_id"]
        with engine.begin() as c:
            lock_org(c, oid)
            scoped(c, blocks, bid, oid)
            existing = c.scalar(select(reviews.c.id).where(
                reviews.c.org_id == oid, reviews.c.entity_id == str(bid),
                reviews.c.entity_type == "block", reviews.c.status == "needs_review"))
            if existing:
                return scoped(c, reviews, existing, oid)
            rid = add(c, reviews, org_id=oid, entity_type="block", entity_id=str(bid),
                      reason="Inspect source block", status="needs_review")
            return scoped(c, reviews, rid, oid)

    @app.get("/api/me/uploads")
    def upload_history(limit: int = Query(10, ge=1, le=100), offset: int = Query(0, ge=0), user=Depends(auth)):
        oid, uid = user["org_id"], user["user_id"]
        originals = select(papers.c.id.label("entry_id"), papers.c.id, papers.c.name,
                           papers.c.created_at, papers.c.status).where(
            papers.c.org_id == oid, papers.c.uploaded_by == uid)
        repeated = select(audit.c.id.label("entry_id"), papers.c.id,
                          func.coalesce(audit.c.after["name"].as_string(), papers.c.name).label("name"),
                          audit.c.created_at, papers.c.status).join(papers, papers.c.id == audit.c.entity_id).where(
            papers.c.org_id == oid, audit.c.org_id == oid, audit.c.user_id == uid,
            audit.c.action == "paper.reupload")
        history = originals.union_all(repeated).subquery()
        stmt = select(history).order_by(history.c.created_at.desc(), history.c.entry_id.desc())
        with engine.connect() as c:
            rows = c.execute(stmt.offset(offset).limit(limit + 1)).mappings().all()
            return {"items": [dict(row) for row in rows[:limit]], "has_more": len(rows) > limit}

    @app.get("/api/newspapers/{pid}/categories")
    def categories(pid: UUID, user=Depends(auth)):
        oid = user["org_id"]
        result = dict(regular_news=0, important_news=0, advertisement=0, editorial=0, sponsored=0)
        with engine.connect() as c:
            scoped(c, papers, pid, oid)
            by_category = select(articles.c.category, func.count()).where(
                articles.c.org_id == oid, articles.c.paper_id == str(pid)
            ).group_by(articles.c.category)
            result.update(dict(c.execute(by_category).all()))
            result["advertisement"] = c.scalar(select(func.count()).select_from(ads).where(
                ads.c.org_id == oid, ads.c.paper_id == str(pid), ads.c.status != "deleted"
            ))
        return result

    @app.get("/api/session")
    def session(user=Depends(auth)):
        with engine.connect() as c:
            email=c.scalar(select(users.c.email).where(users.c.id==user["user_id"]))
            name=c.scalar(select(org.c.name).where(org.c.id==user["org_id"]))
            return {"email":email,"organization":name,"role":user["role"]}

    @app.post("/api/auth/logout")
    def logout(response: Response):
        response.delete_cookie("session")
        return {"signed_out":True}

    @app.get("/api/overview")
    def overview(days:int=Query(7,ge=1,le=30),user=Depends(auth)):
        oid=user["org_id"]
        today=datetime.now(timezone.utc).date()
        first=today-timedelta(days=days-1)
        dates=[(first+timedelta(days=i)).isoformat() for i in range(days)]
        activity=[dict(date=d,articles=0,advertisements=0) for d in dates]
        with engine.connect() as c:
            counts={}
            for k,t in (("newspapers",papers),("articles",articles),("advertisements",ads),("companies",companies)):
                scope = t.c.org_id == oid
                if t is ads:
                    scope &= ads.c.status != "deleted"
                base=select(func.count()).select_from(t).where(scope)
                counts[k]=c.scalar(base)
                if k in ("articles","advertisements"):
                    day=func.date(t.c.created_at)
                    daily=c.execute(select(day,func.count()).where(scope,day>=first).group_by(day))
                    for d,n in daily:
                        if str(d) in dates: activity[dates.index(str(d))][k]=n
            counts["reviews"]=c.scalar(select(func.count()).select_from(reviews).where(reviews.c.org_id==oid,reviews.c.status=="needs_review"))
        return {"counts":counts,"activity":activity}

    @app.get("/api/workspace/reports")
    def reports(limit:int=Query(50,ge=1,le=200),offset:int=Query(0,ge=0),user=Depends(auth)):
        with engine.connect() as c:
            stmt=select(exports,jobs.c.id.label("job_id")).join(jobs,jobs.c.export_id==exports.c.id).where(exports.c.org_id==user["org_id"])
            return [dict(v) for v in c.execute(stmt.order_by(exports.c.created_at.desc(),exports.c.id).offset(offset).limit(limit)).mappings()]

    @app.get("/api/workspace/newspapers/{pid}/job")
    def paper_job(pid:UUID,user=Depends(auth)):
        with engine.connect() as c:
            scoped(c,papers,pid,user["org_id"])
            row=c.execute(select(jobs).where(jobs.c.org_id==user["org_id"],jobs.c.paper_id==str(pid)).order_by(jobs.c.created_at.desc()).limit(1)).mappings().first()
            return dict(row) if row else None

    @app.get("/api/workspace/reviews/{rid}")
    def review(rid:UUID,user=Depends(auth)):
        with engine.connect() as c:
            task=scoped(c,reviews,rid,user["org_id"])
            table={"page":pages,"block":blocks,"article":articles,"advertisement":ads}[task["entity_type"]]
            entity=scoped(c,table,task["entity_id"],user["org_id"])
            pg=scoped(c,pages,entity.get("page_id") or entity["id"],user["org_id"])
            return {"task":task,"entity":entity,"page":pg}


