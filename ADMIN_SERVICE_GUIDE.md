# 👑 Admin Service: Advanced Administration Guide

The **Admin Service** is our privileged back-office gateway for content creators and system administrators.

---

## 🏗️ 1. Architecture: High-Level (HLD) & Strategy

### 🔄 Admin End-to-End Flow
The Admin Service has direct write access to the `roadmap_db` used by the public `roadmap-service`.

```mermaid
graph TD
    A[Admin User: JWT contains is_admin=True] -->|POST| B[API Gateway]
    B -->|Verifies Admin & Injects X-User-Admin Header| C[Admin Service: Port 8004]
    C -->|Perform Write| D[(Roadmap DB)]
    C -->|Delete Cache Keys| E[(Redis Cache)]
    F[Normal User] -->|GET| G[Roadmap Service: Port 8002]
    G -->|Checks Redis| E
    E -->|Cache Miss| C 
    C -->|Return Latest Data| G
```

### 🗝️ Key Design Decisions:
1. **Direct DB Sharing**: To avoid complicated "syncing" code, the public and admin services share the same database tables. 
2. **Explicit Cache Invalidation**: Often called "Cache Busting," we delete old data from Redis immediately after a successful admin update. 
3. **Admin Guarding**: Every single route is protected by a mandatory identity check injected by the gateway.

---

## 🛠️ 2. Terminology & Technology

| Term | What is it? | Why use it here? |
| :--- | :--- | :--- |
| **Cache Busting** | Deleting old cache keys to force a refresh. | Ensures users see new content (e.g., a "New Roadmap Published" notification) right away. |
| **Dependency Injection** | `Depends(require_admin)` | A clean way to "reject" unauthorized users before our business logic even begins. |
| **PATCH vs POST** | Partial update vs New resource. | Use `PATCH` for things like "Publishing" where we don't want to resend the whole roadmap. |
| **model_dump()** | Pydantic v2 function. | Safely converts API input (JSON) into a standard Python dictionary for SQLAlchemy. |

---

## 💻 3. Code Breakdown (Line-by-Line)

### 🛣️ A. The Admin Router (`app/routers/admin.py`)
This file contains the core logic for managing learning paths.

```python
# The "Admin Guard" (Security First)
def require_admin(request: Request):
    """Verifies that the Gateway has authorized this user as an Admin."""
    if request.headers.get("X-User-Admin") != "true":
        raise HTTPException(403, "Admin access required")

# Creating a Roadmap (POST)
@router.post("/roadmaps", dependencies=[Depends(require_admin)])
async def create_roadmap(body: CreateRoadmap, db: AsyncSession = Depends(get_db)):
    # 1. Prepare the database object
    rm = Roadmap(
        category_id=uuid.UUID(body.category_id), 
        slug=body.slug,
        title=body.title, 
        is_published=False # All new content starts as Draft
    )
    # 2. Add and Commit
    db.add(rm)
    await db.commit()
    return {"id": str(rm.id), "slug": rm.slug}
```

### 🔥 B. The Cachebuster (Publish Routine)

```python
@router.patch("/roadmaps/publish", dependencies=[Depends(require_admin)])
async def publish_roadmap(body: PublishRoadmap, db: AsyncSession = Depends(get_db)):
    # 1. Update the record
    await db.execute(update(Roadmap).where(Roadmap.slug == body.slug)
        .values(is_published=body.published))
    await db.commit()
    
    # 2. BUST THE CACHE (The Secret Sauce)
    redis = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    await redis.delete(f"roadmap:{body.slug}") # Delete specific roadmap
    await redis.delete("roadmaps:list:all")    # Delete the overall list
    await redis.aclose()
    
    return {"ok": True, "slug": body.slug}
```
- **Why delete both?**: Because if we only delete the roadmap, the "List of all roadmaps" on the homepage will still show the old data. We must clear both to be safe.

---

## 🛠️ 4. Debugging & Error Log (Experience Shared)

1. **The "Wait for Venv" Bug**: In PowerShell, `.venv\Scripts\activate` fails to set the path correctly. We had to use `& .venv\Scripts\Activate.ps1` to ensure `uvicorn` was visible to the system.
2. **The "CORS Block"**: Initially, the Admin UI couldn't talk to the service. We had to explicitly add `CORSMiddleware` in `main.py` to allow browsers to send `PATCH` and `POST` requests.
3. **Redis Shutdown**: We forgot `await redis.aclose()` once, which caused the service to hit the maximum number of open connections. Now we explicitly close it after every burst.

---

**Built for absolute control of RoadmapHub.** 🚀
