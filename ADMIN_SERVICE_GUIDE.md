# 👑 Admin Service Complete Guide

The **Admin Service** is the internal "Command Center" for the RoadmapHub ecosystem. It allows administrators to create and manage categories, roadmaps, chapters (nodes), and resources.

---

## 🏗️ 1. Architecture & Flow

This service shares its **PostgreSQL Database** with the public-facing `roadmap-service` but has exclusive write access.

### 🔄 Admin Data Flow
1. **Admin Authenticates**: Admin logs in via the Auth service.
2. **Gateway Verifies Admin**: The Gateway checks for the `is_admin` claim in the JWT.
3. **Admin Request**: A `POST /categories` or `PATCH /roadmaps/publish` request is sent with an `X-User-Admin: true` header.
4. **Cache Busting**: After a successful write, the Admin service **busts (deletes)** the Redis cache for that roadmap.
5. **Fresh Data**: The next time a normal user visits the `roadmap-service`, it will fetch the new data from the DB since the cache is now empty.

```mermaid
graph TD
    A[Admin UI] -->|Update| B[Admin Service: Port 8004]
    B -->|Commit| C[(Roadmap DB)]
    B -->|DEL Cache| D[(Redis Cache)]
    E[User UI] -->|Fetch| F[Roadmap Service]
    F -->|Cache Miss| C
    C -->|New Data| F
```

---

## 💻 2. Code Breakdown

### 🛠️ Key Logic

#### `app/routers/admin.py` (The Require Admin Guard)
```python
def require_admin(request: Request):
    if request.headers.get("X-User-Admin") != "true":
        raise HTTPException(403, "Admin access required")
```
This function is used as a **Dependency** for every route in the Admin service to ensure only authorized personnel can make changes.

#### `app/routers/admin.py` (The Cache Buster)
```python
@router.patch("/roadmaps/publish")
async def publish_roadmap(body: PublishRoadmap, db: AsyncSession = Depends(get_db)):
    await db.execute(...)
    # Delete the cache for the specific roadmap and the overall list
    await redis.delete(f"roadmap:{body.slug}", "roadmaps:list:all")
```
By deleting the cache keys instead of updating them, we ensure that the system remains simple and eventually consistent with the primary database.

---

## ⚡ 3. Technology Terminology

| Term | Explanation |
| :--- | :--- |
| **Cache Busting** | Explicitly deleting cached data to force a refresh from the source of truth (DB). |
| **PATCH Request** | An partial update to a resource (e.g., only changing the `is_published` status). |
| **Shared DB Pattern** | When two services talk to the same database (common for Admin/Public service pairs). |

---

**Built for absolute control of RoadmapHub.** 🚀
