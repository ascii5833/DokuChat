from fastapi import FastAPI, File, UploadFile, HTTPException, status, Request
from fastapi.middleware.cors import  CORSMiddleware
from fastapi.responses import Response
from rag import (load_pdf, generate_rag_chain_chatbot, generate_rag_prompt_chatbot, get_chunks, createVectorStore)
import uvicorn
from langchain_google_genai import GoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from langchain_community.vectorstores import FAISS
from langchain_core.runnables import RunnableWithMessageHistory
from pathlib import Path
from dotenv import load_dotenv
from starlette.concurrency import run_in_threadpool
import os
import uuid
from pypdf import PdfReader
import json
import shutil
from pydantic import BaseModel
from contextlib import asynccontextmanager
from database.connection import conn_db
import faiss
import numpy as np
import pickle
from database.conversations import create_conversation
from database.chat_history import SupabaseChatMessageHistory



load_dotenv()

ROOT_DIR = Path(__file__).parent.parent
SAVE_PATH = ROOT_DIR / "docs"
V_PATH = ROOT_DIR / "vstores"

SAVE_PATH.mkdir(exist_ok = True, parents = True)
V_PATH.mkdir(exist_ok = True, parents = True)

#model
EMBED_MODEL = os.getenv('EMBED_MODEL')
MODEL = os.getenv('MODEL')
API_KEY = os.getenv('API_KEY')

embeddings = GoogleGenerativeAIEmbeddings(model = EMBED_MODEL, api_key = API_KEY)
model = GoogleGenerativeAI(model = MODEL, api_key = API_KEY)

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.supabase = conn_db()
    
    yield
    
app = FastAPI(lifespan = lifespan)

origins = [
    "http://localhost:5173",
    "https://doku-chat.vercel.app"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins = origins,
    allow_credentials = True,
    allow_methods = ["*"],
    allow_headers = ["*"]
)

#pydantic
class ChatRequest(BaseModel):
    question: str
    session_id: str
    pdf_id: str
    

   
rag_chain_cache = {}
####rag chain(cache)
def get_rag_chain(session_key, pdf_id, supabase, conversation_id):
    if session_key not in rag_chain_cache:
        vectorstore = getVectorStore(pdf_id = pdf_id, supabase = supabase)
        retriever = vectorstore.as_retriever(
                   search_kwargs = {"k": 7}
        )
        chat_prompt = generate_rag_prompt_chatbot()
        rag_chain = generate_rag_chain_chatbot(rag_prompt = chat_prompt, retriever = retriever, model = model)
                
        rag_chain_cache[session_key] = RunnableWithMessageHistory(
                    rag_chain,
                    lambda session_id: SupabaseChatMessageHistory(
                        supabase = supabase, conversation_id = conversation_id),
                    input_messages_key = "question",
                    history_messages_key = "history",
                    output_messages_key = "content"
                )
        
    return rag_chain_cache[session_key]
     
####get chat data
@app.post("/chat/")
async def chat(request: ChatRequest, req : Request):
    
    try:
        supabase = req.app.state.supabase
        
        conversation_id = create_conversation(supabase = supabase, session_id = request.session_id, pdf_id = request.pdf_id)
        
        session_key = f"{request.pdf_id}:{request.session_id}"
        conversational_chain = get_rag_chain(session_key = session_key, pdf_id = request.pdf_id, supabase = supabase, conversation_id = conversation_id)
        
        response = await conversational_chain.ainvoke(
            {"question": request.question},
            config = {"configurable": {"session_id": session_key}}
        )
        response['sources'] = list(set(response['sources']))
        return {
                "response": response
                }
    except Exception as e:
        print(e)
        raise HTTPException(status_code = status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail = f"Internal server error {str(e)}")
#### vectorstore cache
vectorstore_cache = {}
####fetch the vector store and cache
def getVectorStore(pdf_id, supabase):
    '''
    Returns vector store if its cached else generates a new vectorstore and caches it
    
    Inputs:
    pdf_id: id of the vectorstore pdf
    supabase: supabase connection object
    
    Returns:
    FAISS vectorstore.
    
    '''
    if pdf_id not in vectorstore_cache:
        #response
        response = (
            supabase
            .table("documents")
            .select("vector_store_path")
            .eq("id", pdf_id)
            .eq("status", "ready")
            .execute()
        )
        
        if not response.data:
            raise ValueError("pdf not found")
        
        vectorstore_path = response.data[0]['vector_store_path']
        
        faiss_bytes = (
            supabase
            .storage.from_("dokuchat-storage")
            .download(f"{vectorstore_path}/index.faiss")
        )
        
        pkl_bytes = (
            supabase
            .storage.from_("dokuchat-storage")
            .download(f"{vectorstore_path}/index.pkl")
        )
        
        index = faiss.deserialize_index(np.frombuffer(faiss_bytes, dtype = np.uint8))
        
        docstore, index_to_docstore_id = pickle.loads(pkl_bytes)
        
        vectorstore = FAISS(
            embedding_function = embeddings,
            index = index,
            docstore = docstore,
            index_to_docstore_id = index_to_docstore_id
        )
        
        vectorstore_cache[pdf_id] = vectorstore
        
    
    return vectorstore_cache[pdf_id]

####fetch the list of all pdfs
@app.get("/pdf-list")
async def get_pdf_list(request : Request):
    #supabase fetch
    supabase = request.app.state.supabase
    try:
        response = (
            supabase
            .table("documents")
            .select("id, filename, n_pages")
            .eq("status", "ready")
            .execute()
        )

                
        data = response.data

        pdf_list = []

        pdf_list  = [{"pdf_id" : item['id'], "name": item['filename'], "n_pages": item['n_pages']} for item in data]
        
        return {"pdf_list": pdf_list}
    

            
    except Exception as e:
        raise HTTPException(status_code = status.HTTP_500_INTERNAL_SERVER_ERROR, 
                                     detail = f"Error while fetching pdf details {str(e)}")
        
   
    

####pdf fetch
@app.get("/pdf/{filename}")
async def getpdf(filename : str, request : Request):
    #supabase fetch
    supabase = request.app.state.supabase
    
    pdf_id = filename.removesuffix(".pdf")
    
    
    response = (
        supabase
        .table("documents")
        .select("storage_path")
        .eq("id", pdf_id)
        .eq("status", "ready")
        .execute()
    )
    
    if not response.data:
            raise HTTPException(
            status_code=404,
            detail="PDF not found"
        )
            
    storage_path = response.data[0]["storage_path"]
    
    #### file download
    try:
        pdf_bytes = (
            supabase.storage.from_("dokuchat-storage")
            .download(storage_path)
        )
        
        return Response(
                content = pdf_bytes,
                media_type = "application/pdf"
            )
    except Exception as e:
         raise HTTPException(
            status_code=500,
            detail=f"Could not retrieve PDF {e}"
        )

####chunker
def index_pdf(pdf_path, pdf_name):
    #chunking
    docs = load_pdf(pdf_path)
    
    texts, metadata = get_chunks(docs = docs, chunk_size = 500, chunk_overlap = 50)
    
    print(f'\n---------Creating vector store for pdf {pdf_name} Stored at path :{pdf_path}----------\n')
    
    vstore = createVectorStore(embeddings = embeddings, texts = texts, metadata = metadata, batch_size = 100, timeout = 3, verbose = True)
    
    vstore.save_local(V_PATH / pdf_name)
    
    return {
        "vstore_location" : str(V_PATH / pdf_name),
        "pdf_name": pdf_name,
        "pdf_path": str(pdf_path)
    }
    

    
####pdf upload
@app.post("/upload_pdf/")
async def upload_pdf(request: Request, pdf : UploadFile = File(...)):
    if pdf.content_type != "application/pdf":
        raise HTTPException(
            status_code = status.HTTP_400_BAD_REQUEST,
            detail = "Invalid file type pdf expected"
        )
    
    uid = str(uuid.uuid4())
    filename = f"{uid}.pdf"
    file_path = SAVE_PATH / filename
    storage_path = f"pdfs/{filename}"
    
    ####local pdf copy
    try:
        with open(file_path, "wb") as buffer:
            # Read and write 1 MB at a time
            while chunk := await pdf.read(1024 * 1024):
                buffer.write(chunk)

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An error occurred when saving the PDF: {str(e)}"
        )

    finally:
        await pdf.close()
    
    ####get file data
    try:
        reader = PdfReader(file_path)
        total_pages = len(reader.pages)
        
    except Exception as e:
        if file_path.exists():
            file_path.unlink()
        
        raise HTTPException(status_code = status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail = f"Corrupted pdf file: {str(e)}")
    
    pdf_details = {
            "filename": filename,
            "saved_path": str(file_path),
            "message": "PDF Uploaded successfully",
            "n_pages": total_pages,
            "original_filename": pdf.filename
    }
    
    supabase = request.app.state.supabase
    
    ####upload pdf to supabase
    try:
        with open(file_path, "rb") as f:
            supabase.storage.from_("dokuchat-storage").upload(
                path=storage_path,
                file=f,
                file_options={
                    "content-type": "application/pdf"
                }
            )

    except Exception as e:
        if file_path.exists():
            file_path.unlink()

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error uploading PDF to Supabase: {str(e)}"
        )
        
    ####vector store (local)
    vstore_info = {}
    try :
        vstore_info = await run_in_threadpool(index_pdf, pdf_path = pdf_details['saved_path'], pdf_name = pdf_details['filename'])
    
    except Exception as e:
        ####supabase stored file removal
        try:
            supabase.storage.from_("dokuchat-storage").remove(
                [storage_path]
            )
        except Exception:
            pass
        #delete file if already created and chunking etc fails.
        if file_path.exists():
            file_path.unlink()
        
        #local vectorstore removal
        if Path(V_PATH / filename).exists():
            shutil.rmtree(V_PATH / filename)
            
        raise HTTPException(
            status_code = status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail = f"An error occured when creating a vector store : {str(e)}"
        )    

    v_store_path = vstore_info['vstore_location']
    
    ####supabase vector store upload
    vector_storage_path = f"vectorstores/{uid}"
    
    try:
        vstore_folder = Path(v_store_path)
        
        for file in vstore_folder.iterdir():
            if file.is_file():
                supabase.storage.from_("dokuchat-storage").upload(
                    path = f"{vector_storage_path}/{file.name}",
                    file = file.read_bytes(),
                     file_options={
                    "content-type": "application/octet-stream"
                }
                )
                
    except Exception as e:

        ####uploaded pdf removal if chunking fails
        try:
            supabase.storage.from_("dokuchat-storage").remove([
                storage_path,
                f"{vector_storage_path}/index.faiss",
                f"{vector_storage_path}/index.pkl"
            ]
        )
        except Exception:
            pass

        #### local pdf and vector store removal
        if file_path.exists():
            file_path.unlink()

        if Path(v_store_path).exists():
            shutil.rmtree(v_store_path)

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error uploading vector store: {str(e)}"
        )
    
    document_data = {
    "id": uid,
    "filename": pdf.filename,
    "storage_path": storage_path,
    "vector_store_path": vector_storage_path,
    "file_size": file_path.stat().st_size,
    "file_hash": None,
    "status": "ready",
    "n_pages": total_pages
    }
    
    #### record for the uploaded document
    try:
        response = (
        supabase
        .table("documents")
        .insert(document_data)
        .execute()
    )
    
    #### document record update fails
    except Exception as e:
        #### remove vector store and the uploaded pdf
        try:
    

            supabase.storage.from_("dokuchat-storage").remove(
                [ storage_path,
                    f"{vector_storage_path}/index.faiss",
                    f"{vector_storage_path}/index.pkl"
                ]
            )

        except Exception:
            pass

        # Remove temporary local files
        if file_path.exists():
            file_path.unlink()

        if Path(v_store_path).exists():
            shutil.rmtree(v_store_path)

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error saving document metadata: {str(e)}"
        )
    
    #succesfull document upload cleanip
    try:
        if file_path.exists():
            file_path.unlink()

        if Path(v_store_path).exists():
            shutil.rmtree(v_store_path)
    
    except OSError as e:
        print(f"Temporary file cleanup failed: {e}")

    #### response object       
    res = {
    "filename": filename,
    "original_filename": pdf.filename,
    "saved_path": storage_path,
    "message": "PDF uploaded successfully",
    "n_pages": total_pages,
    "vstore_info": {
        "vstore_location": vector_storage_path,
        "pdf_name": filename
    },
    "id":uid
}
    
    return res

if __name__ == "__main__":
    uvicorn.run("server_main:app", host = "127.0.0.1", port = 8000, reload = True)
    