from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg.rows import dict_row

from app.db import get_conn, pool

BASE_DIR = Path(__file__).parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool.open()
    yield
    pool.close()


app = FastAPI(title="Book Aggregator", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# ---------- helpers ----------
#
def search_products(q: str, limit: int = 50, offset: int = 0):
    sql = """
    WITH base AS (
        SELECT p.id, p.canonical_title, p.image_url, p.isbn13,
               p.publisher, p.year,
               COALESCE(
                   (SELECT string_agg(a.name, ' ')
                    FROM book_authors ba
                    JOIN authors a ON a.id = ba.author_id
                    WHERE ba.product_id = p.id),
                   ''
               ) AS authors_text
        FROM products p
    ),
    ranked AS (
        SELECT p.id, p.canonical_title, p.image_url, p.isbn13,
               p.publisher, p.year, p.authors_text,
               MIN(o.price) AS min_price,
               MAX(o.price) AS max_price,
               COUNT(o.id) AS offers_count,
               COUNT(DISTINCT o.source) AS sites_count,
               ts_rank(
                   to_tsvector('russian',
                       COALESCE(p.canonical_title,'') || ' ' || COALESCE(p.authors_text,'')),
                   plainto_tsquery('russian', %(q)s)
               ) AS fts_rank,
               similarity(p.canonical_title, %(q)s) AS trgm_rank
        FROM base p
        JOIN offers o ON o.product_id = p.id
        WHERE
            to_tsvector('russian',
                COALESCE(p.canonical_title,'') || ' ' || COALESCE(p.authors_text,''))
                @@ plainto_tsquery('russian', %(q)s)
            OR p.canonical_title ILIKE %(like)s
            OR p.authors_text ILIKE %(like)s
        GROUP BY p.id, p.canonical_title, p.image_url, p.isbn13,
                 p.publisher, p.year, p.authors_text
    )
    SELECT *
    FROM ranked
    ORDER BY
        (fts_rank * 2 + trgm_rank) DESC,
        offers_count DESC,
        min_price NULLS LAST
    LIMIT %(limit)s OFFSET %(offset)s;
    """
    params = {"q": q, "like": f"%{q}%", "limit": limit, "offset": offset}
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()

def get_product(product_id: int):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT p.*,
                       (SELECT json_agg(json_build_object(
                            'source', o.source, 'source_id', o.source_id,
                            'url', o.url, 'title', o.title,
                            'price', o.price, 'old_price', o.old_price,
                            'currency', o.currency
                        ) ORDER BY o.price NULLS LAST)
                        FROM offers o WHERE o.product_id = p.id) AS offers,
                       (SELECT json_agg(a.name ORDER BY ba.position)
                        FROM book_authors ba
                        JOIN authors a ON a.id = ba.author_id
                        WHERE ba.product_id = p.id) AS authors,
                       (SELECT json_agg(json_build_object(
                            'name', at.name, 'value', at.value
                        ) ORDER BY at.name)
                        FROM attributes at WHERE at.product_id = p.id) AS attributes
                FROM products p
                WHERE p.id = %s
                """,
                (product_id,),
            )
            return cur.fetchone()



def count_products(q: str) -> int:
    sql = """
    WITH base AS (
        SELECT p.id, p.canonical_title,
               COALESCE(
                   (SELECT string_agg(a.name, ' ')
                    FROM book_authors ba
                    JOIN authors a ON a.id = ba.author_id
                    WHERE ba.product_id = p.id),
                   ''
               ) AS authors_text
        FROM products p
    )
    SELECT COUNT(*) FROM base p
    WHERE
        to_tsvector('russian',
            COALESCE(p.canonical_title,'') || ' ' || COALESCE(p.authors_text,''))
            @@ plainto_tsquery('russian', %(q)s)
        OR p.canonical_title ILIKE %(like)s
        OR p.authors_text ILIKE %(like)s
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, {"q": q, "like": f"%{q}%"})
            return cur.fetchone()[0]


# ---------- HTML-роуты ----------

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT p.id, p.canonical_title, p.image_url,
                       MIN(o.price) AS min_price,
                       COUNT(o.id) AS offers_count,
                       COUNT(DISTINCT o.source) AS sites_count
                FROM products p
                JOIN offers o ON o.product_id = p.id
                WHERE p.image_url IS NOT NULL
                GROUP BY p.id
                ORDER BY offers_count DESC, MIN(o.price)
                LIMIT 12
                """
            )
            featured = cur.fetchall()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"featured": featured},
    )


@app.get("/search", response_class=HTMLResponse)
def search_html(
    request: Request,
    q: str = Query("", min_length=0),
    page: int = Query(1, ge=1),
):
    q = q.strip()
    if not q:
        return templates.TemplateResponse(
            request=request,
            name="search.html",
            context={"q": "", "results": [], "total": 0,
                     "page": 1, "pages": 1},
        )
    per_page = 24
    offset = (page - 1) * per_page
    results = search_products(q, per_page, offset)
    total = count_products(q)
    pages = max(1, (total + per_page - 1) // per_page)
    return templates.TemplateResponse(
        request=request,
        name="search.html",
        context={"q": q, "results": results,
                 "total": total, "page": page, "pages": pages},
    )


@app.get("/product/{product_id}", response_class=HTMLResponse)
def product_html(request: Request, product_id: int):
    product = get_product(product_id)
    if not product:
        raise HTTPException(404, "Товар не найден")
    return templates.TemplateResponse(
        request=request,
        name="product.html",
        context={"product": product},
    )


# ---------- API-роуты ----------

@app.get("/api/search")
def api_search(
    q: str = Query(..., min_length=1),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    return {
        "query": q,
        "total": count_products(q),
        "results": search_products(q, limit, offset),
    }


@app.get("/api/product/{product_id}")
def api_product(product_id: int):
    product = get_product(product_id)
    if not product:
        raise HTTPException(404, "Товар не найден")
    return product


@app.get("/health")
def health():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
    return {"status": "ok"}
