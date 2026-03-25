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

@router.delete("/categories/{cat_id}", dependencies=[Depends(require_admin)])
async def delete_category(cat_id: str, db: AsyncSession = Depends(get_db)):
    r = await db.execute(select(Category).where(Category.id == uuid.UUID(cat_id)))
    cat = r.scalar_one_or_none()
    if not cat:
        raise HTTPException(404, "Category not found")
    
    try:
        await db.delete(cat)
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise HTTPException(400, "Cannot delete category with active roadmaps. Remove or move them first.")
    
    return {"ok": True}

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
    
    # Delete all list caches (all, and per-category)
    keys = await redis.keys("roadmaps:list:*")
    if keys: await redis.delete(*keys)
    
    await redis.aclose()
    return {"ok": True, "slug": body.slug, "published": body.published}

class BulkImportRequest(BaseModel):
    title: str
    description: str = ""
    category: str = "General"
    nodes: list = []

@router.post("/roadmaps/import", status_code=201, dependencies=[Depends(require_admin)])
async def import_roadmap_bulk(body: BulkImportRequest, db: AsyncSession = Depends(get_db)):
    """Accepts metadata from fields and a curriculum list, then builds the roadmap."""
    try:
        # 1. Handle Category (Find or Create)
        category_name = body.category
        category_slug = category_name.lower().replace(" ", "-")
        
        r = await db.execute(select(Category).where(Category.slug == category_slug))
        cat = r.scalar_one_or_none()
        
        if not cat:
            cat = Category(slug=category_slug, name=category_name)
            db.add(cat)
            await db.flush()
        
        cat_id = cat.id

        # 2. Create Roadmap
        new_rm_id = uuid.uuid4()
        # Auto-generate slug from title
        unique_slug = f"{body.title.lower().replace(' ', '-').replace('—', '-')}-{str(uuid.uuid4())[:8]}"

        rm = Roadmap(
            id=new_rm_id,
            category_id=cat_id,
            slug=unique_slug,
            title=body.title,
            description=body.description,
            is_published=True,
            is_verified=True # Admin imports are verified by default
        )
        db.add(rm)
        
        # 3. Iterate Phase/Root nodes
        calc_hours = 0
        all_nodes = []
        all_resources = []
        
        for r_idx, root_node in enumerate(body.nodes):
            calc_hours += root_node.get("duration_hours", 0)
            root_id = uuid.uuid4()
            db_root = RoadmapNode(
                id=root_id,
                roadmap_id=new_rm_id,
                title=root_node["title"],
                description=root_node.get("description"),
                duration=root_node.get("duration"),
                duration_hours=root_node.get("duration_hours", 0),
                sort_order=root_node.get("sort_order", r_idx)
            )
            all_nodes.append(db_root)
            
            # Resources for Root Node
            for res_idx, res in enumerate(root_node.get("resources", [])):
                all_resources.append(Resource(
                    node_id=root_id, title=res["title"], url=res["url"],
                    type=res.get("type", "article"), is_free=res.get("is_free", True)
                ))
                
            # Children
            for c_idx, child_node in enumerate(root_node.get("children", [])):
                child_id = uuid.uuid4()
                db_child = RoadmapNode(
                    id=child_id,
                    roadmap_id=new_rm_id,
                    title=child_node["title"],
                    description=child_node.get("description"),
                    duration=child_node.get("duration"),
                    duration_hours=child_node.get("duration_hours", 0),
                    sort_order=child_node.get("sort_order", c_idx),
                    parent_id=root_id
                )
                all_nodes.append(db_child)
                
                # Resources for Child Node
                for cres_idx, child_res in enumerate(child_node.get("resources", [])):
                    all_resources.append(Resource(
                        node_id=child_id, title=child_res["title"], url=child_res["url"],
                        type=child_res.get("type", "article"), is_free=child_res.get("is_free", True)
                    ))

        # 4. Flush in Order to satisfy Foreign Keys
        for node in all_nodes:
            db.add(node)
        await db.flush() # Ensure roadmap_nodes are flushed before resources
        
        for resource in all_resources:
            db.add(resource)
        
        rm.estimated_hours = int(calc_hours)
            
        await db.commit()
    except Exception as e:
        import traceback
        traceback.print_exc()
        await db.rollback()
        raise HTTPException(status_code=400, detail=f"Import failed: {str(e)}")
    
    # 3. Cache Purge
    try:
        redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
        keys = await redis.keys("roadmaps:list:*")
        if keys: await redis.delete(*keys)
        await redis.delete(f"roadmap:{rm.slug}")
        await redis.aclose()
    except:
        pass
    
    return {"slug": rm.slug, "id": str(rm.id), "status": "imported"}
