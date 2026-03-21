import uuid, json
import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from pydantic import BaseModel
from app.database import get_db
from app.models.models import Category, Roadmap, RoadmapNode, Resource
from app.config import get_settings

router = APIRouter(tags=["admin"])
settings = get_settings()

def require_admin(request: Request):
    """Simple check for admin flag injected by gateway from JWT."""
    if request.headers.get("X-User-Admin") != "true":
        raise HTTPException(403, "Admin access required")

class CreateCategory(BaseModel):
    slug: str
    name: str
    color: str = "#818cf8"
    sort_order: int = 0

class CreateRoadmap(BaseModel):
    category_id: str
    slug: str
    title: str
    description: str = ""
    estimated_hours: int = 0

class CreateNode(BaseModel):
    roadmap_id: str
    title: str
    parent_id: str | None = None
    description: str | None = None
    sort_order: int = 0
    is_optional: bool = False

class CreateResource(BaseModel):
    node_id: str
    title: str
    url: str
    type: str = "article"
    is_free: bool = True
    duration_mins: int | None = None

class PublishRoadmap(BaseModel):
    slug: str
    published: bool

@router.post("/categories", status_code=201, dependencies=[Depends(require_admin)])
async def create_category(body: CreateCategory, db: AsyncSession = Depends(get_db)):
    cat = Category(**body.model_dump())
    db.add(cat)
    await db.commit()
    return {"id": str(cat.id), "slug": cat.slug}

@router.post("/roadmaps", status_code=201, dependencies=[Depends(require_admin)])
async def create_roadmap(body: CreateRoadmap, db: AsyncSession = Depends(get_db)):
    rm = Roadmap(category_id=uuid.UUID(body.category_id), slug=body.slug,
        title=body.title, description=body.description,
        estimated_hours=body.estimated_hours, is_published=False)
    db.add(rm)
    await db.commit()
    return {"id": str(rm.id), "slug": rm.slug}

@router.post("/nodes", status_code=201, dependencies=[Depends(require_admin)])
async def create_node(body: CreateNode, db: AsyncSession = Depends(get_db)):
    node = RoadmapNode(roadmap_id=uuid.UUID(body.roadmap_id), title=body.title,
        parent_id=uuid.UUID(body.parent_id) if body.parent_id else None,
        description=body.description, sort_order=body.sort_order, is_optional=body.is_optional)
    db.add(node)
    await db.commit()
    return {"id": str(node.id)}

@router.post("/resources", status_code=201, dependencies=[Depends(require_admin)])
async def create_resource(body: CreateResource, db: AsyncSession = Depends(get_db)):
    res = Resource(node_id=uuid.UUID(body.node_id), title=body.title, url=body.url,
        type=body.type, is_free=body.is_free, duration_mins=body.duration_mins)
    db.add(res)
    await db.commit()
    return {"id": str(res.id)}

@router.patch("/roadmaps/publish", dependencies=[Depends(require_admin)])
async def publish_roadmap(body: PublishRoadmap, db: AsyncSession = Depends(get_db)):
    await db.execute(update(Roadmap).where(Roadmap.slug == body.slug)
        .values(is_published=body.published))
    await db.commit()
    
    # Bust Redis cache so roadmap-service serves fresh data immediately
    # We use the same settings and REDIS_URL as the roadmap-service
    redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    await redis.delete(f"roadmap:{body.slug}")
    await redis.delete("roadmaps:list:all")
    await redis.aclose()
    return {"ok": True, "slug": body.slug, "published": body.published}
