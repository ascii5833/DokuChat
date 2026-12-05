import os
from dotenv import load_dotenv
from supabase import create_client, Client

load_dotenv()

def conn_db():
    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SECRET_KEY")
    client:Client = create_client(
        supabase_url = url,
        supabase_key = key)
    
    return client


