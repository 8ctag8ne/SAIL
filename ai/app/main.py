# main.py
from app.services.chunking_strategies.hierarchical import HierarchicalChunkingStrategy
import asyncio
import time
import uuid
import httpx
import pymupdf
import base64
import secrets

from fastapi import BackgroundTasks, FastAPI, Depends, File, HTTPException, UploadFile, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import Dict, List, Optional

from app.db.database import get_db, AsyncSessionLocal
import app.db.models
from app.db.models import Book, Tag, Author
from app.db.schemas import BookResponse, TagResponse, AuthorResponse, MetadataTaskResponse, DocumentChunkResponse
from app.core.config import settings
from app.services.md_service import process_document_combined
from app.services.parser.opendataloader_service import OpenDataLoaderService
from app.services.parser.heuristic_service import HeuristicService
from app.services.llm_service import LLMService
from app.services.chunking_strategies.simple import SimpleChunkingStrategy
from app.services.rag_service import ChunkingService, RAGService
from fastapi.responses import StreamingResponse
from app.services.query_service import QueryProcessor
from app.services.task_service import TaskService

def require_internal_key(request: Request):
    """Пускає лише запити з ключем api; кореневий / лишається відкритим для перевірки живості."""
    if request.url.path == "/":
        return
    key = settings.AI_SERVICE_KEY
    if not key:
        # Без ключа відкрито лише локально; деінде закрито, щоб забутий секрет не відкрив сервіс
        if settings.is_development:
            return
        raise HTTPException(status_code=503, detail="AI_SERVICE_KEY is not configured")
    if not secrets.compare_digest(request.headers.get("X-Internal-Key", "").encode(), key.encode()):
        raise HTTPException(status_code=401, detail="Unauthorized")


if not settings.AI_SERVICE_KEY:
    print("WARNING: AI_SERVICE_KEY не задано: у development запити без ключа, інакше 503.")

_docs = {} if settings.is_development else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="AI Knowledge Service", dependencies=[Depends(require_internal_key)], **_docs)

@app.get("/")
def root():
    return {"message": "Я не можу здійснювати розумову діяльність, бо в мене немає повноважень та відповідного наказу."}

class TaskResponse(BaseModel):
    task_id: str
    status: str
    markdown: Optional[str] = None
    execution_time_seconds: Optional[float] = None
    error: Optional[str] = None

class ProcessBookTaskResponse(BaseModel):
    task_id: str
    status: str
    error: Optional[str] = None

class RagAskRequest(BaseModel):
    query: str
    temperature: Optional[float] = 0.7
    enable_thinking: Optional[bool] = False
    use_hybrid_search: Optional[bool] = True
    rewrite: Optional[bool] = True
    uncensored: Optional[bool] = False
    additional_questions: Optional[bool] = True

class RagAskResponse(BaseModel):
    answer: str
    sources: List[DocumentChunkResponse]
    suggested_questions: List[str] = []
    rewritten_query: Optional[str] = None

class GlossaryDetectRequest(BaseModel):
    query: str

class QueryRewriteRequest(BaseModel):
    query: str
    uncensored: bool = True

async def background_conversion_task(task_id: str, file_bytes: bytes, filename: str):
    """Обгортка для BackgroundTask, яка оновлює статус у PostgreSQL"""
    """Виконує повний цикл і записує результати та час"""
    start_time = time.time()  # Початок відліку
    
    try:
        markdown = await process_document_combined(file_bytes=file_bytes, filename=filename)
        
        # 3. Фіксуємо час
        execution_time = round(time.time() - start_time, 2)
        
        # Оновлюємо базу тасок у PostgreSQL
        await TaskService.update_task(
            task_id=task_id,
            status="completed",
            result={"markdown": markdown, "execution_time_seconds": execution_time}
        )
        
        print(f"Задача {task_id} завершена за {execution_time} секунд.")
        
    except Exception as e:
        execution_time = round(time.time() - start_time, 2)
        await TaskService.update_task(
            task_id=task_id,
            status="failed",
            error=str(e),
            result={"execution_time_seconds": execution_time}
        )


@app.post("/rag/convert-to-md/upload", response_model=TaskResponse, status_code=202)
async def upload_pdf(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    """Приймає файл, віддає ID задачі і запускає конвертацію у фоні"""
    task_id = str(uuid.uuid4())
    await TaskService.create_task(task_id=task_id, task_type="convert_to_md", status="processing")
    
    file_bytes = await file.read()
    
    # Запускаємо background_conversion_task у фоні
    background_tasks.add_task(background_conversion_task, task_id, file_bytes, file.filename)
    
    return TaskResponse(task_id=task_id, status="processing")

@app.get("/rag/convert-to-md/status/{task_id}", response_model=TaskResponse)
async def get_status(task_id: str):
    """Повертає поточний статус або готовий результат"""
    task = await TaskService.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
        
    result = task.result or {}
    return TaskResponse(
        task_id=task.id,
        status=task.status,
        markdown=result.get("markdown"),
        execution_time_seconds=result.get("execution_time_seconds"),
        error=task.error
    )

async def background_metadata_task(task_id: str, file_bytes: bytes, filename: str, existing_tags: List[str]):
    try:
        parser = OpenDataLoaderService()
        heuristic = HeuristicService()
        llm_service = LLMService()

        # 1. Отримуємо обкладинку
        cover_base64 = get_pdf_cover_base64(file_bytes)
        
        # 2. Розпарсити PDF у JSON
        raw_json_data = await parser.parse(file_bytes)
        
        # 3. Витягнути текст перших і останніх сторінок
        metadata_text = heuristic.extract_metadata_context(raw_json_data)
        
        # 4. Витягнути метадані через LLM
        metadata = await llm_service.extract_metadata(metadata_text, existing_tags, cover_base64)
        
        # 5. Зберегти у PostgreSQL
        await TaskService.update_task(
            task_id=task_id,
            status="completed",
            result={"metadata": metadata}
        )
        print(f"Metadata task {task_id} completed successfully.")
        
    except Exception as e:
        print(f"Metadata task {task_id} failed: {e}")
        await TaskService.update_task(
            task_id=task_id,
            status="failed",
            error=str(e)
        )

@app.post("/convert/extract-metadata", response_model=MetadataTaskResponse, status_code=202)
async def extract_metadata_endpoint(background_tasks: BackgroundTasks, file: UploadFile = File(...), db: AsyncSession = Depends(get_db)):
    task_id = str(uuid.uuid4())
    await TaskService.create_task(task_id=task_id, task_type="extract_metadata", status="processing")
    
    file_bytes = await file.read()
    
    # Отримуємо списки існуючих тегів
    result = await db.execute(select(Tag.title))
    existing_tags = [row[0] for row in result.all()]
    
    # Запускаємо фонову задачу
    background_tasks.add_task(background_metadata_task, task_id, file_bytes, file.filename, existing_tags)
    
    return MetadataTaskResponse(task_id=task_id, status="processing")

@app.get("/convert/extract-metadata/status/{task_id}", response_model=MetadataTaskResponse)
async def get_metadata_status(task_id: str):
    task = await TaskService.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
        
    result = task.result or {}
    return MetadataTaskResponse(
        task_id=task.id,
        status=task.status,
        metadata=result.get("metadata"),
        error=task.error
    )

@app.get("/debug/db-tags")
async def debug_db_tags(db: AsyncSession = Depends(get_db)):
    """Перевірка доступу ai-service до бази даних Supabase"""
    try:
        # Спробуємо витягнути теги
        result = await db.execute(select(Tag.title))
        tags = result.scalars().all()
        
        return {
            "status": "success",
            "connection": "OK",
            "tags_count": len(tags),
            "tags_sample": tags[:5] # Показуємо перші 5 тегів
        }
    except Exception as e:
        # Якщо є помилка підключення (наприклад, SSL чи таймаут), ми її тут побачимо
        return {
            "status": "error",
            "error_type": type(e).__name__,
            "message": str(e)
        }

async def background_chunking_task(task_id: str, book_id: int, markdown_text: str):
    try:
        strategy = HierarchicalChunkingStrategy(LLMService())
        chunking_service = ChunkingService(strategy)
        
        async with AsyncSessionLocal() as db:
            try:
                print("DEBUG: Починаємо запис чанків у БД...")
                await chunking_service.process_and_save_book(db, book_id, markdown_text)
                
                # Mark as processed
                book_result = await db.execute(select(Book).where(Book.id == book_id))
                book = book_result.scalar_one_or_none()
                if book:
                    book.processed = True
                    await db.commit()
                    
                print("DEBUG: Транзакція успішно зафіксована (commit).")
            except Exception as db_err:
                print(f"CRITICAL DB ERROR: {db_err}")
                await db.rollback()
                raise db_err
            
        await TaskService.update_task(task_id=task_id, status="completed")
        print(f"Chunking task {task_id} completed successfully.")
    except Exception as e:
        print(f"Chunking task {task_id} failed: {e}")
        await TaskService.update_task(
            task_id=task_id,
            status="failed",
            error=str(e)
        )

@app.post("/rag/process-book/{book_id}")
async def process_book_for_rag(book_id: int, background_tasks: BackgroundTasks, db: AsyncSession = Depends(get_db)):
    task_id = str(uuid.uuid4())
    await TaskService.create_task(task_id=task_id, task_type="process_book", book_id=book_id, status="processing")
    
    from app.db.models import BookMarkdown
    result = await db.execute(select(BookMarkdown).where(BookMarkdown.book_id == book_id))
    book_md = result.scalar_one_or_none()
    
    if not book_md or not book_md.content:
        await TaskService.update_task(task_id=task_id, status="failed", error="Книга ще не має розпарсеного Markdown.")
        raise HTTPException(status_code=400, detail="Книга ще не має розпарсеного Markdown. Спершу запустіть аналіз тексту.")
        
    markdown_text = book_md.content
        
    background_tasks.add_task(background_chunking_task, task_id, book_id, markdown_text)
    return {"task_id": task_id, "status": "processing"}

async def background_md_parser(task_id: str, book_id: int, file_bytes: bytes, save_to_db: bool = False):
    try:
        from app.services.md_service import process_document_combined
        markdown = await process_document_combined(file_bytes=file_bytes, filename=f"book_{book_id}.pdf")
        
        # PostgreSQL doesn't allow \x00 characters in text fields
        markdown = markdown.replace('\x00', '')
        
        if save_to_db:
            async with AsyncSessionLocal() as db:
                try:
                    from app.db.models import BookMarkdown, Book
                    
                    result = await db.execute(select(BookMarkdown).where(BookMarkdown.book_id == book_id))
                    book_md = result.scalar_one_or_none()
                    
                    if book_md:
                        book_md.content = markdown
                    else:
                        book_md = BookMarkdown(book_id=book_id, content=markdown)
                        db.add(book_md)
                    
                    book_result = await db.execute(select(Book).where(Book.id == book_id))
                    book = book_result.scalar_one_or_none()
                    if book:
                        book.parsed = True
                        
                    await db.commit()
                except Exception as db_err:
                    await db.rollback()
                    raise db_err
                
        await TaskService.update_task(
            task_id=task_id,
            status="completed",
            result={"markdown": markdown}
        )
        print(f"MD Parse task {task_id} completed successfully.")
    except Exception as e:
        print(f"MD Parse task {task_id} failed: {e}")
        await TaskService.update_task(
            task_id=task_id,
            status="failed",
            error=str(e)
        )

@app.post("/rag/convert-to-md/book/{book_id}")
async def process_book_for_md(book_id: int, background_tasks: BackgroundTasks, save_to_db: bool = False):
    task_id = str(uuid.uuid4())
    await TaskService.create_task(task_id=task_id, task_type="convert_book_md", book_id=book_id, status="processing")
    
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            file_response = await client.get(f"{settings.MAIN_API_URL}/api/Book/{book_id}/download")
            if file_response.status_code != 200:
                await TaskService.update_task(task_id=task_id, status="failed", error=f"Failed to download book file: status {file_response.status_code}")
                raise HTTPException(status_code=400, detail=f"Failed to download book file: status {file_response.status_code}")
                
            file_bytes = file_response.content
    except httpx.RequestError as e:
        await TaskService.update_task(task_id=task_id, status="failed", error=f"Network error: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error communicating with Main API: {str(e)}")
        
    background_tasks.add_task(background_md_parser, task_id, book_id, file_bytes, save_to_db)
    return {"task_id": task_id, "status": "processing"}

@app.get("/rag/process-book/status/{task_id}", response_model=ProcessBookTaskResponse)
async def get_process_book_status(task_id: str):
    task = await TaskService.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
        
    return ProcessBookTaskResponse(
        task_id=task.id,
        status=task.status,
        error=task.error
    )

@app.post("/rag/ask")
async def ask_rag_question(request: RagAskRequest, req: Request, db: AsyncSession = Depends(get_db)):
    llm_service = LLMService()
    rag_service = RAGService(llm_service)
    
    return StreamingResponse(
        rag_service.ask_question_stream(
            db,
            request.query,
            request.temperature,
            request.enable_thinking,
            request.use_hybrid_search,
            request.rewrite,
            request.uncensored,
            req,
            request.additional_questions,
        ),
        media_type="text/event-stream"
    )

@app.post("/rag/ask/old")
async def ask_rag_question_old(request: RagAskRequest, db: AsyncSession = Depends(get_db)):
    llm_service = LLMService()
    rag_service = RAGService(llm_service)
    answer, sources, suggested_questions = await rag_service.ask_question(
        db, request.query, request.temperature, request.use_hybrid_search, request.rewrite, request.uncensored, request.additional_questions
    )
    
    formatted_sources = []
    for chunk in sources:
        formatted_sources.append({
            "id": str(chunk.id),
            "bookId": chunk.book_id,
            "level": chunk.level,
            "parentId": str(chunk.parent_id) if getattr(chunk, "parent_id", None) else None,
            "pageStart": chunk.page_start,
            "pageEnd": chunk.page_end,
            "text": chunk.text,
            "similarityScore": getattr(chunk, "similarity_score", 0.0)
        })
        
    return {
        "answer": answer if answer else "Не вдалося згенерувати відповідь.", 
        "sources": formatted_sources,
        "suggestedQuestions": suggested_questions
    }


@app.post("/debug/glossary-detect")
async def debug_glossary_detect(request: GlossaryDetectRequest):
    """
    Debug-ендпоїнт: повертає всі терміни з глосарію, які знайдені у запиті.
    Не звертається до LLM, не потребує бази даних.

    Кожен елемент matches:
      - matched_text : первинний термін або синонім, що спрацював
      - is_primary   : True → спрацював primary_term; False → спрацював синонім
      - definition   : визначення з глосарію
    """
    qp = QueryProcessor()
    matches = qp.find_matches(request.query)

    return {
        "query": request.query,
        "matched_count": len(matches),
        "matches": matches,
        "llm_context": qp.extract_glossary_context(request.query),
    }


@app.post("/debug/query-rewrite")
async def debug_query_rewrite(request: QueryRewriteRequest):
    """
    Debug-ендпоїнт: повертає переписаний запит від LLM.

    Параметр uncensored:
      - True  → спочатку dolphin-mistral (uncensored), фолбек на qwen
      - False → одразу qwen (без uncensored-моделі)
    """

    llm_service = LLMService()
    qp = QueryProcessor()

    glossary_context = qp.extract_glossary_context(request.query)
    rewritten = await llm_service.rewrite_query(
        query=request.query,
        glossary_terms=glossary_context,
        uncensored=request.uncensored,
    )

    uncensored_model = getattr(
        llm_service,
        "uncensored_model",
        "cognitivecomputations/dolphin-mistral-24b-venice-edition:free",
    )
    models_tried = (
        [uncensored_model, llm_service.chat_model]
        if request.uncensored
        else [llm_service.chat_model]
    )

    return {
        "original_query": request.query,
        "rewritten_query": rewritten,
        "glossary_context": glossary_context or None,
        "uncensored": request.uncensored,
        "models_tried": models_tried,
    }


def get_pdf_cover_base64(file_bytes: bytes) -> str | None:
    try:
        # Відкриваємо PDF прямо з байтів (без збереження на диск)
        doc = pymupdf.open("pdf", file_bytes)
        page = doc[0]  # Беремо лише першу сторінку
        
        # Рендеримо картинку. dpi=150 - ідеальний баланс для нейронки (чіткий текст, мала вага)
        pix = page.get_pixmap(dpi=150) 
        
        # Конвертуємо у JPEG (важить менше ніж PNG)
        img_bytes = pix.tobytes("jpeg")
        
        # Перетворюємо у Base64 рядок
        return base64.b64encode(img_bytes).decode('utf-8')
    except Exception as e:
        print(f"Помилка рендеру обкладинки: {e}")
        return None